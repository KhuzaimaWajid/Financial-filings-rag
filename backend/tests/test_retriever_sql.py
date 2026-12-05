"""The SQL the retriever generates (executed against Postgres in tests/integration)."""

import re

from app.search.queryparse import SearchFilters
from app.search.sql import (
    build_exists_sql,
    build_keyword_sql,
    build_vector_sql,
)


def squash(sql: str) -> str:
    return re.sub(r"\s+", " ", sql)


def test_unfiltered_vector_search_uses_the_index_friendly_form():
    sql, params = build_vector_sql(SearchFilters(), "[0.1,0.2]", 50)
    sql = squash(sql)
    assert "ORDER BY c.embedding <=> CAST(:qvec AS vector) LIMIT :k" in sql
    assert "MATERIALIZED" not in sql and "f.status = 'ready'" in sql
    assert sql.endswith(") top ORDER BY dist, id")  # ties between equal distances are ordered, not left to chance
    assert params == {"qvec": "[0.1,0.2]", "k": 50}


def test_filtered_vector_search_is_exact_over_the_filtered_set():
    sql, params = build_vector_sql(SearchFilters(("aapl",), (2025,), ("Item 1A. Risk Factors",)), "[1]", 10)
    sql = squash(sql)
    assert "WITH cand AS MATERIALIZED" in sql
    assert "ORDER BY embedding <=> CAST(:qvec AS vector), id LIMIT :k" in sql
    for clause in ("co.ticker = ANY(CAST(:tickers AS text[]))", "f.fiscal_year = ANY(CAST(:years AS integer[]))", "c.section = ANY(CAST(:sections AS text[]))"):
        assert clause in sql
    assert params["tickers"] == ["AAPL"] and params["years"] == [2025]


def test_keyword_sql_ranks_with_ts_rank_cd_and_filters_ready_only():
    sql, params = build_keyword_sql(SearchFilters(("MSFT",), (), ()), "cloud | revenue", 20)
    sql = squash(sql)
    assert "c.tsv @@ to_tsquery('english', :tsq)" in sql
    assert "ORDER BY ts_rank_cd(c.tsv, to_tsquery('english', :tsq), 32) DESC, c.id LIMIT :k" in sql
    assert "f.status = 'ready'" in sql and "co.ticker = ANY" in sql
    assert params["tsq"] == "cloud | revenue"


def test_exists_sql_ignores_section_filter():
    sql, params = build_exists_sql(SearchFilters(("AAPL",), (2030,), ("Item 7. MD&A",)))
    assert "section" not in sql and "sections" not in params
    assert params == {"tickers": ["AAPL"], "years": [2030]}
