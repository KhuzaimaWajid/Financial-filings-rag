"""Ingestion against a real database: re-running must never create duplicates."""

import dataclasses
from datetime import date

from sqlalchemy import text

from app.edgar.fetcher import FilingRef
from app.ingest import service
from app.ingest.chunker import ChunkConfig, build_context, process_filing_html
from tests.helpers import sample_10k_html


def make_ref(accession="0000000001-25-000001", form="10-K", filed=date(2025, 11, 1)):
    return FilingRef(1, accession, form, filed, date(2025, 9, 27), 2025, "a.htm", "http://example.test/a.htm")


def seed(session):
    company_id = service.upsert_company(session, 1, "acme", "Acme Widgets, Inc.")
    filing_id, created = service.upsert_filing(session, company_id, make_ref())
    assert created
    parsed = process_filing_html(sample_10k_html(), ChunkConfig())
    row = service.load_filing(session, filing_id)
    contexts = {
        label: build_context(row.name, row.ticker, row.form_type, row.fiscal_year, label)
        for label in {c.section for c in parsed.chunks}
    }
    return company_id, filing_id, parsed, contexts


def scalar(session, sql, **params):
    return session.execute(text(sql), params).scalar_one()


def test_rediscovering_a_filing_does_not_duplicate_it(session):
    company_id, filing_id, _, _ = seed(session)
    again_company = service.upsert_company(session, 1, "ACME", "Acme Widgets, Inc.")
    again_filing, created = service.upsert_filing(session, company_id, make_ref())
    assert again_company == company_id and again_filing == filing_id and created is False
    assert scalar(session, "SELECT count(*) FROM filings") == 1


def test_rechunking_twice_creates_zero_new_rows(session):
    _, filing_id, parsed, contexts = seed(session)
    service.replace_chunks(session, filing_id, parsed.chunks, contexts)
    first = scalar(session, "SELECT count(*) FROM chunks")
    service.replace_chunks(session, filing_id, parsed.chunks, contexts)
    assert scalar(session, "SELECT count(*) FROM chunks") == first == len(parsed.chunks)
    dup = scalar(
        session,
        "SELECT count(*) FROM (SELECT 1 FROM chunks GROUP BY filing_id, ordinal HAVING count(*) > 1) d",
    )
    assert dup == 0


def test_job_attempts_count_every_run(session):
    _, filing_id, _, _ = seed(session)
    for _ in range(3):
        service.begin_step(session, filing_id, "parse")
    assert scalar(session, "SELECT attempts FROM ingest_jobs WHERE filing_id=:f AND step='parse'", f=filing_id) == 3
    assert scalar(session, "SELECT count(*) FROM ingest_jobs") == 1


def test_unchanged_chunks_keep_embeddings_and_changed_ones_are_cleared(session):
    _, filing_id, parsed, contexts = seed(session)
    service.replace_chunks(session, filing_id, parsed.chunks, contexts)
    pending = service.pending_embeddings(session, filing_id, 1000)
    vec = [0.1] * 384
    service.save_embeddings(session, [p["id"] for p in pending], [vec] * len(pending))
    assert service.count_pending_embeddings(session, filing_id) == 0

    service.replace_chunks(session, filing_id, parsed.chunks, contexts)
    assert service.count_pending_embeddings(session, filing_id) == 0

    edited = list(parsed.chunks)
    edited[1] = dataclasses.replace(edited[1], text=edited[1].text + " One more sentence.")
    service.replace_chunks(session, filing_id, edited, contexts)
    assert service.count_pending_embeddings(session, filing_id) == 1


def test_full_amendment_supersedes_original_but_part_iii_only_does_not(session):
    company_id, filing_id, parsed, contexts = seed(session)
    service.replace_chunks(session, filing_id, parsed.chunks, contexts)
    service.set_status(session, filing_id, "ready")

    amend_id, _ = service.upsert_filing(
        session, company_id, make_ref("0000000001-25-000009", "10-K/A", date(2025, 12, 15))
    )
    cover = dataclasses.replace(parsed.chunks[0], ordinal=0)
    service.replace_chunks(session, amend_id, [cover], {cover.section: "ctx"})
    assert service.finalize_filing(session, service.load_filing(session, amend_id)) == []
    assert scalar(session, "SELECT status FROM filings WHERE id=:i", i=filing_id) == "ready"

    risk = next(c for c in parsed.chunks if c.section == "Item 1A. Risk Factors")
    service.replace_chunks(session, amend_id, [dataclasses.replace(risk, ordinal=0)], {risk.section: "ctx"})
    assert service.finalize_filing(session, service.load_filing(session, amend_id)) == [filing_id]
    assert scalar(session, "SELECT status FROM filings WHERE id=:i", i=filing_id) == "superseded"
