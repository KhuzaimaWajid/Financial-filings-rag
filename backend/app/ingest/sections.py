"""Split a parsed 10-K into its "Item" sections (Item 1A Risk Factors, Item 7 MD&A, ...).

Table-of-contents entries look exactly like real headings, so for every item that
appears more than once the largest occurrence wins (a TOC entry is a few words;
the real section is pages). Filings with no recognisable items fall back to a
single "Full Document" section so nothing is silently dropped.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from app.ingest.parser import ITEM_RE, Block, approx_tokens

ITEM_LABELS: Dict[str, str] = {
    "1": "Item 1. Business",
    "1A": "Item 1A. Risk Factors",
    "1B": "Item 1B. Unresolved Staff Comments",
    "1C": "Item 1C. Cybersecurity",
    "2": "Item 2. Properties",
    "3": "Item 3. Legal Proceedings",
    "4": "Item 4. Mine Safety Disclosures",
    "5": "Item 5. Market for Registrant's Common Equity",
    "6": "Item 6. Reserved",
    "7": "Item 7. MD&A",
    "7A": "Item 7A. Market Risk Disclosures",
    "8": "Item 8. Financial Statements",
    "9": "Item 9. Changes in and Disagreements with Accountants",
    "9A": "Item 9A. Controls and Procedures",
    "9B": "Item 9B. Other Information",
    "9C": "Item 9C. Foreign Jurisdictions Inspection",
    "10": "Item 10. Directors and Governance",
    "11": "Item 11. Executive Compensation",
    "12": "Item 12. Security Ownership",
    "13": "Item 13. Related Transactions",
    "14": "Item 14. Accountant Fees",
    "15": "Item 15. Exhibits",
    "16": "Item 16. Form 10-K Summary",
}

COVER_LABEL = "Cover Page"
FULL_DOC_LABEL = "Full Document"
SUBSTANTIVE_ITEMS = {"1", "1A", "7", "8"}
_SUBSTANTIVE_LABELS = {ITEM_LABELS[i] for i in SUBSTANTIVE_ITEMS}

# A segment this large is real content even when the same item id appears again.
_KEEP_EXTRA_SEGMENT_TOKENS = 200


@dataclass
class Section:
    label: str
    item_id: Optional[str]
    blocks: List[Block] = field(default_factory=list)

    @property
    def tokens(self) -> int:
        return sum(approx_tokens(b.text) for b in self.blocks)


def heading_item_id(text: str) -> Optional[str]:
    """"Item 1A. Risk Factors" -> "1A"; anything that is not a heading -> None."""
    if len(text) > 220:
        return None
    m = ITEM_RE.match(text)
    if not m:
        return None
    item_id = f"{m.group(1)}{(m.group(2) or '').upper()}"
    if item_id not in ITEM_LABELS:
        return None
    rest = m.group(3).strip()
    if len(rest) > 160:
        return None
    if rest and rest[0].islower():
        return None  # "Item 1A of this report describes..." is a cross-reference
    return item_id


def split_sections(blocks: Iterable[Block]) -> List[Section]:
    segments: List[Section] = [Section(COVER_LABEL, None)]
    for block in blocks:
        item_id = heading_item_id(block.text) if block.kind == "paragraph" else None
        if item_id is not None:
            segments.append(Section(ITEM_LABELS[item_id], item_id))
        else:
            segments[-1].blocks.append(block)

    if len(segments) == 1:  # no item headings at all
        only = segments[0]
        return [Section(FULL_DOC_LABEL, None, only.blocks)] if only.blocks else []

    # Resolve repeated items (table of contents vs the real section).
    largest: Dict[str, Section] = {}
    for seg in segments:
        if seg.item_id is None:
            continue
        best = largest.get(seg.item_id)
        if best is None or seg.tokens > best.tokens:
            largest[seg.item_id] = seg

    kept: List[Section] = []
    for seg in segments:
        if not seg.blocks:
            continue
        if seg.item_id is None:
            kept.append(seg)
        elif seg is largest[seg.item_id] or seg.tokens >= _KEEP_EXTRA_SEGMENT_TOKENS:
            kept.append(seg)
    return kept


def is_substantive(section_labels: Iterable[str]) -> bool:
    """True if a filing contains core content (business, risks, MD&A or financials).

    Used to tell a full 10-K/A restatement (replaces the original) from a
    Part III-only amendment (does not).
    """
    return any(label in _SUBSTANTIVE_LABELS for label in section_labels)
