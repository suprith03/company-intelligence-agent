from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import Base
from app.models import Company, Signal, Verdict
from app.schemas import JudgeResult
from app.services import pipeline
from app.services.sheets import SheetRow, SheetsClient
from app.services.urls import normalize_url


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


def test_normalize_url_and_reject_private_targets():
    assert normalize_url("WWW.Example.com/about#team") == (
        "https://www.example.com/about",
        "example.com",
    )
    for url in (
        "file:///tmp/x",
        "http://127.0.0.1",
        "http://localhost",
        "https://user:pass@example.com",
        "http://example.com:8080",
    ):
        with pytest.raises(ValueError):
            normalize_url(url)


async def test_upsert_idempotent(session):
    row = SheetRow(2, "Example", "https://www.example.com")
    first = await pipeline.upsert_company(session, row)
    await session.commit()
    second = await pipeline.upsert_company(session, SheetRow(5, "New name", "https://example.com/"))
    await session.commit()
    assert first.id == second.id
    assert second.sheet_row_index == 5
    assert await session.scalar(select(func.count()).select_from(Company)) == 1


def test_judge_schema_rejects_invalid_output():
    base = {
        "fit_verdict": "STRONG_FIT",
        "confidence": 0.8,
        "reasoning": "Evidence",
        "evidence": [],
        "follow_up_question": "How?",
    }
    assert JudgeResult.model_validate(base).confidence == 0.8
    for changes in (
        {"confidence": 1.1},
        {"confidence": float("nan")},
        {"fit_verdict": "YES"},
        {"unexpected": 1},
    ):
        with pytest.raises(ValidationError):
            JudgeResult.model_validate({**base, **changes})


async def test_failure_isolation_and_signal_persistence(session, monkeypatch):
    class Sheet:
        def __init__(self):
            self.updates = []

        def update(self, row, values):
            self.updates.append((row.index, values))

    sheet = Sheet()
    records = [
        {
            "signal_type": "browser",
            "source_url": "https://example.com/",
            "payload_json": {"visible_text": "B2B software"},
            "status": "SUCCESS",
            "error": None,
        }
    ]
    monkeypatch.setattr(pipeline, "enrich", AsyncMock(return_value=records))
    valid = JudgeResult.model_validate(
        {
            "fit_verdict": "MODERATE_FIT",
            "confidence": 0.6,
            "reasoning": "Offers B2B software",
            "evidence": [
                {
                    "claim": "B2B software",
                    "signal_id": 1,
                    "signal_source": "https://example.com/",
                    "excerpt": "B2B software",
                }
            ],
            "follow_up_question": "Which workflows?",
        }
    )
    monkeypatch.setattr(
        pipeline, "judge", AsyncMock(side_effect=[RuntimeError("rate limited"), (valid, "mock")])
    )
    settings = SimpleNamespace(request_timeout_seconds=1)
    assert not await pipeline.process_row(
        session, sheet, SheetRow(2, "Bad", "https://bad.com"), settings
    )
    assert await pipeline.process_row(
        session, sheet, SheetRow(3, "Good", "https://example.com"), settings
    )
    assert await session.scalar(select(func.count()).select_from(Signal)) == 2
    assert await session.scalar(select(func.count()).select_from(Verdict)) == 1
    assert sheet.updates[1][1]["status"] == "FAILED"
    assert sheet.updates[-1][1]["status"] == "COMPLETED"


def test_sheet_only_writes_output_and_detects_moved_rows():
    class Worksheet:
        def row_values(self, index):
            return ["Acme", "https://acme.com"]

        def batch_update(self, updates, **kwargs):
            self.updates = updates
            self.kwargs = kwargs

    sheet = SheetsClient.__new__(SheetsClient)
    sheet.headers = ["company_name", "website_url", "status"]
    sheet.worksheet = Worksheet()
    row = SheetRow(2, "Acme", "https://acme.com")
    sheet.update(row, {"status": "COMPLETED"})
    assert sheet.worksheet.updates == [{"range": "C2", "values": [["COMPLETED"]]}]
    assert sheet.worksheet.kwargs["value_input_option"] == "RAW"
    with pytest.raises(ValueError):
        sheet.update(row, {"company_name": "overwritten"})
    with pytest.raises(ValueError):
        sheet.update(SheetRow(2, "Other", "https://acme.com"), {"status": "FAILED"})


def test_provider_database_url_uses_asyncpg():
    from app.db import async_database_url

    url = async_database_url("postgres://user:secret@db.example:5432/companies")
    assert url.drivername == "postgresql+asyncpg"
    assert url.host == "db.example"
    assert url.password == "secret"
    assert async_database_url("sqlite+aiosqlite:///:memory:").drivername == "sqlite+aiosqlite"


def test_verified_tls_uses_system_trust_store():
    import ssl

    from app.db import async_database_url, database_connection_options

    url = async_database_url("postgresql://user:pass@db.example:5432/db?ssl=verify-full")
    normalized, options = database_connection_options(url)
    assert "ssl" not in normalized.query
    assert isinstance(options["ssl"], ssl.SSLContext)
    assert options["ssl"].check_hostname
    assert options["ssl"].verify_mode == ssl.CERT_REQUIRED
