"""Database operations for ingestion. Plain SQL, every statement safe to run twice.

Idempotency rules:
  * companies   upsert on cik
  * filings     upsert on accession_no (UNIQUE) -> re-discovering a filing never duplicates it
  * chunks      upsert on (filing_id, ordinal); an unchanged chunk keeps its embedding
  * ingest_jobs upsert on (filing_id, step); attempts counts every run
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.edgar.fetcher import FilingRef
from app.ingest.chunker import ChunkData
from app.ingest.sections import ITEM_LABELS, SUBSTANTIVE_ITEMS

FILING_COLUMNS = (
    "f.id, f.company_id, f.form_type, f.fiscal_year, f.accession_no, f.url, f.status, "
    "f.raw_path, f.filing_date, co.cik, co.ticker, co.name"
)

SQL_UPSERT_COMPANY = """
INSERT INTO companies (cik, ticker, name) VALUES (:cik, :ticker, :name)
ON CONFLICT (cik) DO UPDATE SET ticker = EXCLUDED.ticker, name = EXCLUDED.name
RETURNING id
"""

SQL_UPSERT_FILING = """
INSERT INTO filings (company_id, form_type, fiscal_year, accession_no, url, filing_date, period_end)
VALUES (:company_id, :form_type, :fiscal_year, :accession_no, :url, :filing_date, :period_end)
ON CONFLICT (accession_no) DO UPDATE SET url = EXCLUDED.url, updated_at = now()
RETURNING id, (xmax = 0) AS inserted
"""

SQL_GET_FILING = f"""
SELECT {FILING_COLUMNS}
FROM filings f JOIN companies co ON co.id = f.company_id
WHERE f.id = :id
"""

SQL_BEGIN_STEP = """
INSERT INTO ingest_jobs (filing_id, step, status, attempts, started_at, updated_at)
VALUES (:filing_id, :step, 'running', 1, now(), now())
ON CONFLICT (filing_id, step) DO UPDATE SET
    status = 'running', attempts = ingest_jobs.attempts + 1, error = NULL,
    started_at = now(), finished_at = NULL, updated_at = now()
"""

SQL_FINISH_STEP = """
UPDATE ingest_jobs SET status = :status, error = :error, finished_at = now(), updated_at = now()
WHERE filing_id = :filing_id AND step = :step
"""

SQL_NOTE_STEP_ERROR = """
UPDATE ingest_jobs SET error = :error, updated_at = now()
WHERE filing_id = :filing_id AND step = :step
"""

SQL_SET_STATUS = "UPDATE filings SET status = :status, updated_at = now() WHERE id = :id"

SQL_SET_RAW = """
UPDATE filings SET raw_path = :raw_path, status = 'downloaded', updated_at = now()
WHERE id = :id AND status NOT IN ('superseded')
"""

SQL_ADVISORY_LOCK = "SELECT pg_advisory_xact_lock(1001, :filing_id)"

SQL_UPSERT_CHUNK = """
INSERT INTO chunks (filing_id, ordinal, section, kind, context, text, token_count, content_hash)
VALUES (:filing_id, :ordinal, :section, :kind, :context, :text, :token_count, :content_hash)
ON CONFLICT (filing_id, ordinal) DO UPDATE SET
    section = EXCLUDED.section,
    kind = EXCLUDED.kind,
    context = EXCLUDED.context,
    text = EXCLUDED.text,
    token_count = EXCLUDED.token_count,
    embedding = CASE WHEN chunks.content_hash = EXCLUDED.content_hash THEN chunks.embedding ELSE NULL END,
    content_hash = EXCLUDED.content_hash
"""

SQL_DELETE_STALE_CHUNKS = "DELETE FROM chunks WHERE filing_id = :filing_id AND ordinal >= :n"

SQL_PENDING_EMBEDDINGS = """
SELECT id, context, text FROM chunks
WHERE filing_id = :filing_id AND embedding IS NULL
ORDER BY ordinal LIMIT :n
"""

SQL_COUNT_PENDING = "SELECT count(*) FROM chunks WHERE filing_id = :filing_id AND embedding IS NULL"
SQL_COUNT_CHUNKS = "SELECT count(*) FROM chunks WHERE filing_id = :filing_id"

SQL_SAVE_EMBEDDING = "UPDATE chunks SET embedding = CAST(:embedding AS vector) WHERE id = :id"

SQL_SUBSTANTIVE = """
SELECT EXISTS (SELECT 1 FROM chunks WHERE filing_id = :filing_id AND section = ANY(CAST(:labels AS text[])))
"""

SQL_SUPERSEDE = """
UPDATE filings SET status = 'superseded', updated_at = now()
WHERE company_id = :company_id AND fiscal_year = :fiscal_year AND id <> :id
  AND status <> 'superseded'
  AND (filing_date IS NULL OR CAST(:filing_date AS date) IS NULL OR filing_date < CAST(:filing_date AS date))
RETURNING id
"""


@dataclass(frozen=True)
class FilingRow:
    id: int
    company_id: int
    form_type: str
    fiscal_year: int
    accession_no: str
    url: str
    status: str
    raw_path: Optional[str]
    filing_date: Optional[date]
    cik: int
    ticker: str
    name: str


class PermanentIngestError(Exception):
    """A step cannot succeed by retrying (missing file, no text extracted, ...)."""


def content_hash(context: str, body: str) -> str:
    return hashlib.sha256(f"{context}\n{body}".encode("utf-8")).hexdigest()


def to_pgvector(vector: Sequence[float]) -> str:
    """pgvector text format: '[0.1,0.2,...]' (cast with CAST(:v AS vector))."""
    return "[" + ",".join(f"{float(x):.7g}" for x in vector) + "]"


# -- companies / filings ----------------------------------------------------


def upsert_company(session: Session, cik: int, ticker: str, name: str) -> int:
    row = session.execute(text(SQL_UPSERT_COMPANY), {"cik": cik, "ticker": ticker.upper(), "name": name})
    return int(row.scalar_one())


def upsert_filing(session: Session, company_id: int, ref: FilingRef) -> tuple[int, bool]:
    row = session.execute(
        text(SQL_UPSERT_FILING),
        {
            "company_id": company_id,
            "form_type": ref.form_type,
            "fiscal_year": ref.fiscal_year,
            "accession_no": ref.accession_no,
            "url": ref.url,
            "filing_date": ref.filing_date,
            "period_end": ref.period_end,
        },
    ).one()
    return int(row.id), bool(row.inserted)


def load_filing(session: Session, filing_id: int) -> Optional[FilingRow]:
    row = session.execute(text(SQL_GET_FILING), {"id": filing_id}).mappings().first()
    return FilingRow(**dict(row)) if row else None


def set_status(session: Session, filing_id: int, status: str) -> None:
    session.execute(text(SQL_SET_STATUS), {"id": filing_id, "status": status})


def set_raw_downloaded(session: Session, filing_id: int, raw_path: str) -> None:
    session.execute(text(SQL_SET_RAW), {"id": filing_id, "raw_path": raw_path})


# -- job tracking -----------------------------------------------------------


def begin_step(session: Session, filing_id: int, step: str) -> None:
    session.execute(text(SQL_BEGIN_STEP), {"filing_id": filing_id, "step": step})


def finish_step(
    session: Session, filing_id: int, step: str, status: str = "succeeded", error: Optional[str] = None
) -> None:
    session.execute(
        text(SQL_FINISH_STEP),
        {"filing_id": filing_id, "step": step, "status": status, "error": (error or None) and error[:2000]},
    )


def note_step_error(session: Session, filing_id: int, step: str, error: str) -> None:
    session.execute(text(SQL_NOTE_STEP_ERROR), {"filing_id": filing_id, "step": step, "error": error[:2000]})


def mark_failed(session: Session, filing_id: int, step: str, error: str) -> None:
    """Final failure: the job row and the filing both say so, with the reason."""
    session.execute(
        text(
            "INSERT INTO ingest_jobs (filing_id, step, status, attempts, updated_at) "
            "VALUES (:filing_id, :step, 'failed', 1, now()) ON CONFLICT (filing_id, step) DO NOTHING"
        ),
        {"filing_id": filing_id, "step": step},
    )
    finish_step(session, filing_id, step, status="failed", error=error)
    session.execute(
        text("UPDATE filings SET status = 'failed', updated_at = now() WHERE id = :id AND status <> 'superseded'"),
        {"id": filing_id},
    )


# -- chunks ------------------------------------------------------------------


def replace_chunks(
    session: Session, filing_id: int, chunks: Sequence[ChunkData], contexts: Mapping[str, str]
) -> int:
    """Upsert the filing's chunks and delete leftovers from an older chunking run.

    `contexts` maps section label -> context header. Chunks whose context+text did
    not change keep their embedding, so re-chunking after a tweak only re-embeds
    what actually changed. Runs under an advisory lock so two workers processing
    the same filing serialise instead of interleaving.
    """
    session.execute(text(SQL_ADVISORY_LOCK), {"filing_id": filing_id})
    rows: List[Dict[str, Any]] = []
    for c in chunks:
        context = contexts[c.section]
        rows.append(
            {
                "filing_id": filing_id,
                "ordinal": c.ordinal,
                "section": c.section,
                "kind": c.kind,
                "context": context,
                "text": c.text,
                "token_count": c.token_count,
                "content_hash": content_hash(context, c.text),
            }
        )
    for start in range(0, len(rows), 500):
        session.execute(text(SQL_UPSERT_CHUNK), rows[start : start + 500])
    session.execute(text(SQL_DELETE_STALE_CHUNKS), {"filing_id": filing_id, "n": len(rows)})
    return len(rows)


def pending_embeddings(session: Session, filing_id: int, limit: int) -> List[Mapping[str, Any]]:
    rows = session.execute(text(SQL_PENDING_EMBEDDINGS), {"filing_id": filing_id, "n": limit}).mappings().all()
    return [{"id": r["id"], "context": r["context"], "text": r["text"]} for r in rows]


def count_pending_embeddings(session: Session, filing_id: int) -> int:
    return int(session.execute(text(SQL_COUNT_PENDING), {"filing_id": filing_id}).scalar_one())


def count_chunks(session: Session, filing_id: int) -> int:
    return int(session.execute(text(SQL_COUNT_CHUNKS), {"filing_id": filing_id}).scalar_one())


def save_embeddings(session: Session, ids: Sequence[int], vectors: Sequence[Sequence[float]]) -> None:
    params = [{"id": i, "embedding": to_pgvector(v)} for i, v in zip(ids, vectors)]
    session.execute(text(SQL_SAVE_EMBEDDING), params)


# -- finishing a filing -------------------------------------------------------

_SUBSTANTIVE_LABELS = [ITEM_LABELS[i] for i in sorted(SUBSTANTIVE_ITEMS)]


def finalize_filing(session: Session, row: FilingRow) -> List[int]:
    """Mark the filing searchable; supersede older versions if this is a full amendment.

    A 10-K/A replaces the original only if it carries core content. A Part III-only
    amendment (directors, pay) must not hide the original's risk factors and MD&A.
    Returns the ids of filings that were superseded.
    """
    set_status(session, row.id, "ready")
    if row.form_type != "10-K/A":
        return []
    substantive = bool(
        session.execute(text(SQL_SUBSTANTIVE), {"filing_id": row.id, "labels": _SUBSTANTIVE_LABELS}).scalar_one()
    )
    if not substantive:
        return []
    result = session.execute(
        text(SQL_SUPERSEDE),
        {
            "company_id": row.company_id,
            "fiscal_year": row.fiscal_year,
            "id": row.id,
            "filing_date": row.filing_date,
        },
    )
    return [int(r[0]) for r in result.all()]
