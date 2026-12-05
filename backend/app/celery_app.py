"""Celery application.

Queues:
  ingest  network-bound work (EDGAR discovery + download), rate-limited
  parse   CPU-bound HTML parsing and chunking
  embed   embedding model; run with concurrency 1 so the model is loaded once

Reliability settings: tasks are acknowledged only after they finish
(`task_acks_late`) and re-queued if a worker dies (`task_reject_on_worker_lost`),
prefetch is 1 so one slow task cannot hoard a backlog. Because every step is
idempotent, a redelivered task is harmless.
"""

from __future__ import annotations

from celery import Celery
from kombu import Queue

from app.config import get_settings

_settings = get_settings()

celery = Celery("finrag", broker=_settings.celery_broker_url, include=["app.ingest.tasks"])
celery.conf.update(
    task_default_queue="ingest",
    task_queues=(Queue("ingest"), Queue("parse"), Queue("embed")),
    task_routes={
        "ingest.sync_universe": {"queue": "ingest"},
        "ingest.sync_company": {"queue": "ingest"},
        "ingest.fetch_filing": {"queue": "ingest"},
        "ingest.parse_filing": {"queue": "parse"},
        "ingest.embed_filing": {"queue": "embed"},
    },
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_ignore_result=True,
    task_track_started=True,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600},
    timezone="UTC",
    enable_utc=True,
)
