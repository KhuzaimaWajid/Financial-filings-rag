"""Load a folder of local 10-K files (eval/fixtures) through the real parse and embed steps.

This is the same code path as a downloaded filing: only the "fetch" step is replaced by a file
copy. It is how CI builds the corpus for the eval regression gate without touching EDGAR, and
how a developer gets a searchable database in a minute without a SEC User-Agent or a worker.
Running it twice is a no-op.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import Settings
from app.db import session_scope
from app.edgar.fetcher import FilingRef
from app.ingest import pipeline, service, storage
from app.search.embedder import Embedder

REQUIRED_KEYS = ("ticker", "cik", "name", "fiscal_year", "period_end", "filing_date", "accession_no", "file", "form_type")


class SeedError(Exception):
    pass


def load_manifest(fixtures_dir: Path) -> List[Dict[str, Any]]:
    path = fixtures_dir / "manifest.json"
    if not path.is_file():
        raise SeedError(f"{path} not found; run: python eval/fixtures/build_fixtures.py")
    entries: List[Dict[str, Any]] = json.loads(path.read_text())["filings"]
    for entry in entries:
        missing = [k for k in REQUIRED_KEYS if k not in entry]
        if missing:
            raise SeedError(f"manifest entry {entry.get('file', '?')} lacks {missing}")
    return entries


def seed_fixtures(fixtures_dir: Path, settings: Settings, embedder: Optional[Embedder] = None) -> List[str]:
    """Returns one human-readable line per filing."""
    lines: List[str] = []
    for entry in load_manifest(fixtures_dir):
        source = fixtures_dir / "filings" / entry["file"]
        if not source.is_file():
            raise SeedError(f"{source} listed in the manifest but missing")
        ref = FilingRef(
            cik=int(entry["cik"]),
            accession_no=entry["accession_no"],
            form_type=entry["form_type"],
            filing_date=date.fromisoformat(entry["filing_date"]),
            period_end=date.fromisoformat(entry["period_end"]),
            fiscal_year=int(entry["fiscal_year"]),
            primary_document=entry["file"],
            url=f"fixture://{entry['file']}",
        )
        with session_scope() as s:
            company_id = service.upsert_company(s, ref.cik, entry["ticker"], entry["name"])
            filing_id, _ = service.upsert_filing(s, company_id, ref)
            row = service.load_filing(s, filing_id)
        assert row is not None

        if row.status in {"pending", "failed"} or not storage.exists_nonempty(row.raw_path):
            path = storage.raw_path_for(settings.raw_filings_dir, ref.cik, ref.accession_no, ".htm")
            storage.write_atomic(path, source.read_bytes())
            with session_scope() as s:
                service.set_raw_downloaded(s, filing_id, path)
        parsed = pipeline.run_parse(filing_id, settings)
        embedded = pipeline.run_embed(filing_id, settings, embedder)
        lines.append(f"{entry['ticker']} FY{entry['fiscal_year']}: parse={parsed}; embed={embedded}")
    return lines
