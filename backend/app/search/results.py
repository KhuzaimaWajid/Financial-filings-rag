"""Plain data types shared by retrieval, answering and evaluation (no database imports)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from app.search.queryparse import SearchFilters


@dataclass(frozen=True)
class SearchHit:
    chunk_id: int
    filing_id: int
    ticker: str
    company: str
    fiscal_year: int
    form_type: str
    section: str
    kind: str
    text: str
    context: str
    token_count: int
    url: str
    accession_no: str
    score: float
    vector_rank: Optional[int] = None
    keyword_rank: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "ticker": self.ticker,
            "company": self.company,
            "fiscal_year": self.fiscal_year,
            "form_type": self.form_type,
            "section": self.section,
            "kind": self.kind,
            "text": self.text,
            "url": self.url,
            "accession_no": self.accession_no,
            "score": self.score,
            "vector_rank": self.vector_rank,
            "keyword_rank": self.keyword_rank,
        }


@dataclass
class SearchResult:
    query: str
    mode: str
    hits: List[SearchHit]
    filters: SearchFilters
    notes: List[str] = field(default_factory=list)
    no_matching_filings: bool = False
    timings_ms: Dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalConfig:
    candidates: int = 50
    rrf_k: int = 60
    hnsw_ef_search: int = 100
    registry_ttl_seconds: float = 300.0
