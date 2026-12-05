import re

from app.ingest.chunker import (
    ChunkConfig,
    build_context,
    chunk_section,
    process_filing_html,
    split_sentences,
    table_chunks,
)
from app.ingest.parser import Block, approx_tokens
from app.ingest.sections import Section
from tests.helpers import sample_10k_html


def sentence(i: int) -> str:
    return f"Sentence number {i} describes one risk factor in some detail."


def para(n: int, start: int = 0) -> str:
    return " ".join(sentence(start + i) for i in range(n))


CFG = ChunkConfig(max_tokens=60, overlap_tokens=20, table_max_tokens=80)


def test_split_sentences_respects_abbreviations_and_initials():
    text = "The U.S. Government bought Acme Corp. for $1.5 billion. J. Smith resigned. Sales rose 5%."
    assert split_sentences(text) == [
        "The U.S. Government bought Acme Corp. for $1.5 billion.",
        "J. Smith resigned.",
        "Sales rose 5%.",
    ]


def test_split_sentences_keeps_closing_quotes():
    assert split_sentences('He said "we grew." Next year we expect more.') == [
        'He said "we grew."',
        "Next year we expect more.",
    ]


def test_text_chunks_respect_max_tokens_and_cover_all_sentences():
    section = Section("Item 1A. Risk Factors", "1A", [Block.paragraph(para(30))])
    chunks = chunk_section(section, CFG)
    assert len(chunks) > 1
    assert all(kind == "text" for kind, _ in chunks)
    assert all(approx_tokens(t) <= CFG.max_tokens for _, t in chunks)
    seen = set()
    for _, t in chunks:
        seen.update(int(n) for n in re.findall(r"Sentence number (\d+)", t))
    assert seen == set(range(30))


def test_consecutive_chunks_overlap_by_whole_sentences():
    section = Section("s", "1A", [Block.paragraph(para(30))])
    chunks = [t for _, t in chunk_section(section, CFG)]
    for prev, nxt in zip(chunks, chunks[1:]):
        last_in_prev = re.findall(r"Sentence number (\d+)", prev)[-1]
        first_in_next = re.findall(r"Sentence number (\d+)", nxt)[0]
        assert int(first_in_next) <= int(last_in_prev)  # shares at least the tail sentence
        assert int(first_in_next) > int(re.findall(r"Sentence number (\d+)", prev)[0])  # but always advances


def test_no_chunk_made_only_of_overlap():
    section = Section("s", "1A", [Block.paragraph(para(6))])
    chunks = [t for _, t in chunk_section(section, ChunkConfig(max_tokens=60, overlap_tokens=30))]
    last_ids = [re.findall(r"Sentence number (\d+)", t) for t in chunks]
    assert len({tuple(ids) for ids in last_ids}) == len(chunks)  # no duplicate trailing chunk
    assert last_ids[-1][-1] == "5"


def test_paragraph_breaks_are_preserved_inside_a_chunk():
    section = Section("s", None, [Block.paragraph("First paragraph here."), Block.paragraph("Second paragraph here.")])
    [(kind, text)] = chunk_section(section, ChunkConfig())
    assert text == "First paragraph here.\n\nSecond paragraph here."


def test_oversized_sentence_is_split_on_words():
    huge = " ".join(f"word{i}" for i in range(400)) + "."
    chunks = chunk_section(Section("s", None, [Block.paragraph(huge)]), CFG)
    assert len(chunks) >= 7
    assert all(approx_tokens(t) <= CFG.max_tokens for _, t in chunks)
    joined = " ".join(t for _, t in chunks)
    assert all(f"word{i}" in joined for i in range(400))


def small_table() -> Block:
    return Block.table([("", "2025", "2024"), ("Widgets", "$391,035", "$383,285"), ("Gadgets", "(1,200)", "12.5%")], "Net sales by category")


def test_table_is_one_chunk_with_title_and_all_rows():
    section = Section("Item 7. MD&A", "7", [Block.paragraph("Intro text."), small_table(), Block.paragraph("Outro text.")])
    chunks = chunk_section(section, ChunkConfig())
    kinds = [k for k, _ in chunks]
    assert kinds == ["text", "table", "text"]
    table_text = chunks[1][1]
    assert table_text.startswith("Table: Net sales by category\n")
    assert "Widgets | $391,035 | $383,285" in table_text and "Gadgets | (1,200) | 12.5%" in table_text


def test_text_overlap_never_crosses_a_table():
    section = Section("s", None, [Block.paragraph(para(8)), small_table(), Block.paragraph(para(8, 100))])
    chunks = chunk_section(section, ChunkConfig(max_tokens=60, overlap_tokens=40))
    after = [t for k, t in chunks[chunks.index(next(c for c in chunks if c[0] == "table")) + 1 :]]
    assert "Sentence number 7 " not in after[0] and "Sentence number 100 " in after[0]


def test_giant_table_splits_only_between_rows_and_repeats_header():
    rows = [("Item", "2025", "2024")] + [(f"Line {i}", f"{i * 10:,}", f"{i * 9:,}") for i in range(1, 60)]
    block = Block.table(rows, "Big schedule")
    parts = table_chunks(block, CFG)
    assert len(parts) > 1
    assert parts[0].startswith("Table: Big schedule\n")
    assert parts[1].startswith("Table: Big schedule (continued)\n")
    # header rows repeated on every part
    assert all("Item | 2025 | 2024" in p and "Line 1 | 10 | 9" in p for p in parts)
    # every body row appears exactly once and intact
    body = "\n".join(parts)
    for i in range(2, 60):
        assert body.count(f"Line {i} | {i * 10:,} | {i * 9:,}\n") + body.count(f"Line {i} | {i * 10:,} | {i * 9:,}") >= 1
    all_rows = [line for p in parts for line in p.splitlines()[1:]]
    for i in range(3, 60):
        assert all_rows.count(f"Line {i} | {i * 10:,} | {i * 9:,}") == 1


def test_table_without_caption_gets_plain_title():
    chunks = table_chunks(Block.table([("a", "1"), ("b", "2")]), ChunkConfig())
    assert chunks == ["Table\na | 1\nb | 2"]


def test_end_to_end_sample_filing():
    parsed = process_filing_html(sample_10k_html(), ChunkConfig())
    assert parsed.sections == ["Cover Page", "Item 1. Business", "Item 1A. Risk Factors", "Item 7. MD&A", "Item 8. Financial Statements"]
    assert parsed.n_tables == 1
    assert [c.ordinal for c in parsed.chunks] == list(range(len(parsed.chunks)))
    table_chunks_ = [c for c in parsed.chunks if c.kind == "table"]
    assert len(table_chunks_) == 1 and table_chunks_[0].section == "Item 7. MD&A"
    risk = " ".join(c.text for c in parsed.chunks if c.section == "Item 1A. Risk Factors")
    assert "limited number of suppliers" in risk and "Taiwan and Vietnam" in risk
    assert all(c.token_count == approx_tokens(c.text) for c in parsed.chunks)
    assert "HIDDEN-SECRET" not in " ".join(c.text for c in parsed.chunks)


def test_chunking_is_deterministic():
    a = process_filing_html(sample_10k_html(), ChunkConfig(max_tokens=40, overlap_tokens=10))
    b = process_filing_html(sample_10k_html(), ChunkConfig(max_tokens=40, overlap_tokens=10))
    assert a.chunks == b.chunks


def test_build_context():
    assert build_context("Apple Inc.", "AAPL", "10-K", 2025, "Item 1A. Risk Factors") == (
        "Apple Inc. (AAPL) | Form 10-K | Fiscal year 2025 | Item 1A. Risk Factors"
    )
