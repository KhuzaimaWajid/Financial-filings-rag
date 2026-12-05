"""Search endpoints: the retriever on its own, plus the list of indexed companies."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends
from sqlalchemy import text

from app.api.deps import CurrentUser, get_current_user, get_retriever
from app.api.schemas import CompanyOut, SearchHitOut, SearchRequest, SearchResponse
from app.db import session_scope
from app.search.queryparse import SearchFilters
from app.search.retriever import Retriever

router = APIRouter(tags=["search"])

SQL_COMPANIES_WITH_YEARS = """
SELECT co.ticker, co.name, array_agg(DISTINCT f.fiscal_year ORDER BY f.fiscal_year DESC) AS years
FROM companies co JOIN filings f ON f.company_id = co.id
WHERE f.status = 'ready'
GROUP BY co.ticker, co.name
ORDER BY co.ticker
"""


@router.post("/search", response_model=SearchResponse)
def search(
    body: SearchRequest,
    retriever: Retriever = Depends(get_retriever),
    _user: CurrentUser = Depends(get_current_user),
) -> SearchResponse:
    """Run retrieval only (no LLM). `mode` picks vector, keyword or hybrid; useful for debugging."""
    result = retriever.search(
        body.query,
        mode=body.mode,
        limit=body.limit,
        filters=SearchFilters(tuple(body.tickers), tuple(body.fiscal_years), tuple(body.sections)),
        auto_filters=body.auto_filters,
    )
    return SearchResponse(
        query=result.query,
        mode=result.mode,
        filters=result.filters.to_dict(),
        notes=result.notes,
        hits=[SearchHitOut(**h.to_dict()) for h in result.hits],
        timings_ms=result.timings_ms,
    )


@router.get("/companies", response_model=List[CompanyOut])
def companies(_user: CurrentUser = Depends(get_current_user)) -> List[CompanyOut]:
    """Companies that have at least one searchable filing, with their fiscal years."""
    with session_scope() as s:
        rows = s.execute(text(SQL_COMPANIES_WITH_YEARS)).all()
    return [CompanyOut(ticker=r[0], name=r[1], fiscal_years=list(r[2])) for r in rows]
