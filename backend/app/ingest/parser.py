"""Filing HTML -> ordered list of text and table blocks.

EDGAR HTML is messy: text lives in nested <div>/<span>s with no <p>, tables are
used for layout, "$" and ")" sit in their own cells, iXBRL adds hidden headers,
and every page repeats a header/footer. The extractor:

  * drops hidden content, scripts and styles;
  * emits one paragraph per block-level boundary (inline elements are joined the
    way a browser would render them);
  * turns real tables into pipe-separated rows (cells cleaned, "$" and ")" glued
    back to their numbers) and keeps the table title from the line above;
  * treats one-column / one-cell tables as plain text and short "Item 1A."-style
    tables as headings;
  * removes page numbers and running headers/footers.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple, Union

from bs4 import BeautifulSoup, NavigableString, Tag

# -- tokens ----------------------------------------------------------------

_TOKEN_RE = re.compile(r"\w+|[^\w\s]")


def approx_tokens(text: str) -> int:
    """Cheap token estimate: words plus punctuation marks.

    WordPiece splits rare words further, so this slightly *under*-counts. The
    chunk size defaults leave headroom for that.
    """
    return len(_TOKEN_RE.findall(text))


# -- blocks ----------------------------------------------------------------


@dataclass(frozen=True)
class Block:
    kind: str  # "paragraph" | "table"
    text: str
    caption: str = ""
    rows: Tuple[Tuple[str, ...], ...] = ()

    @staticmethod
    def paragraph(text: str) -> "Block":
        return Block("paragraph", text)

    @staticmethod
    def table(rows: Sequence[Sequence[str]], caption: str = "") -> "Block":
        norm = tuple(tuple(r) for r in rows)
        text = "\n".join(" | ".join(r) for r in norm)
        return Block("table", text, caption, norm)


# -- text normalisation ----------------------------------------------------

_QUOTE_MAP = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})
_WS_RE = re.compile(r"\s+")
_ZERO_WIDTH_RE = re.compile("[​‌‍⁠﻿]")


def normalize_text(text: str) -> str:
    text = _ZERO_WIDTH_RE.sub("", text.replace("\xa0", " ").replace(" ", " "))
    return _WS_RE.sub(" ", text.translate(_QUOTE_MAP)).strip()


def _tidy_cell(text: str) -> str:
    text = normalize_text(text)
    text = re.sub(r"\s+([)%])", r"\1", text)  # "1,234 )" -> "1,234)"
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\$\s+(?=[\d(])", "$", text)
    return text


_SUFFIX_CELLS = {")", "%", ")%", "%)"}
_PREFIX_CELLS = {"$", "(", "($", "€", "£"}


def clean_cells(cells: Sequence[str]) -> List[str]:
    """Drop empty cells and glue stray "$" / ")" / "%" cells to their number."""
    out: List[str] = []
    for raw in cells:
        cell = _tidy_cell(raw)
        if not cell:
            continue
        if out and cell in _SUFFIX_CELLS:
            out[-1] += cell
        elif out and out[-1] in _PREFIX_CELLS:
            out[-1] += cell
        else:
            out.append(cell)
    return out


# -- item headings (shared with sections.py) -------------------------------

ITEM_RE = re.compile(
    r"^\s*(?:part\s+[ivx]+\s*[,.\-–—:]?\s*)?item\s*(\d{1,2})\s*([a-c])?\b\s*[.:\-–—)]*\s*(.*)$",
    re.IGNORECASE,
)
_PAGE_NUMBER_RE = re.compile(r"^[\-–—\s]*(?:page\s+)?\d{1,3}(?:\s+of\s+\d{1,3})?[\-–—\s]*$", re.I)
_PART_RE = re.compile(r"^part\s+[ivx]+\.?$", re.I)
_TOC_LABEL_RE = re.compile(r"^(table of contents|index|contents)$", re.I)
_KEEP_REPEATED_RE = re.compile(r"^(none|not applicable|n/a|not required)\.?$", re.I)
_HIDDEN_STYLE_RE = re.compile(r"display\s*:\s*none", re.I)

_BLOCK_TAGS = frozenset(
    {
        "p", "div", "li", "ul", "ol", "dl", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6",
        "section", "article", "header", "footer", "blockquote", "center", "pre", "address", "body",
    }
)
_SKIP_TAGS = frozenset({"script", "style", "head", "title", "noscript", "meta", "link"})


# -- extraction ------------------------------------------------------------


def _remove_hidden(soup: BeautifulSoup) -> None:
    for tag in soup.find_all(["ix:header", "ix:hidden"]):
        tag.decompose()
    for tag in soup.find_all(style=_HIDDEN_STYLE_RE):
        tag.decompose()


def _table_rows(table: Tag) -> List[List[str]]:
    rows: List[List[str]] = []
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue  # row of a nested table; handled with the outer cell text
        cells = [
            cell.get_text(" ")
            for cell in tr.find_all(["td", "th"])
            if cell.find_parent("tr") is tr
        ]
        cleaned = clean_cells(cells)
        if cleaned:
            rows.append(cleaned)
    return rows


def _looks_like_item_heading(text: str) -> bool:
    return len(text) <= 220 and bool(ITEM_RE.match(text))


def _is_toc_table(rows: Sequence[Sequence[str]]) -> bool:
    """A table of contents: most rows start with "Item N." or "Part X"."""
    if len(rows) < 3:
        return False
    hits = sum(1 for r in rows if ITEM_RE.match(" ".join(r[:2])) or _PART_RE.match(r[0]))
    return hits / len(rows) >= 0.6


_SENTENCE_END_RE = re.compile(r"[.!?]\s*$")


def _blocks_from_table(table: Tag, previous: Optional[Block]) -> Tuple[List[Block], bool]:
    """Blocks for one <table>, and whether the `previous` paragraph was used up as its caption.

    A short line without sentence punctuation right before a table ("Net sales by category") is a
    caption: it moves into the table's title and is not also kept as a one-line text chunk. A
    short *sentence* before a table is used as the caption too, but stays in the text as well,
    because it may be real prose.
    """
    rows = _table_rows(table)
    if not rows or _is_toc_table(rows):
        return [], False
    total_cells = sum(len(r) for r in rows)
    joined = " ".join(c for r in rows for c in r)

    if len(rows) <= 2 and _looks_like_item_heading(joined):
        return [Block.paragraph(joined)], False  # "Item 1A." | "Risk Factors" laid out as a table
    if total_cells <= 1 or all(len(r) == 1 for r in rows):
        # layout table: text wrapped in a box, a bullet list, ...
        return [Block.paragraph(r[0]) for r in rows], False

    caption = ""
    consumed = False
    cap_tag = table.find("caption")
    if cap_tag is not None:
        caption = normalize_text(cap_tag.get_text(" "))
    elif previous is not None and previous.kind == "paragraph":
        prev = previous.text
        if 3 <= len(prev) <= 160 and not _looks_like_item_heading(prev):
            caption = prev
            consumed = not _SENTENCE_END_RE.search(prev)
    return [Block.table(rows, caption)], consumed


def _extract_blocks(root: Tag) -> List[Block]:
    blocks: List[Block] = []
    buf: List[str] = []

    def flush() -> None:
        if buf:
            text = normalize_text("".join(buf))
            buf.clear()
            if text:
                blocks.append(Block.paragraph(text))

    stack = [iter(root.children)]
    tags: List[Tag] = [root]
    while stack:
        try:
            node = next(stack[-1])
        except StopIteration:
            stack.pop()
            closed = tags.pop()
            if closed.name in _BLOCK_TAGS:
                flush()
            continue
        if isinstance(node, Tag):
            name = node.name
            if name in _SKIP_TAGS:
                continue
            if name == "table":
                flush()
                previous = blocks[-1] if blocks else None
                made, consumed = _blocks_from_table(node, previous)
                if consumed:
                    blocks.pop()
                blocks.extend(made)
                continue
            if name in ("br", "hr"):
                flush()
                continue
            if name in _BLOCK_TAGS:
                flush()
            stack.append(iter(node.children))
            tags.append(node)
        elif type(node) is NavigableString:  # excludes Comment, Doctype, CData, ...
            buf.append(str(node))
    flush()
    return blocks


def _squash(text: str) -> str:
    return re.sub(r"\d+", "#", text.lower())


def _drop_noise(blocks: List[Block]) -> List[Block]:
    """Remove page numbers, "Table of Contents" links and repeated page headers/footers."""
    counts: Counter[str] = Counter(
        _squash(b.text) for b in blocks if b.kind == "paragraph" and len(b.text) <= 120
    )
    out: List[Block] = []
    for b in blocks:
        if b.kind == "paragraph":
            t = b.text
            if _PAGE_NUMBER_RE.match(t) or _PART_RE.match(t) or _TOC_LABEL_RE.match(t):
                continue
            if (
                len(t) <= 120
                and len(t) >= 12
                and counts[_squash(t)] >= 4
                and not _looks_like_item_heading(t)
                and not _KEEP_REPEATED_RE.match(t)
            ):
                continue
            if not re.search(r"[A-Za-z0-9]", t):
                continue
        out.append(b)
    return out


def parse_html(data: Union[bytes, str]) -> List[Block]:
    """Parse a 10-K primary document into ordered blocks."""
    soup = BeautifulSoup(data, "lxml")
    _remove_hidden(soup)
    root = soup.body if soup.body is not None else soup
    return _drop_noise(_extract_blocks(root))
