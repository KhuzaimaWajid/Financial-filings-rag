"""Hybrid retrieval over Postgres: keyword (full-text) + vector (pgvector), fused with RRF.

    question --+--> detect companies / years --> SQL filters
               |
               +--> keyword search : to_tsquery OR-query on chunks.tsv (GIN), ranked by ts_rank_cd
               +--> vector search  : cosine distance on chunks.embedding (HNSW)
                                          \\_____________ RRF ______________/ --> top `limit` chunks

Only filings with status 'ready' are searched, so superseded filings and half-ingested
ones never leak into answers.

Vector search and filters: HNSW is an approximate index that applies WHERE *after*
scanning, so a selective filter can leave it with too few rows. When filters are present
we therefore compute exact distances over the (small) filtered set via a MATERIALIZED
CTE, which also keeps the index out of the plan; unfiltered queries use the HNSW index.
"""

from __future__ import annotations

import threading
import time
from contextlib import AbstractContextManager
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.search.embedder import Embedder
from app.search.queryparse import CompanyRegistry, SearchFilters, detect_filters, keyword_tsquery
from app.search.rrf import reciprocal_rank_fusion
from app.search.results import RetrievalConfig, SearchHit, SearchResult
from app.search.sql import (
    SQL_COMPANIES,
    SQL_HITS,
    build_exists_sql,
    build_keyword_sql,
    build_vector_sql,
)

MODES = ("vector", "keyword", "hybrid")
SessionFactory = Callable[[], AbstractContextManager[Session]]

# -- the retriever ---------------------------------------------------------------


class Retriever:
    def __init__(
        self,
        session_factory: SessionFactory,
        embedder: Embedder,
        config: Optional[RetrievalConfig] = None,
    ):
        self._session_factory = session_factory
        self._embedder = embedder
        self.config = config or RetrievalConfig()
        self._registry: Optional[CompanyRegistry] = None
        self._registry_loaded_at = 0.0
        self._registry_lock = threading.Lock()

    # public ----------------------------------------------------------------

    def registry(self, force: bool = False) -> CompanyRegistry:
        with self._registry_lock:
            stale = time.monotonic() - self._registry_loaded_at > self.config.registry_ttl_seconds
            if force or self._registry is None or stale:
                with self._session_factory() as s:
                    rows = [(r[0], r[1]) for r in s.execute(text(SQL_COMPANIES)).all()]
                self._registry = CompanyRegistry.from_rows(rows)
                self._registry_loaded_at = time.monotonic()
            return self._registry

    def search(
        self,
        query: str,
        *,
        mode: str = "hybrid",
        limit: int = 5,
        filters: Optional[SearchFilters] = None,
        auto_filters: bool = True,
    ) -> SearchResult:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        timings: Dict[str, float] = {}
        t0 = time.perf_counter()

        detected = detect_filters(query, self.registry()) if auto_filters else SearchFilters()
        applied = (filters or SearchFilters()).merged_over(detected)
        notes: List[str] = []

        with self._session_factory() as session:
            applied, no_filings = self._resolve_filters(session, applied, notes)
            if no_filings:
                return SearchResult(query, mode, [], applied, notes, True, {"total": _ms(t0)})

            k = max(self.config.candidates, limit)
            rankings: Dict[str, List[int]] = {}
            if mode in ("vector", "hybrid"):
                t = time.perf_counter()
                qvec = _to_pgvector(self._embedder.encode([query])[0])
                timings["embed"] = _ms(t)
                t = time.perf_counter()
                rankings["vector"] = self._run_vector(session, applied, qvec, k)
                timings["vector"] = _ms(t)
            if mode in ("keyword", "hybrid"):
                t = time.perf_counter()
                tsquery = keyword_tsquery(query)
                rankings["keyword"] = self._run_keyword(session, applied, tsquery, k) if tsquery else []
                timings["keyword"] = _ms(t)

            if mode == "hybrid":
                fused = reciprocal_rank_fusion(rankings, k=self.config.rrf_k)
                ordered = [(f.id, f.score, f.ranks) for f in fused[:limit]]
            else:
                only = rankings[mode][:limit]
                ordered = [(cid, 1.0 / (self.config.rrf_k + i), {mode: i}) for i, cid in enumerate(only, 1)]

            hits = self._load_hits(session, ordered)
        timings["total"] = _ms(t0)
        return SearchResult(query, mode, hits, applied, notes, False, timings)

    # internals ---------------------------------------------------------------

    def _resolve_filters(
        self, session: Session, filters: SearchFilters, notes: List[str]
    ) -> Tuple[SearchFilters, bool]:
        """Drop a year filter that matches no filing; report if even the company has none."""
        if filters.is_empty():
            return filters, False
        sql, params = build_exists_sql(filters)
        if session.execute(text(sql), params).scalar_one():
            return filters, False
        if filters.fiscal_years:
            relaxed = SearchFilters(filters.tickers, (), filters.sections)
            sql, params = build_exists_sql(relaxed)
            if session.execute(text(sql), params).scalar_one():
                years = ", ".join(str(y) for y in filters.fiscal_years)
                notes.append(f"No indexed filing for fiscal year {years}; searched the available years instead.")
                return relaxed, False
        notes.append("No indexed filings match the companies or years in the question.")
        return filters, True

    def _run_vector(self, session: Session, filters: SearchFilters, qvec: str, k: int) -> List[int]:
        if filters.is_empty():
            for stmt in (
                f"SET LOCAL hnsw.ef_search = {int(max(self.config.hnsw_ef_search, k))}",
                "SET LOCAL hnsw.iterative_scan = relaxed_order",  # pgvector >= 0.8; ignored if unsupported
            ):
                try:
                    with session.begin_nested():
                        session.execute(text(stmt))
                except Exception:
                    pass
        sql, params = build_vector_sql(filters, qvec, k)
        return [int(r[0]) for r in session.execute(text(sql), params).all()]

    def _run_keyword(self, session: Session, filters: SearchFilters, tsquery: str, k: int) -> List[int]:
        sql, params = build_keyword_sql(filters, tsquery, k)
        return [int(r[0]) for r in session.execute(text(sql), params).all()]

    def _load_hits(
        self, session: Session, ordered: Sequence[Tuple[int, float, Mapping[str, int]]]
    ) -> List[SearchHit]:
        if not ordered:
            return []
        ids = [cid for cid, _, _ in ordered]
        rows = {int(r["id"]): r for r in session.execute(text(SQL_HITS), {"ids": ids}).mappings().all()}
        hits: List[SearchHit] = []
        for cid, score, ranks in ordered:
            r = rows.get(cid)
            if r is None:
                continue
            hits.append(
                SearchHit(
                    chunk_id=cid,
                    filing_id=int(r["filing_id"]),
                    ticker=r["ticker"],
                    company=r["company"],
                    fiscal_year=int(r["fiscal_year"]),
                    form_type=r["form_type"],
                    section=r["section"],
                    kind=r["kind"],
                    text=r["text"],
                    context=r["context"],
                    token_count=int(r["token_count"]),
                    url=r["url"],
                    accession_no=r["accession_no"],
                    score=float(score),
                    vector_rank=ranks.get("vector"),
                    keyword_rank=ranks.get("keyword"),
                )
            )
        return hits


def _to_pgvector(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{float(x):.7g}" for x in vector) + "]"


def _ms(since: float) -> float:
    return round((time.perf_counter() - since) * 1000.0, 2)
