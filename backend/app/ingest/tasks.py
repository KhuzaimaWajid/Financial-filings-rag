"""Celery tasks for ingestion.

    sync_universe(tickers)  -> resolves tickers to CIKs, fans out one sync_company each
    sync_company(cik, ...)  -> lists the company's 10-K filings, upserts them, and starts
                               a fetch -> parse -> embed chain for each unfinished one
    fetch_filing / parse_filing / embed_filing -> one step each, idempotent

Chains use immutable signatures (`.si`) so a step never depends on the previous
step's return value; each step reads the filing's state from the database.
"""

from __future__ import annotations

import logging
from typing import Any, List, Optional, Sequence

import redis
from celery import Task, chain
from sqlalchemy.exc import OperationalError

from app.celery_app import celery
from app.config import Settings, get_settings
from app.db import session_scope
from app.edgar.client import EdgarClient, TransientEdgarError
from app.edgar.fetcher import (
    SUBMISSIONS_URL,
    TICKERS_URL,
    pad_cik,
    parse_company_tickers,
    parse_submissions,
    select_fiscal_window,
)
from app.ingest import pipeline, service
from app.ratelimit import RateLimiter, RedisTokenBucket

log = logging.getLogger(__name__)

SEC_BUCKET_KEY = "ratelimit:sec-edgar"
STEP_BY_TASK = {
    "ingest.fetch_filing": "fetch",
    "ingest.parse_filing": "parse",
    "ingest.embed_filing": "embed",
}
RETRYABLE = (TransientEdgarError, OperationalError, redis.RedisError)


def build_edgar_client(settings: Settings) -> EdgarClient:
    """One client per task call; the token bucket lives in Redis and is shared by all workers."""
    redis_client = redis.Redis.from_url(settings.redis_url)
    limiter = RateLimiter(
        RedisTokenBucket(redis_client),
        SEC_BUCKET_KEY,
        rate=settings.sec_rate_per_sec,
        capacity=settings.sec_burst,
    )
    return EdgarClient(settings.sec_user_agent, limiter, max_retries=settings.sec_max_retries)


class IngestTask(Task):  # type: ignore[misc]
    """Records a final failure on the filing's job row (retries are not failures)."""

    abstract = True

    def on_failure(self, exc: BaseException, task_id: str, args: Sequence[Any], kwargs: dict, einfo: Any) -> None:
        step = STEP_BY_TASK.get(self.name or "")
        filing_id: Optional[int] = None
        if args:
            filing_id = int(args[0])
        elif "filing_id" in kwargs:
            filing_id = int(kwargs["filing_id"])
        if step is None:
            return
        try:
            pipeline.record_failure(filing_id, step, exc)
        except Exception:  # never mask the original failure
            log.exception("could not record failure for filing %s step %s", filing_id, step)


_retry = dict(
    autoretry_for=RETRYABLE,
    retry_backoff=30,
    retry_backoff_max=900,
    retry_jitter=True,
    max_retries=6,
)


@celery.task(name="ingest.fetch_filing", base=IngestTask, bind=True, **_retry)
def fetch_filing(self: Task, filing_id: int) -> str:
    settings = get_settings()
    return pipeline.run_fetch(filing_id, build_edgar_client(settings), settings)


@celery.task(name="ingest.parse_filing", base=IngestTask, bind=True, **_retry)
def parse_filing(self: Task, filing_id: int, force: bool = False) -> str:
    return pipeline.run_parse(filing_id, get_settings(), force=force)


@celery.task(name="ingest.embed_filing", base=IngestTask, bind=True, **_retry)
def embed_filing(self: Task, filing_id: int) -> str:
    return pipeline.run_embed(filing_id, get_settings())


def schedule_filing(filing_id: int, *, force_parse: bool = False) -> None:
    """Queue fetch -> parse -> embed for one filing."""
    chain(
        fetch_filing.si(filing_id),
        parse_filing.si(filing_id, force_parse),
        embed_filing.si(filing_id),
    ).apply_async()


@celery.task(name="ingest.sync_company", base=Task, bind=True, **_retry)
def sync_company(self: Task, cik: int, ticker: str, name: str, years: Optional[int] = None) -> int:
    """Discover a company's recent 10-Ks and schedule the unfinished ones. Returns how many."""
    settings = get_settings()
    years = years or settings.ingest_years
    client = build_edgar_client(settings)
    payload = client.get_json(SUBMISSIONS_URL.format(cik10=pad_cik(cik)))
    refs = select_fiscal_window(parse_submissions(payload, cik), years)

    to_schedule: List[int] = []
    with session_scope() as s:
        company_id = service.upsert_company(s, cik, ticker, name)
        for ref in refs:
            filing_id, _ = service.upsert_filing(s, company_id, ref)
            row = service.load_filing(s, filing_id)
            if row is not None and row.status not in {"ready", "superseded"}:
                to_schedule.append(filing_id)
    for filing_id in to_schedule:
        schedule_filing(filing_id)
    log.info("%s: %d filings found, %d scheduled", ticker, len(refs), len(to_schedule))
    return len(to_schedule)


@celery.task(name="ingest.sync_universe", base=Task, bind=True, **_retry)
def sync_universe(self: Task, tickers: Sequence[str], years: Optional[int] = None) -> int:
    """Resolve tickers via SEC's company list and queue sync_company for each. Returns how many."""
    settings = get_settings()
    client = build_edgar_client(settings)
    known = parse_company_tickers(client.get_json(TICKERS_URL))
    queued = 0
    for raw in tickers:
        info = known.get(raw.strip().upper())
        if info is None:
            log.warning("ticker %s not found in SEC company list; skipped", raw)
            continue
        sync_company.apply_async(args=[info.cik, info.ticker, info.name, years], queue="ingest")
        queued += 1
    return queued
