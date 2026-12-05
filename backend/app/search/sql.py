"""SQL for retrieval, kept free of any database library so it can be read and tested on its own."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.search.queryparse import SearchFilters

_FROM = (
    "FROM chunks c JOIN filings f ON f.id = c.filing_id "
    "JOIN companies co ON co.id = f.company_id"
)

SQL_COMPANIES = "SELECT ticker, name FROM companies ORDER BY ticker"

SQL_HITS = f"""
SELECT c.id, c.filing_id, c.ordinal, c.section, c.kind, c.text, c.context, c.token_count,
       f.fiscal_year, f.form_type, f.accession_no, f.url, co.ticker, co.name AS company
{_FROM}
WHERE c.id = ANY(CAST(:ids AS bigint[]))
"""


def _filter_sql(filters: SearchFilters, params: Dict[str, Any]) -> str:
    clauses: List[str] = []
    if filters.tickers:
        clauses.append("AND co.ticker = ANY(CAST(:tickers AS text[]))")
        params["tickers"] = [t.upper() for t in filters.tickers]
    if filters.fiscal_years:
        clauses.append("AND f.fiscal_year = ANY(CAST(:years AS integer[]))")
        params["years"] = list(filters.fiscal_years)
    if filters.sections:
        clauses.append("AND c.section = ANY(CAST(:sections AS text[]))")
        params["sections"] = list(filters.sections)
    return " ".join(clauses)


def build_vector_sql(filters: SearchFilters, qvec: str, k: int) -> Tuple[str, Dict[str, Any]]:
    params: Dict[str, Any] = {"qvec": qvec, "k": k}
    extra = _filter_sql(filters, params)
    if filters.is_empty():
        # Inner query: plain "ORDER BY distance LIMIT k" so the HNSW index can serve it.
        # Outer query: equal distances (common with sparse/identical vectors) get a fixed order,
        # otherwise rankings, and therefore fused results and eval numbers, change between runs.
        sql = (
            "SELECT id FROM (SELECT c.id AS id, c.embedding <=> CAST(:qvec AS vector) AS dist "
            f"{_FROM} WHERE f.status = 'ready' AND c.embedding IS NOT NULL "
            "ORDER BY c.embedding <=> CAST(:qvec AS vector) LIMIT :k) top ORDER BY dist, id"
        )
    else:
        sql = (
            f"WITH cand AS MATERIALIZED (SELECT c.id, c.embedding {_FROM} "
            f"WHERE f.status = 'ready' AND c.embedding IS NOT NULL {extra}) "
            "SELECT id FROM cand ORDER BY embedding <=> CAST(:qvec AS vector), id LIMIT :k"
        )
    return sql, params


def build_keyword_sql(filters: SearchFilters, tsquery: str, k: int) -> Tuple[str, Dict[str, Any]]:
    params: Dict[str, Any] = {"tsq": tsquery, "k": k}
    extra = _filter_sql(filters, params)
    sql = (
        f"SELECT c.id {_FROM} "
        f"WHERE f.status = 'ready' AND c.tsv @@ to_tsquery('english', :tsq) {extra} "
        "ORDER BY ts_rank_cd(c.tsv, to_tsquery('english', :tsq), 32) DESC, c.id LIMIT :k"
    )
    return sql, params


def build_exists_sql(filters: SearchFilters) -> Tuple[str, Dict[str, Any]]:
    params: Dict[str, Any] = {}
    extra = _filter_sql(SearchFilters(filters.tickers, filters.fiscal_years, ()), params)
    sql = (
        "SELECT EXISTS (SELECT 1 FROM filings f JOIN companies co ON co.id = f.company_id "
        f"WHERE f.status = 'ready' {extra})"
    )
    return sql, params
