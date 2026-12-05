"""Hybrid retrieval on real Postgres + pgvector, with the offline hashing embedder."""

from contextlib import contextmanager
from datetime import date

import pytest

from app.db import session_scope
from app.edgar.fetcher import FilingRef
from app.ingest import service
from app.ingest.chunker import ChunkConfig, build_context, process_filing_html
from app.search.embedder import HashingEmbedder
from app.search.queryparse import SearchFilters
from app.search.retriever import RetrievalConfig, Retriever

CORPUS = [
    (1, "ACME", "Acme Robotics, Inc.", 2025,
     "Our robots depend on a single source supplier for semiconductor components. A shortage of chips could halt production and delay customer shipments.",
     "Revenue grew 12% as warehouse automation demand rose."),
    (1, "ACME", "Acme Robotics, Inc.", 2024,
     "Component scarcity and tariffs on imported motors raised our costs last year.",
     "Revenue grew 8% in fiscal 2024 on strong demand for robotic arms."),
    (2, "CTSO", "Contoso Energy Corp", 2025,
     "Volatile crude oil prices and stricter climate regulation could reduce demand for our products and increase compliance costs.",
     "Capital expenditures totaled $4.2 billion, mostly for offshore wind projects."),
    (3, "FBKM", "Fabrikam Therapeutics, Inc.", 2025,
     "Clinical trials may fail and FDA approval of FBK-204 could be delayed or denied, which would harm our business.",
     "Research and development expense increased to $310 million."),
]


def page(name, risk, mdna):
    return (
        f"<html><body><p>Item 1. Business</p><div>{name} operates worldwide.</div>"
        f"<p>Item 1A. Risk Factors</p><div>{risk}</div>"
        f"<p>Item 7. Management's Discussion and Analysis</p><div>{mdna}</div></body></html>"
    )


@pytest.fixture()
def retriever(db_url, session):
    embedder = HashingEmbedder()
    for i, (cik, ticker, name, fy, risk, mdna) in enumerate(CORPUS, start=1):
        company_id = service.upsert_company(session, cik, ticker, name)
        ref = FilingRef(cik, f"000000000{cik}-{fy % 100}-00000{i}", "10-K", date(fy + 1, 2, 1), date(fy, 12, 31), fy, "x.htm", "http://x")
        filing_id, _ = service.upsert_filing(session, company_id, ref)
        parsed = process_filing_html(page(name, risk, mdna), ChunkConfig())
        contexts = {c.section: build_context(name, ticker, "10-K", fy, c.section) for c in parsed.chunks}
        service.replace_chunks(session, filing_id, parsed.chunks, contexts)
        pending = service.pending_embeddings(session, filing_id, 1000)
        vectors = embedder.encode([f"{p['context']}\n{p['text']}" for p in pending])
        service.save_embeddings(session, [p["id"] for p in pending], vectors)
        service.finalize_filing(session, service.load_filing(session, filing_id))
    session.commit()

    @contextmanager
    def factory():
        with session_scope(db_url) as s:
            yield s

    return Retriever(factory, embedder, RetrievalConfig(candidates=20))


def test_keyword_vector_and_hybrid_all_find_the_supplier_risk(retriever):
    for mode in ("keyword", "vector", "hybrid"):
        res = retriever.search("semiconductor chip shortage halting production", mode=mode, limit=3, auto_filters=False)
        assert res.hits[0].ticker == "ACME" and res.hits[0].fiscal_year == 2025, mode


def test_hybrid_hit_reports_both_ranks(retriever):
    res = retriever.search("FDA approval delay for clinical trials", mode="hybrid", limit=3, auto_filters=False)
    top = res.hits[0]
    assert top.ticker == "FBKM" and top.keyword_rank == 1 and top.vector_rank == 1


def test_company_and_year_are_detected_and_applied(retriever):
    res = retriever.search("What did Acme Robotics say about shortages in 2024?", limit=5)
    assert res.filters.tickers == ("ACME",) and res.filters.fiscal_years == (2024,)
    assert res.hits and all(h.ticker == "ACME" and h.fiscal_year == 2024 for h in res.hits)


def test_year_without_a_filing_falls_back_with_a_note(retriever):
    res = retriever.search("What did Acme Robotics say about shortages in 2020?", limit=5)
    assert res.notes and "2020" in res.notes[0]
    assert res.hits and {h.fiscal_year for h in res.hits} <= {2024, 2025}


def test_unknown_company_returns_no_matching_filings(retriever):
    res = retriever.search("risk factors", filters=SearchFilters(("ZZZZ",), (), ()), auto_filters=False)
    assert res.no_matching_filings and res.hits == []


def test_section_filter_and_superseded_exclusion(retriever, session):
    res = retriever.search("revenue growth", limit=5, filters=SearchFilters((), (), ("Item 7. MD&A",)), auto_filters=False)
    assert res.hits and all(h.section == "Item 7. MD&A" for h in res.hits)

    from sqlalchemy import text

    session.execute(text("UPDATE filings SET status = 'superseded' WHERE fiscal_year = 2024"))
    session.commit()
    res = retriever.search("Acme shortages tariffs motors", limit=10)
    assert all(h.fiscal_year != 2024 for h in res.hits)
