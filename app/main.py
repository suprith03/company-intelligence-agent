import asyncio
import hmac
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, text
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db import Base, SessionLocal, engine
from app.models import Company, PipelineRun
from app.services.pipeline import run_pipeline

scheduler = AsyncIOScheduler(timezone="UTC")
tasks = set()


def start_run(trigger):
    task = asyncio.create_task(run_pipeline(trigger))
    tasks.add(task)
    task.add_done_callback(tasks.discard)


@asynccontextmanager
async def lifespan(app):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    settings = get_settings()
    if settings.enable_internal_scheduler:
        trigger = (
            IntervalTrigger(seconds=settings.schedule_interval_seconds, timezone="UTC")
            if settings.schedule_interval_seconds
            else CronTrigger.from_crontab(settings.schedule_cron, timezone="UTC")
        )
        scheduler.add_job(
            run_pipeline,
            trigger,
            args=["scheduled"],
            id="pipeline",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    await engine.dispose()


app = FastAPI(title="Company Intelligence Agent", lifespan=lifespan)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="index.html", context={})


@app.get("/health")
async def health():
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")


@app.post("/api/pipeline/run", status_code=202)
async def trigger_run(
    trigger_type: Literal["manual", "github_action"] = "manual",
    x_api_key: str | None = Header(default=None),
):
    key = get_settings().pipeline_api_key
    if key and (not x_api_key or not hmac.compare_digest(key, x_api_key)):
        raise HTTPException(status_code=401, detail="Invalid API key")
    start_run(trigger_type)
    return {"status": "accepted", "trigger_type": trigger_type}


def serialize_company(company, full=False):
    verdicts = sorted(company.verdicts, key=lambda v: v.id, reverse=True)
    signals = sorted(company.signals, key=lambda s: s.id, reverse=True)

    def verdict_dict(v):
        return {
            "id": v.id,
            "fit_verdict": v.fit_verdict,
            "confidence": v.confidence,
            "reasoning": v.reasoning,
            "evidence": v.evidence_citations,
            "follow_up_question": v.follow_up_question,
            "model_used": v.model_used,
            "created_at": v.created_at,
        }

    def signal_dict(s):
        return {
            "id": s.id,
            "signal_type": s.signal_type,
            "source_url": s.source_url,
            "payload": s.payload_json,
            "status": s.status,
            "error": s.error,
            "fetched_at": s.fetched_at,
        }

    return {
        "id": company.id,
        "company_name": company.company_name,
        "website_url": company.website_url,
        "sheet_row_index": company.sheet_row_index,
        "status": company.status,
        "updated_at": company.updated_at,
        "latest_verdict": verdict_dict(verdicts[0]) if verdicts else None,
        "signals": [signal_dict(s) for s in (signals if full else signals[:4])],
        **({"verdicts": [verdict_dict(v) for v in verdicts]} if full else {}),
    }


@app.get("/api/runs")
async def list_runs():
    async with SessionLocal() as session:
        runs = (
            await session.scalars(select(PipelineRun).order_by(PipelineRun.id.desc()).limit(50))
        ).all()
        return [
            {
                "id": r.id,
                "trigger_type": r.trigger_type,
                "started_at": r.started_at,
                "finished_at": r.finished_at,
                "companies_processed": r.companies_processed,
                "companies_failed": r.companies_failed,
                "summary": r.summary,
            }
            for r in runs
        ]


@app.get("/api/companies")
async def list_companies(status: str | None = None, fit_verdict: str | None = None):
    async with SessionLocal() as session:
        query = (
            select(Company)
            .options(selectinload(Company.signals), selectinload(Company.verdicts))
            .order_by(Company.id.desc())
        )
        if status:
            query = query.where(Company.status == status.upper())
        companies = (await session.scalars(query)).all()
        result = [serialize_company(c) for c in companies]
        return [
            c
            for c in result
            if not fit_verdict
            or (c["latest_verdict"] and c["latest_verdict"]["fit_verdict"] == fit_verdict.upper())
        ]


@app.get("/api/companies/{company_id}")
async def company_detail(company_id: int):
    async with SessionLocal() as session:
        company = await session.scalar(
            select(Company)
            .where(Company.id == company_id)
            .options(selectinload(Company.signals), selectinload(Company.verdicts))
        )
        if not company:
            raise HTTPException(status_code=404, detail="Company not found")
        return serialize_company(company, full=True)
