from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import main
from app.config import Settings


def test_health_dashboard_and_run_auth(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(main, "get_settings", lambda: Settings(pipeline_api_key="secret"))
    started = []
    monkeypatch.setattr(main, "start_run", started.append)
    with TestClient(main.app) as client:
        assert client.get("/health").json() == {"status": "ok", "database": "connected"}
        assert client.get("/").status_code == 200
        assert client.get("/api/companies").json() == []
        assert client.get("/api/runs").json() == []
        assert client.post("/api/pipeline/run").status_code == 401
        assert (
            client.post(
                "/api/pipeline/run?trigger_type=github_action", headers={"X-API-Key": "secret"}
            ).status_code
            == 202
        )
        assert started == ["github_action"]
        assert client.get("/api/companies/1").status_code == 404


def test_scheduler_runs_async_job(tmp_path, monkeypatch):
    import threading

    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'scheduler.db'}")
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "scheduler", AsyncIOScheduler(timezone="UTC"))
    monkeypatch.setattr(
        main,
        "get_settings",
        lambda: Settings(enable_internal_scheduler=True, schedule_interval_seconds=1),
    )
    fired = threading.Event()
    triggers = []

    async def fake_pipeline(trigger):
        triggers.append(trigger)
        fired.set()

    monkeypatch.setattr(main, "run_pipeline", fake_pipeline)
    with TestClient(main.app):
        assert fired.wait(4), "Scheduled pipeline did not run"
        assert triggers == ["scheduled"]
