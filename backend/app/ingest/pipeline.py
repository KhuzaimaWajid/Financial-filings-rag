"""The ingestion steps as plain functions (Celery tasks are thin wrappers).

Every step:
  1. looks at the filing's state and skips itself if the work is already done,
  2. records the attempt in ingest_jobs,
  3. does the work (network / CPU outside any open DB transaction),
  4. writes results with idempotent upserts and marks the step finished.

So a crash or retry at any point can be re-run without creating duplicates.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

from app.config import CORPUS_VERSION_KEY, Settings
from app.db import session_scope
from app.edgar.client import EdgarClient, TransientEdgarError
from app.ingest import service, storage
from app.ingest.chunker import ChunkConfig, build_context, process_filing_html
from app.ingest.service import PermanentIngestError
from app.search.embedder import Embedder, get_embedder

log = logging.getLogger(__name__)

_DONE_FETCH = {"downloaded", "parsed", "ready"}


def chunk_config(settings: Settings) -> ChunkConfig:
    return ChunkConfig(
        max_tokens=settings.chunk_max_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
        table_max_tokens=settings.table_max_tokens,
    )


def run_fetch(filing_id: int, client: EdgarClient, settings: Settings) -> str:
    with session_scope() as s:
        row = service.load_filing(s, filing_id)
        if row is None:
            raise PermanentIngestError(f"filing {filing_id} not found")
        if row.status == "superseded":
            service.begin_step(s, filing_id, "fetch")
            service.finish_step(s, filing_id, "fetch", status="skipped")
            return "skipped"
        if row.status in _DONE_FETCH and storage.exists_nonempty(row.raw_path):
            service.begin_step(s, filing_id, "fetch")
            service.finish_step(s, filing_id, "fetch", status="skipped")
            return "skipped"
        service.begin_step(s, filing_id, "fetch")

    try:
        data = client.get_bytes(row.url)
        if not data:
            raise PermanentIngestError(f"empty document at {row.url}")
        suffix = os.path.splitext(row.url)[1] or ".htm"
        path = storage.raw_path_for(settings.raw_filings_dir, row.cik, row.accession_no, suffix)
        storage.write_atomic(path, data)
    except TransientEdgarError as exc:
        with session_scope() as s:
            service.note_step_error(s, filing_id, "fetch", str(exc))
        raise

    with session_scope() as s:
        service.set_raw_downloaded(s, filing_id, path)
        service.finish_step(s, filing_id, "fetch")
    return "fetched"


def run_parse(filing_id: int, settings: Settings, force: bool = False) -> str:
    with session_scope() as s:
        row = service.load_filing(s, filing_id)
        if row is None:
            raise PermanentIngestError(f"filing {filing_id} not found")
        if row.status == "superseded" or (row.status in {"parsed", "ready"} and not force):
            service.begin_step(s, filing_id, "parse")
            service.finish_step(s, filing_id, "parse", status="skipped")
            return "skipped"
        if not storage.exists_nonempty(row.raw_path):
            raise PermanentIngestError("raw document is missing on disk; run the fetch step first")
        service.begin_step(s, filing_id, "parse")

    assert row.raw_path is not None
    parsed = process_filing_html(storage.read_bytes(row.raw_path), chunk_config(settings))
    if not parsed.chunks:
        raise PermanentIngestError("no text could be extracted from the filing")
    contexts = {
        label: build_context(row.name, row.ticker, row.form_type, row.fiscal_year, label)
        for label in {c.section for c in parsed.chunks}
    }

    with session_scope() as s:
        count = service.replace_chunks(s, filing_id, parsed.chunks, contexts)
        service.set_status(s, filing_id, "parsed")
        service.finish_step(s, filing_id, "parse")
    return f"{count} chunks, {parsed.n_tables} tables, sections={len(parsed.sections)}"


def run_embed(filing_id: int, settings: Settings, embedder: Optional[Embedder] = None) -> str:
    """Embed every chunk that has no vector yet, then make the filing searchable.

    Safe to re-run: only chunks with embedding IS NULL are touched, so a retry after a
    crash continues where it stopped, and an unchanged filing is skipped.
    """
    embedder = embedder or get_embedder(settings)
    with session_scope() as s:
        row = service.load_filing(s, filing_id)
        if row is None:
            raise PermanentIngestError(f"filing {filing_id} not found")
        if row.status == "superseded":
            service.begin_step(s, filing_id, "embed")
            service.finish_step(s, filing_id, "embed", status="skipped")
            return "skipped"
        if row.status not in {"parsed", "ready"}:
            raise PermanentIngestError(f"cannot embed a filing in status {row.status!r}; parse it first")
        if service.count_chunks(s, filing_id) == 0:
            raise PermanentIngestError("filing has no chunks to embed")
        if row.status == "ready" and service.count_pending_embeddings(s, filing_id) == 0:
            service.begin_step(s, filing_id, "embed")
            service.finish_step(s, filing_id, "embed", status="skipped")
            return "skipped"
        service.begin_step(s, filing_id, "embed")

    embedded = 0
    while True:
        with session_scope() as s:
            batch = service.pending_embeddings(s, filing_id, settings.embedding_batch_size * 4)
        if not batch:
            break
        vectors = embedder.encode([f"{b['context']}\n{b['text']}" for b in batch])
        if len(vectors) != len(batch):
            raise RuntimeError(f"embedder returned {len(vectors)} vectors for {len(batch)} chunks")
        with session_scope() as s:
            service.save_embeddings(s, [int(b["id"]) for b in batch], vectors)
        embedded += len(batch)

    with session_scope() as s:
        current = service.load_filing(s, filing_id)
        assert current is not None
        superseded = service.finalize_filing(s, current)
        service.finish_step(s, filing_id, "embed")
    _bump_corpus_version(settings)
    return f"embedded {embedded} chunks; superseded {len(superseded)} older filings"


def _bump_corpus_version(settings: Settings) -> None:
    """Invalidate cached answers: the index changed. Best effort, never fails the step."""
    try:
        import redis

        redis.Redis.from_url(settings.redis_url).incr(CORPUS_VERSION_KEY)
    except Exception:
        # Cached answers may stay stale until their TTL expires; say so instead of hiding it.
        log.warning("could not bump the corpus version; cached answers may be stale", exc_info=True)


def record_failure(filing_id: Optional[int], step: str, exc: BaseException) -> None:
    """Called once when a step has failed for good (retries exhausted or not retryable)."""
    if filing_id is None:
        return
    with session_scope() as s:
        service.mark_failed(s, filing_id, step, f"{type(exc).__name__}: {exc}")


def log_step_error(filing_id: int, step: str, exc: BaseException) -> None:
    with session_scope() as s:
        service.note_step_error(s, filing_id, step, f"{type(exc).__name__}: {exc}")
