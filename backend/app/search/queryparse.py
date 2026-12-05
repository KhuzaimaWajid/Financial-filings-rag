"""Understanding the question before searching.

  * which companies does it name?   ("What did Apple say..." -> AAPL; "MSFT cloud" -> MSFT)
  * which fiscal years?             ("in 2025", "FY24")
  * which words should the keyword search look for?

Detected companies and years become SQL filters, so a question about Apple is answered
from Apple's filings rather than from the most similar paragraph in any of 100 companies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class SearchFilters:
    tickers: Tuple[str, ...] = ()
    fiscal_years: Tuple[int, ...] = ()
    sections: Tuple[str, ...] = ()

    def is_empty(self) -> bool:
        return not (self.tickers or self.fiscal_years or self.sections)

    def merged_over(self, base: "SearchFilters") -> "SearchFilters":
        """Explicit filters (self) win over detected ones (base), field by field."""
        return SearchFilters(
            tickers=self.tickers or base.tickers,
            fiscal_years=self.fiscal_years or base.fiscal_years,
            sections=self.sections or base.sections,
        )

    def to_dict(self) -> Dict[str, list]:
        return {
            "tickers": list(self.tickers),
            "fiscal_years": list(self.fiscal_years),
            "sections": list(self.sections),
        }


# -- companies --------------------------------------------------------------

_NAME_NOISE = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc",
    "holdings", "holding", "the", "llc", "lp", "sa", "nv", "ag", "com", "class", "de", "new",
}
_LOWERCASE_JOINERS = {"of", "and", "the", "de"}
# First words of company names that are ordinary English; never used as a one-word alias.
_COMMON_FIRST_WORDS = {
    "bank", "first", "american", "united", "general", "national", "capital", "home", "health",
    "energy", "global", "international", "financial", "systems", "technologies", "technology",
    "group", "services", "southern", "pacific", "western", "eastern", "northern", "american",
    "digital", "applied", "advanced", "target",
}
_WORD_RE = re.compile(r"[A-Za-z0-9]+")


def _alias_words(name: str) -> List[str]:
    words = [w.lower() for w in _WORD_RE.findall(name)]
    return [w for w in words if w not in _NAME_NOISE]


@dataclass
class CompanyRegistry:
    """Maps spellings in a question to tickers."""

    tickers: List[str] = field(default_factory=list)
    aliases: Dict[Tuple[str, ...], str] = field(default_factory=dict)  # ("apple",) -> "AAPL"

    @classmethod
    def from_rows(cls, rows: Iterable[Tuple[str, str]]) -> "CompanyRegistry":
        rows = [(t.upper(), n) for t, n in rows]
        full: Dict[Tuple[str, ...], List[str]] = {}
        first: Dict[Tuple[str, ...], List[str]] = {}
        for ticker, name in rows:
            words = _alias_words(name)
            if not words:
                continue
            full.setdefault(tuple(words), []).append(ticker)
            if len(words) > 1 and len(words[0]) >= 4 and words[0] not in _COMMON_FIRST_WORDS:
                first.setdefault((words[0],), []).append(ticker)
        aliases: Dict[Tuple[str, ...], str] = {}
        for table in (first, full):  # full names override first-word aliases
            for alias, owners in table.items():
                if len(set(owners)) == 1:  # ambiguous aliases are not guessed
                    aliases[alias] = owners[0]
        return cls([t for t, _ in rows], aliases)

    def detect(self, question: str) -> List[str]:
        found: List[str] = []

        def add(ticker: str) -> None:
            if ticker not in found:
                found.append(ticker)

        known = set(self.tickers)
        for m in re.finditer(r"\$([A-Za-z]{1,5}(?:-[A-Za-z])?)\b", question):  # cashtag: $T, $BRK-B
            if m.group(1).upper() in known:
                add(m.group(1).upper())
        for ticker in self.tickers:
            if "-" in ticker and re.search(rf"(?<![A-Za-z0-9]){re.escape(ticker)}(?![A-Za-z0-9])", question):
                add(ticker)
        tokens = _WORD_RE.findall(question)
        for tok in tokens:
            if len(tok) >= 2 and tok.isupper() and tok in known:
                add(tok)
        lowered = [t.lower() for t in tokens]
        for alias, ticker in self.aliases.items():
            n = len(alias)
            for i in range(len(tokens) - n + 1):
                if tuple(lowered[i : i + n]) != alias:
                    continue
                window = tokens[i : i + n]
                if all(w[0].isupper() or w[0].isdigit() or w.lower() in _LOWERCASE_JOINERS for w in window):
                    add(ticker)
        return found


# -- years -------------------------------------------------------------------

_YEAR_RE = re.compile(r"(?<![\d$,.])(20\d{2})(?![\d,]|\.\d)")
_FY_RE = re.compile(r"\bFY\s?'?(\d{2})\b", re.IGNORECASE)


def detect_years(question: str, today: Optional[date] = None) -> List[int]:
    this_year = (today or date.today()).year
    years: List[int] = []
    for m in _YEAR_RE.finditer(question):
        years.append(int(m.group(1)))
    for m in _FY_RE.finditer(question):
        years.append(2000 + int(m.group(1)))
    return sorted({y for y in years if 2000 <= y <= this_year + 1})


def detect_filters(question: str, registry: CompanyRegistry, today: Optional[date] = None) -> SearchFilters:
    return SearchFilters(
        tickers=tuple(registry.detect(question)),
        fiscal_years=tuple(detect_years(question, today)),
    )


# -- keyword query -----------------------------------------------------------

STOPWORDS = frozenset(
    """a about above after again all also am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has have
    having he her here hers him his how i if in into is it its itself just me more most my no nor not
    of off on once only or other our out over own same she should so some such than that the their
    them then there these they this those through to too under until up very was we were what when
    where which while who whom why will with would you your
    say says said mention mentions mentioned discuss discussed describe described according tell
    company companies filing filings report reports annual fiscal""".split()
)
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def keyword_terms(question: str, limit: int = 24) -> List[str]:
    terms: List[str] = []
    for tok in _TOKEN_RE.findall(question.lower()):
        if len(tok) < 2 or tok in STOPWORDS or tok in terms:
            continue
        terms.append(tok)
        if len(terms) >= limit:
            break
    return terms


def keyword_tsquery(question: str) -> Optional[str]:
    """OR-query for Postgres to_tsquery: 'supply | chain | risk'.

    websearch_to_tsquery/plainto_tsquery AND every word together, so one word the passage
    does not use ("say", "mention") would return nothing. OR + ts_rank_cd keeps recall and
    lets ranking prefer passages that match more of the terms, closer together.
    Terms are plain alphanumerics, so the string is safe to pass to to_tsquery.
    """
    terms = keyword_terms(question)
    return " | ".join(terms) if terms else None
