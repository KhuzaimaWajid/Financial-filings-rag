"""Pure helpers for talking about EDGAR: URLs, discovery of 10-K filings, fiscal years.

Nothing here touches the network or the database, so all of it is unit-tested.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik10}.json"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
ARCHIVE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{accession_nodash}/{document}"

ANNUAL_FORMS = ("10-K", "10-K/A")

_UA_RE = re.compile(r"^(?=.*\s)[^<>@]{2,}\s+[\w.+-]+@[\w-]+(\.[\w-]+)+$")
_PLACEHOLDER_DOMAINS = ("example.com", "example.org", "your-domain.com", "yourdomain.com")


class UserAgentError(ValueError):
    """SEC_USER_AGENT is missing or does not identify a real contact."""


def validate_user_agent(user_agent: str) -> str:
    """SEC blocks clients without an identifying User-Agent ("Name email")."""
    ua = (user_agent or "").strip()
    if not ua:
        raise UserAgentError("SEC_USER_AGENT is empty. Use the form: 'Your Name you@yourdomain.com'.")
    if not _UA_RE.match(ua):
        raise UserAgentError(
            f"SEC_USER_AGENT {ua!r} must look like 'Your Name you@yourdomain.com' (SEC fair-access rule)."
        )
    if ua.lower().endswith(_PLACEHOLDER_DOMAINS):
        raise UserAgentError("SEC_USER_AGENT still uses a placeholder address; put a real contact email.")
    return ua


@dataclass(frozen=True)
class TickerInfo:
    cik: int
    ticker: str
    name: str


@dataclass(frozen=True)
class FilingRef:
    cik: int
    accession_no: str
    form_type: str
    filing_date: date
    period_end: Optional[date]
    fiscal_year: int
    primary_document: str
    url: str


def pad_cik(cik: int) -> str:
    return f"{int(cik):010d}"


def accession_nodash(accession_no: str) -> str:
    return accession_no.replace("-", "")


def build_document_url(cik: int, accession_no: str, primary_document: str) -> str:
    return ARCHIVE_URL.format(
        cik=int(cik), accession_nodash=accession_nodash(accession_no), document=primary_document
    )


def fiscal_year_from_period(period_end: date) -> int:
    """Fiscal year label from the period-end date.

    Rule: the calendar year the period ends in, except 52/53-week retailers whose
    year ends in the last days of January / first week of February: those belong
    to the year that just finished (Feb 1 2025 -> fiscal 2024). Companies label
    these years inconsistently, so this is a documented heuristic, not truth.
    """
    if period_end.month == 1 or (period_end.month == 2 and period_end.day <= 7):
        return period_end.year - 1
    return period_end.year


def _fiscal_year_from_filing_date(filing_date: date) -> int:
    # Fallback when EDGAR gives no period of report: a filing made in H1 is for
    # the previous calendar year, one made in H2 is for the current one.
    return filing_date.year - 1 if filing_date.month <= 6 else filing_date.year


def _parse_date(value: Any) -> Optional[date]:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def parse_company_tickers(payload: Mapping[str, Any]) -> Dict[str, TickerInfo]:
    """company_tickers.json -> {TICKER: TickerInfo}."""
    out: Dict[str, TickerInfo] = {}
    for entry in payload.values():
        try:
            ticker = str(entry["ticker"]).upper()
            out[ticker] = TickerInfo(cik=int(entry["cik_str"]), ticker=ticker, name=str(entry["title"]))
        except (KeyError, TypeError, ValueError):
            continue
    return out


def parse_submissions(
    payload: Mapping[str, Any], cik: int, forms: Sequence[str] = ANNUAL_FORMS
) -> List[FilingRef]:
    """Extract annual-report filings from a data.sec.gov submissions document."""
    recent = (payload.get("filings") or {}).get("recent") or {}
    accessions = recent.get("accessionNumber") or []
    forms_col = recent.get("form") or []
    filed_col = recent.get("filingDate") or []
    report_col = recent.get("reportDate") or []
    docs_col = recent.get("primaryDocument") or []
    n = min(len(accessions), len(forms_col), len(filed_col), len(docs_col))

    refs: List[FilingRef] = []
    for i in range(n):
        form = forms_col[i]
        if form not in forms:
            continue
        document = docs_col[i]
        filed = _parse_date(filed_col[i])
        if not document or filed is None:
            continue
        period = _parse_date(report_col[i]) if i < len(report_col) else None
        fiscal_year = fiscal_year_from_period(period) if period else _fiscal_year_from_filing_date(filed)
        refs.append(
            FilingRef(
                cik=int(cik),
                accession_no=accessions[i],
                form_type=form,
                filing_date=filed,
                period_end=period,
                fiscal_year=fiscal_year,
                primary_document=document,
                url=build_document_url(cik, accessions[i], document),
            )
        )
    return refs


def select_fiscal_window(refs: Iterable[FilingRef], years: int) -> List[FilingRef]:
    """Keep filings from the latest `years` distinct fiscal years, newest first."""
    refs = list(refs)
    keep = sorted({r.fiscal_year for r in refs}, reverse=True)[: max(1, years)]
    chosen = [r for r in refs if r.fiscal_year in keep]
    return sorted(chosen, key=lambda r: (r.fiscal_year, r.filing_date), reverse=True)
