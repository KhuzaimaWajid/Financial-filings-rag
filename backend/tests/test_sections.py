from app.ingest.parser import Block, parse_html
from app.ingest.sections import (
    COVER_LABEL,
    FULL_DOC_LABEL,
    heading_item_id,
    is_substantive,
    split_sections,
)
from tests.helpers import sample_10k_html


def P(text: str) -> Block:
    return Block.paragraph(text)


def test_heading_detection_variants():
    assert heading_item_id("Item 1A. Risk Factors") == "1A"
    assert heading_item_id("ITEM 7. MANAGEMENT'S DISCUSSION") == "7"
    assert heading_item_id("Item 9A - Controls and Procedures") == "9A"
    assert heading_item_id("PART II, Item 8. Financial Statements") == "8"
    assert heading_item_id("Item 1C.") == "1C"


def test_cross_references_and_non_headings_are_rejected():
    assert heading_item_id("Item 1A of this report describes our risks in detail.") is None
    assert heading_item_id("See Item 1A. Risk Factors for more information.") is None
    assert heading_item_id("Item 99. Not a real item") is None
    assert heading_item_id("Item 1A. " + "x" * 300) is None


def test_sections_are_labelled_and_cover_page_kept():
    sections = split_sections(parse_html(sample_10k_html()))
    labels = [s.label for s in sections]
    assert labels == [COVER_LABEL, "Item 1. Business", "Item 1A. Risk Factors", "Item 7. MD&A", "Item 8. Financial Statements"]
    cover = sections[0]
    assert any("aggregate market value" in b.text for b in cover.blocks)


def test_table_stays_inside_its_section():
    sections = {s.label: s for s in split_sections(parse_html(sample_10k_html()))}
    assert any(b.kind == "table" for b in sections["Item 7. MD&A"].blocks)
    assert not any(b.kind == "table" for b in sections["Item 1A. Risk Factors"].blocks)


def test_toc_entries_lose_to_the_real_section():
    blocks = [
        P("Cover text about the company."),
        P("Item 1. Business"), P("3"),
        P("Item 1A. Risk Factors"), P("5"),
        P("Item 1. Business"),
        P("Real business description. " * 40),
        P("Item 1A. Risk Factors"),
        P("Real risk text. " * 40),
    ]
    sections = split_sections(blocks)
    assert [s.label for s in sections] == ["Cover Page", "Item 1. Business", "Item 1A. Risk Factors"]
    assert "Real business description." in sections[1].blocks[0].text
    assert "Real risk text." in sections[2].blocks[0].text


def test_no_item_headings_falls_back_to_full_document():
    sections = split_sections([P("Just some text."), P("More text.")])
    assert [s.label for s in sections] == [FULL_DOC_LABEL]
    assert len(sections[0].blocks) == 2


def test_empty_input_gives_no_sections():
    assert split_sections([]) == []


def test_substantive_amendment_detection():
    assert is_substantive(["Item 10. Directors and Governance", "Item 1A. Risk Factors"])
    assert not is_substantive(["Cover Page", "Item 10. Directors and Governance", "Item 11. Executive Compensation"])
