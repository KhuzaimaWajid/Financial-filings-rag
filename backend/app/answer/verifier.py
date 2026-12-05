"""Check an LLM answer against the passages it cites.

Two checks, both purely mechanical:
  * citations: the answer must cite at least one passage, and every [n] must exist;
  * numbers:   every number in the answer must literally appear (ignoring commas and
               trailing zeros) in one of the cited passages or its header.

The number check is deliberately strict. "$391.0 billion" passes if the passage says
"$391 billion", but a rounded, converted or computed figure does not: the model is told to
copy numbers, so a number that is not in the source is either an invention or an
unverifiable calculation, and either way the reader should be warned.
Limitation: numbers are checked against the union of the cited passages, not sentence by
sentence, so a real number attached to the wrong citation is not caught.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import List, Mapping, Set

CITATION_RE = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")
_NUMBER_RE = re.compile(r"(?<![\w.,])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\w)")
_LIST_MARKER_RE = re.compile(r"(?m)^\s*(?:\d{1,2}[.)]|[-*•])\s+")


@dataclass(frozen=True)
class NumberMention:
    raw: str
    canonical: str
    start: int
    end: int


@dataclass
class Verification:
    citations: List[int] = field(default_factory=list)
    invalid_citations: List[int] = field(default_factory=list)
    unsupported_numbers: List[str] = field(default_factory=list)
    checked_numbers: int = 0

    @property
    def has_citations(self) -> bool:
        return bool(self.citations)

    @property
    def passed(self) -> bool:
        return self.has_citations and not self.invalid_citations and not self.unsupported_numbers

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "citations": self.citations,
            "invalid_citations": self.invalid_citations,
            "has_citations": self.has_citations,
            "unsupported_numbers": self.unsupported_numbers,
            "checked_numbers": self.checked_numbers,
        }


def canonical_number(raw: str) -> str:
    """"1,234.50" -> "1234.5"; "0012" -> "12"; equal values give equal strings."""
    try:
        value = Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return raw
    return format(value.normalize(), "f")


def extract_citations(text: str) -> List[int]:
    """Citation numbers in order of first appearance: "[2][1, 3][2]" -> [2, 1, 3]."""
    seen: List[int] = []
    for m in CITATION_RE.finditer(text):
        for part in m.group(1).split(","):
            n = int(part)
            if n not in seen:
                seen.append(n)
    return seen


def _without_markup(text: str) -> str:
    text = CITATION_RE.sub(" ", text)
    return _LIST_MARKER_RE.sub("", text)


def extract_numbers(text: str) -> List[NumberMention]:
    clean = _without_markup(text)
    return [
        NumberMention(m.group(0), canonical_number(m.group(0)), m.start(), m.end())
        for m in _NUMBER_RE.finditer(clean)
    ]


def number_set(text: str) -> Set[str]:
    return {m.canonical for m in extract_numbers(text)}


def verify_answer(answer: str, passages: Mapping[int, str]) -> Verification:
    """`passages` maps citation number -> the text the model saw (header + body)."""
    cited = extract_citations(answer)
    valid = [n for n in cited if n in passages]
    result = Verification(
        citations=cited,
        invalid_citations=[n for n in cited if n not in passages],
    )
    allowed: Set[str] = set()
    for n in valid:
        allowed |= number_set(passages[n])

    mentions = extract_numbers(answer)
    result.checked_numbers = len(mentions)
    unsupported: List[str] = []
    for mention in mentions:
        if mention.canonical not in allowed and mention.raw not in unsupported:
            unsupported.append(mention.raw)
    result.unsupported_numbers = unsupported
    return result
