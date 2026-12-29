import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select, text

from app.config import get_settings
from app.db import SessionLocal, engine
from app.models import Company, PipelineRun, Signal, Verdict
from app.services.enricher import enrich
from app.services.judge import judge
from app.services.sheets import SheetRow, SheetsClient
from app.services.urls import normalize_url

log = logging.getLogger(__name__)
_local_lock = asyncio.Lock()


async def upsert_company(session, row: SheetRow):
    url, domain = normalize_url(row.website_url)
    company = await session.scalar(select(Company).where(Company.normalized_domain == domain))
    if company is None:
        company = Company(
            normalized_domain=domain,
            company_name=row.company_name,
            website_url=url,
            sheet_row_index=row.index,
            status="PENDING",
        )
        session.add(company)
    else:
        company.company_name, company.website_url, company.sheet_row_index = (
            row.company_name,
            url,
            row.index,
        )
    await session.flush()
    return company


async def process_row(session, sheet, row, settings):
    company = None
    try:
        if not row.company_name or not row.website_url:
            raise ValueError("company_name and website_url are required")
        company = await upsert_company(session, row)
        company.status = "PROCESSING"
        await session.commit()
        await asyncio.to_thread(sheet.update, row, {"status": "PROCESSING", "error_message": ""})
        gathered = await enrich(company.website_url, settings.request_timeout_seconds)
        signals = [Signal(company_id=company.id, **data) for data in gathered]
        session.add_all(signals)
        await session.flush()
        if not any(s.status == "SUCCESS" for s in signals):
            raise ValueError("All enrichment signals failed")
        result, model = await judge(company.company_name, row.notes, signals, settings)
        verdict = Verdict(
            company_id=company.id,
            fit_verdict=result.fit_verdict,
            confidence=result.confidence,
            reasoning=result.reasoning,
            evidence_citations=[e.model_dump() for e in result.evidence],
            follow_up_question=result.follow_up_question,
            model_used=model,
        )
        session.add(verdict)
        company.status = "COMPLETED"
        # Commit before Sheet write so the verdict is never only in Sheets.
        await session.commit()
        evidence = "; ".join(f"{e.claim} [{e.signal_source}]: {e.excerpt}" for e in result.evidence)
        await asyncio.to_thread(
            sheet.update,
            row,
            {
                "status": "COMPLETED",
                "fit_verdict": result.fit_verdict,
                "confidence": result.confidence,
                "evidence_summary": evidence[:45000],
                "follow_up_question": result.follow_up_question,
                "last_run_at": datetime.now(timezone.utc).isoformat(),
                "error_message": "",
            },
        )
        return True
    except Exception as exc:
        log.exception("Company processing failed for sheet row %s", row.index)
        # Preserve successfully collected signals even if judging fails.
        try:
            if company is not None:
                company.status = "FAILED"
            await session.commit()
        except Exception:
            await session.rollback()
        try:
            await asyncio.to_thread(
                sheet.update,
                row,
                {
                    "status": "FAILED",
                    "fit_verdict": "",
                    "confidence": "",
                    "evidence_summary": "",
                    "follow_up_question": "",
                    "last_run_at": datetime.now(timezone.utc).isoformat(),
                    "error_message": str(exc)[:500],
                },
            )
        except Exception:
            log.exception("Could not write failure to sheet row %s", row.index)
        return False


async def run_pipeline(trigger_type="manual"):
    # Local lock avoids overlapping tasks in one worker; PostgreSQL advisory lock handles replicas.
    async with _local_lock:
        async with engine.connect() as lock_conn:
            locked = True
            if engine.dialect.name == "postgresql":
                locked = bool(await lock_conn.scalar(text("SELECT pg_try_advisory_lock(78149365)")))
            if not locked:
                return
            try:
                await _run(trigger_type)
            finally:
                if engine.dialect.name == "postgresql":
                    await lock_conn.execute(text("SELECT pg_advisory_unlock(78149365)"))
                    await lock_conn.commit()


async def _run(trigger_type):
    settings = get_settings()
    async with SessionLocal() as session:
        run = PipelineRun(
            trigger_type=trigger_type, companies_processed=0, companies_failed=0, summary="Running"
        )
        session.add(run)
        await session.commit()
        run_id = run.id
        try:
            sheet = await asyncio.to_thread(SheetsClient, settings)
            rows = await asyncio.to_thread(sheet.rows)
            seen = set()
            for row in rows:
                try:
                    _, domain = normalize_url(row.website_url)
                except Exception:
                    domain = None
                if domain and domain in seen:
                    try:
                        await asyncio.to_thread(
                            sheet.update,
                            row,
                            {
                                "status": "FAILED",
                                "error_message": "Duplicate domain; keep one row per domain",
                            },
                        )
                    except Exception:
                        log.exception("Unable to mark duplicate row")
                    run.companies_failed += 1
                    await session.commit()
                    continue
                if domain:
                    seen.add(domain)
                if row.status == "COMPLETED":
                    continue
                success = await process_row(session, sheet, row, settings)
                run.companies_processed += int(success)
                run.companies_failed += int(not success)
                await session.commit()
            run.summary = "Finished"
        except Exception as exc:
            log.exception("Pipeline run failed")
            await session.rollback()
            run = await session.get(PipelineRun, run_id)
            run.summary = f"Run failed: {str(exc)[:500]}"
        finally:
            run.finished_at = datetime.now(timezone.utc)
            await session.commit()
