import pytest

from app.answer.verifier import (
    canonical_number,
    extract_citations,
    extract_numbers,
    verify_answer,
)

HEADER = "Apple Inc. (AAPL) | Form 10-K | Fiscal year 2025 | Item 7. MD&A"
P1 = HEADER + "\nTotal net sales were $416.2 billion in 2025, an increase of 6% from $391,035 million in 2024."
P2 = "Acme (ACME) | Form 10-K | Fiscal year 2025 | Item 1A. Risk Factors\nWe have 12,500 employees and operate in 3 countries."


def raws(text):
    return [m.raw for m in extract_numbers(text)]


@pytest.mark.parametrize(
    "raw,expected",
    [("1,234.50", "1234.5"), ("0012", "12"), ("391.0", "391"), ("100", "100"), ("2,025", "2025"), ("0.50", "0.5")],
)
def test_canonical_number(raw, expected):
    assert canonical_number(raw) == expected


def test_extract_citations_orders_and_dedupes():
    assert extract_citations("A [2]. B [1][2] and [3, 1].") == [2, 1, 3]
    assert extract_citations("no citations here") == []
    assert extract_citations("array[i] and [x]") == []


def test_extract_numbers_variants():
    text = "Sales were $1,234.5 million (up 12.5%), vs 2024's 1,100. See Item 1A, the 10-K, Q3 and 2nd place."
    assert raws(text) == ["1,234.5", "12.5", "2024", "1,100", "10"]  # "1A", "Q3", "2nd" are not numbers; "10-K" yields 10
    assert raws("in 2025.") == ["2025"]
    assert raws("[1] cites 5 items") == ["5"]  # citation markers are not numbers


def test_list_markers_are_not_numbers():
    assert raws("1. First point costs 5\n2) Second point\n- third 7") == ["5", "7"]


def test_supported_numbers_with_formatting_differences_pass():
    answer = "Net sales were $416.20 billion [1], up 6% [1]; 2024 sales were $391,035 million [1]."
    v = verify_answer(answer, {1: P1})
    assert v.passed and v.unsupported_numbers == [] and v.citations == [1]


def test_header_supplies_year_and_form_numbers():
    v = verify_answer("In fiscal year 2025 the 10-K reports a rise [1].", {1: P1})
    assert v.passed, v.unsupported_numbers


def test_invented_number_is_flagged():
    v = verify_answer("Net sales were $420 billion [1], up 6% [1].", {1: P1})
    assert not v.passed and v.unsupported_numbers == ["420"]


def test_rounded_or_computed_numbers_are_not_accepted():
    v = verify_answer("Sales grew about $25 billion [1] to roughly $416 billion [1].", {1: P1})
    assert v.unsupported_numbers == ["25", "416"]


def test_number_must_be_in_a_cited_passage_not_just_any_passage():
    answer = "Acme has 12,500 employees [1]."  # the figure exists, but only in passage 2
    assert verify_answer(answer, {1: P1, 2: P2}).unsupported_numbers == ["12,500"]
    assert verify_answer("Acme has 12,500 employees [2].", {1: P1, 2: P2}).passed


def test_numbers_may_come_from_any_of_the_cited_passages():
    v = verify_answer("Sales were $416.2 billion [1] and Acme operates in 3 countries [2].", {1: P1, 2: P2})
    assert v.passed


def test_missing_and_invalid_citations_fail():
    assert not verify_answer("Sales rose, according to the filing.", {1: P1}).passed
    v = verify_answer("Sales were $416.2 billion [4].", {1: P1})
    assert v.invalid_citations == [4] and not v.passed
    # an invalid citation also contributes no source text
    assert v.unsupported_numbers == ["416.2"]


def test_answer_without_numbers_passes_when_cited():
    v = verify_answer("Apple reported higher net sales [1].", {1: P1})
    assert v.passed and v.checked_numbers == 0


def test_to_dict_is_json_ready():
    d = verify_answer("Sales were $9 [1].", {1: P1}).to_dict()
    assert d["passed"] is False and d["unsupported_numbers"] == ["9"] and d["citations"] == [1]


def test_number_parsing_matches_the_shared_frontend_fixture():
    """frontend/src/numberCases.json is also read by the frontend tests, so the UI flags exactly what the server flags.
    If this fails after a deliberate verifier change, regenerate that file and make the TypeScript port match."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "frontend" / "src" / "numberCases.json"
    for case in json.loads(path.read_text()):
        mentions = extract_numbers(case["text"])
        assert [m.raw for m in mentions] == case["numbers"], case["text"]
        assert [m.canonical for m in mentions] == case["canonical"], case["text"]
        assert extract_citations(case["text"]) == case["citations"], case["text"]
