"""Section-aware chunking that keeps tables whole.

Text: sentences are packed greedily into chunks of at most `max_tokens`, with
paragraph breaks preserved and a small sentence-level overlap between chunks.
Tables: one chunk per table (title + rows). A table is only ever split when it
exceeds `table_max_tokens`, always between rows, and every part repeats the title
and the first rows (the header) so the numbers keep their meaning.

Chunks never cross section boundaries and the overlap never crosses a table.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, List, Sequence

from app.ingest.parser import Block, approx_tokens, parse_html
from app.ingest.sections import Section, split_sections


@dataclass(frozen=True)
class ChunkConfig:
    max_tokens: int = 220
    overlap_tokens: int = 40
    table_max_tokens: int = 1500
    table_header_rows: int = 2


@dataclass(frozen=True)
class ChunkData:
    ordinal: int
    section: str
    kind: str  # "text" | "table"
    text: str
    token_count: int


@dataclass(frozen=True)
class ParsedFiling:
    chunks: List[ChunkData]
    sections: List[str]
    n_blocks: int
    n_tables: int


# -- sentence splitting ----------------------------------------------------

_ABBREVIATIONS = {
    "u.s", "u.k", "inc", "corp", "co", "ltd", "no", "nos", "mr", "mrs", "ms", "dr", "vs", "etc",
    "e.g", "i.e", "approx", "st", "jr", "sr", "fig", "est", "dept", "l.p", "n.a", "a.m", "p.m",
    "sec", "cal", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
}
_BOUNDARY = re.compile(r"([.!?][\"')\]”’]*)\s+(?=[\"'(\[“‘]*[A-Z0-9])")
_CLOSERS = "\"')]”’"


def split_sentences(text: str) -> List[str]:
    parts: List[str] = []
    start = 0
    for m in _BOUNDARY.finditer(text):
        end = m.end(1)
        candidate = text[start:end]
        tail = candidate.rstrip(_CLOSERS)
        if tail.endswith("."):
            words = tail[:-1].split()
            last = words[-1].lower() if words else ""
            if last in _ABBREVIATIONS or (len(last) == 1 and last.isalpha()):
                continue  # "U.S. Government", "J. Smith": not a sentence end
        parts.append(candidate.strip())
        start = m.end()
    tail_text = text[start:].strip()
    if tail_text:
        parts.append(tail_text)
    return [p for p in parts if p]


def _split_long(sentence: str, max_tokens: int) -> List[str]:
    """A sentence longer than a chunk: cut it on word boundaries."""
    pieces: List[str] = []
    current: List[str] = []
    used = 0
    for word in sentence.split():
        t = max(1, approx_tokens(word))
        if current and used + t > max_tokens:
            pieces.append(" ".join(current))
            current, used = [], 0
        current.append(word)
        used += t
    if current:
        pieces.append(" ".join(current))
    return pieces


# -- text packing ----------------------------------------------------------


@dataclass(frozen=True)
class _Unit:
    text: str
    tokens: int
    para_start: bool


def _units(paragraph: str, max_tokens: int) -> List[_Unit]:
    units: List[_Unit] = []
    for i, sentence in enumerate(split_sentences(paragraph)):
        tokens = approx_tokens(sentence)
        if tokens <= max_tokens:
            units.append(_Unit(sentence, tokens, i == 0))
        else:
            for j, piece in enumerate(_split_long(sentence, max_tokens)):
                units.append(_Unit(piece, approx_tokens(piece), i == 0 and j == 0))
    return units


def _render(units: Sequence[_Unit]) -> str:
    out: List[str] = []
    for i, u in enumerate(units):
        if i == 0:
            out.append(u.text)
        else:
            out.append(("\n\n" if u.para_start else " ") + u.text)
    return "".join(out)


def _overlap_tail(units: Sequence[_Unit], budget: int) -> List[_Unit]:
    tail: List[_Unit] = []
    used = 0
    for u in reversed(units):
        if used + u.tokens > budget:
            break
        tail.append(u)
        used += u.tokens
    tail.reverse()
    return tail


def _pack(units: Sequence[_Unit], cfg: ChunkConfig) -> List[str]:
    chunks: List[str] = []
    current: List[_Unit] = []
    used = 0
    fresh = 0  # units in `current` that are not overlap carried from the previous chunk
    for u in units:
        if current and used + u.tokens > cfg.max_tokens:
            if fresh:
                chunks.append(_render(current))
            current = _overlap_tail(current, cfg.overlap_tokens) if fresh else []
            used = sum(x.tokens for x in current)
            fresh = 0
            if used + u.tokens > cfg.max_tokens:
                current, used = [], 0
        current.append(u)
        used += u.tokens
        fresh += 1
    if fresh:
        chunks.append(_render(current))
    return chunks


# -- tables ----------------------------------------------------------------


def table_chunks(block: Block, cfg: ChunkConfig) -> List[str]:
    title = f"Table: {block.caption}" if block.caption else "Table"
    rows = [" | ".join(r) for r in block.rows]
    whole = title + "\n" + "\n".join(rows)
    if approx_tokens(whole) <= cfg.table_max_tokens or len(rows) < 3:
        return [whole]

    n_head = min(cfg.table_header_rows, len(rows) - 1)
    header_rows, body = rows[:n_head], rows[n_head:]
    parts: List[str] = []
    batch: List[str] = []

    def emit() -> None:
        label = title if not parts else f"{title} (continued)"
        parts.append(label + "\n" + "\n".join(header_rows + batch))

    base = approx_tokens(title) + sum(approx_tokens(r) for r in header_rows)
    used = base
    for row in body:
        t = approx_tokens(row)
        if batch and used + t > cfg.table_max_tokens:
            emit()
            batch, used = [], base
        batch.append(row)
        used += t
    if batch:
        emit()
    return parts


# -- documents -------------------------------------------------------------


def chunk_section(section: Section, cfg: ChunkConfig) -> List[tuple[str, str]]:
    """Return [(kind, text), ...] for one section."""
    out: List[tuple[str, str]] = []
    pending: List[_Unit] = []

    def flush_text() -> None:
        out.extend(("text", t) for t in _pack(pending, cfg))
        pending.clear()

    for block in section.blocks:
        if block.kind == "table":
            flush_text()
            out.extend(("table", t) for t in table_chunks(block, cfg))
        else:
            pending.extend(_units(block.text, cfg.max_tokens))
    flush_text()
    return out


def chunk_sections(sections: Iterable[Section], cfg: ChunkConfig) -> List[ChunkData]:
    chunks: List[ChunkData] = []
    for section in sections:
        for kind, text in chunk_section(section, cfg):
            chunks.append(ChunkData(len(chunks), section.label, kind, text, approx_tokens(text)))
    return chunks


def process_filing_html(data: bytes | str, cfg: ChunkConfig | None = None) -> ParsedFiling:
    """Filing HTML -> chunks. The single entry point used by the ingestion task."""
    cfg = cfg or ChunkConfig()
    blocks = parse_html(data)
    sections = split_sections(blocks)
    chunks = chunk_sections(sections, cfg)
    return ParsedFiling(
        chunks=chunks,
        sections=[s.label for s in sections],
        n_blocks=len(blocks),
        n_tables=sum(1 for b in blocks if b.kind == "table"),
    )


def build_context(company_name: str, ticker: str, form_type: str, fiscal_year: int, section: str) -> str:
    """Header prepended to a chunk for embedding and keyword search.

    Chunk text rarely says which company or year it is about; putting that in the
    indexed text is what lets "AAPL supply chain 2025" match the right filing.
    """
    return f"{company_name} ({ticker}) | Form {form_type} | Fiscal year {fiscal_year} | {section}"
