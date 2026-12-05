"""ORM models. Must stay in step with alembic/versions/0001_initial.py.

Hot paths (ingestion upserts, retrieval) use hand-written SQL; the ORM is used for
users, query logging and eval questions. tests/integration/test_schema.py fails if
the two descriptions of the schema drift apart.
"""

from __future__ import annotations

import datetime as dt
from typing import List, Optional

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import EMBEDDING_DIM

FILING_STATUSES = ("pending", "downloaded", "parsed", "ready", "failed", "superseded")
JOB_STEPS = ("fetch", "parse", "embed")
JOB_STATUSES = ("pending", "running", "succeeded", "failed", "skipped")


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("true"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cik: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    ticker: Mapped[str] = mapped_column(String(16), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Filing(Base):
    __tablename__ = "filings"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','downloaded','parsed','ready','failed','superseded')",
            name="ck_filings_status",
        ),
        Index("ix_filings_company_year", "company_id", "fiscal_year"),
        Index("ix_filings_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    form_type: Mapped[str] = mapped_column(String(16), nullable=False)
    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False)
    accession_no: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    filing_date: Mapped[Optional[dt.date]] = mapped_column(Date)
    period_end: Mapped[Optional[dt.date]] = mapped_column(Date)
    raw_path: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=sql_text("'pending'"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("filing_id", "ordinal", name="uq_chunks_filing_ordinal"),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    filing_id: Mapped[int] = mapped_column(ForeignKey("filings.id", ondelete="CASCADE"), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    section: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(8), nullable=False, server_default=sql_text("'text'"))
    context: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[Optional[List[float]]] = mapped_column(Vector(EMBEDDING_DIM), deferred=True)
    tsv: Mapped[Optional[str]] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', context || ' ' || text)", persisted=True), deferred=True
    )


class IngestJob(Base):
    __tablename__ = "ingest_jobs"
    __table_args__ = (
        UniqueConstraint("filing_id", "step", name="uq_ingest_jobs_filing_step"),
        CheckConstraint("step IN ('fetch','parse','embed')", name="ck_ingest_jobs_step"),
        CheckConstraint(
            "status IN ('pending','running','succeeded','failed','skipped')", name="ck_ingest_jobs_status"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filing_id: Mapped[int] = mapped_column(ForeignKey("filings.id", ondelete="CASCADE"), nullable=False)
    step: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=sql_text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    error: Mapped[Optional[str]] = mapped_column(Text)
    started_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class QueryLog(Base):
    __tablename__ = "queries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    cited_chunk_ids: Mapped[List[int]] = mapped_column(
        ARRAY(BigInteger), nullable=False, server_default=sql_text("'{}'")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    tokens_used: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    cached: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    refused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    verification_passed: Mapped[Optional[bool]] = mapped_column(Boolean)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class EvalQuestion(Base):
    __tablename__ = "eval_questions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    expected_chunk_ids: Mapped[List[int]] = mapped_column(
        ARRAY(BigInteger), nullable=False, server_default=sql_text("'{}'")
    )
    answerable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    expected_evidence: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=sql_text("'[]'::jsonb"))
    tags: Mapped[List[str]] = mapped_column(ARRAY(String(32)), nullable=False, server_default=sql_text("'{}'"))
