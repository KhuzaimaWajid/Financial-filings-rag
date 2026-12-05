"""Request / response models for the HTTP API."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class FilterFields(BaseModel):
    tickers: List[str] = Field(default_factory=list, max_length=10, description="e.g. ['AAPL']")
    fiscal_years: List[int] = Field(default_factory=list, max_length=10)
    sections: List[str] = Field(default_factory=list, max_length=10, description="e.g. ['Item 1A. Risk Factors']")
    auto_filters: bool = Field(True, description="Also detect companies and years named in the question")


class SearchRequest(FilterFields):
    query: str = Field(min_length=2, max_length=500)
    mode: Literal["vector", "keyword", "hybrid"] = "hybrid"
    limit: int = Field(5, ge=1, le=20)


class SearchHitOut(BaseModel):
    chunk_id: int
    ticker: str
    company: str
    fiscal_year: int
    form_type: str
    section: str
    kind: str
    text: str
    url: str
    accession_no: str
    score: float
    vector_rank: Optional[int] = None
    keyword_rank: Optional[int] = None


class SearchResponse(BaseModel):
    query: str
    mode: str
    filters: Dict[str, List[Any]]
    notes: List[str]
    hits: List[SearchHitOut]
    timings_ms: Dict[str, float]


class AskRequest(FilterFields):
    question: str = Field(min_length=3, max_length=500)


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=200)


class UserOut(BaseModel):
    id: int
    email: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class CompanyOut(BaseModel):
    ticker: str
    name: str
    fiscal_years: List[int]
