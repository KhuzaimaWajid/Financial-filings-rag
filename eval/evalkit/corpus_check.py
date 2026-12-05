"""Check a question file against the database: does every piece of evidence exist?

Questions whose evidence is not in the corpus make the metrics meaningless (the retriever
cannot be blamed for failing to find text that is not there). Run this whenever you add
questions or re-ingest.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any, Callable, Dict, List, Sequence

from sqlalchemy import text

from evalkit.dataset import Question, normalize

_COMMON = """
SELECT count(*) FROM chunks c
JOIN filings f ON f.id = c.filing_id
JOIN companies co ON co.id = f.company_id
WHERE co.ticker = :ticker AND f.fiscal_year = :year AND f.status = 'ready'
  AND position(CAST(:needle AS text) IN regexp_replace(lower(c.text), '\\s+', ' ', 'g')) > 0
"""
SQL_WITH_SECTION = _COMMON + " AND lower(c.section) LIKE CAST(:section AS text) || '%'"
SQL_NO_SECTION = _COMMON
SQL_CORPUS = """
SELECT (SELECT count(*) FROM filings WHERE status = 'ready') AS filings,
       (SELECT count(*) FROM chunks c JOIN filings f ON f.id = c.filing_id WHERE f.status = 'ready') AS chunks
"""


def corpus_size(session_factory: Callable[[], AbstractContextManager[Any]]) -> Dict[str, int]:
    with session_factory() as s:
        filings, chunks = s.execute(text(SQL_CORPUS)).one()
    return {"filings": int(filings), "chunks": int(chunks)}


def check_evidence(
    session_factory: Callable[[], AbstractContextManager[Any]], questions: Sequence[Question]
) -> List[str]:
    """Returns one problem per evidence item that matches no stored chunk."""
    problems: List[str] = []
    with session_factory() as s:
        for q in questions:
            for e in q.evidence:
                params: Dict[str, Any] = {"ticker": e.ticker, "year": e.fiscal_year, "needle": normalize(e.contains)}
                if e.section:
                    params["section"] = normalize(e.section)
                    n = s.execute(text(SQL_WITH_SECTION), params).scalar_one()
                else:
                    n = s.execute(text(SQL_NO_SECTION), params).scalar_one()
                if n == 0:
                    problems.append(
                        f"{q.id}: no chunk of {e.ticker} FY{e.fiscal_year}"
                        + (f" in '{e.section}'" if e.section else "")
                        + f" contains {e.contains!r}"
                    )
    return problems
