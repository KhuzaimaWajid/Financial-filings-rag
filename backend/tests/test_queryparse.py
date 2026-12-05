from datetime import date

import pytest

from app.search.queryparse import (
    CompanyRegistry,
    SearchFilters,
    detect_filters,
    detect_years,
    keyword_terms,
    keyword_tsquery,
)

ROWS = [
    ("AAPL", "Apple Inc."),
    ("MSFT", "MICROSOFT CORP"),
    ("AMZN", "AMAZON COM INC"),
    ("BRK-B", "BERKSHIRE HATHAWAY INC"),
    ("JNJ", "JOHNSON & JOHNSON"),
    ("JCI", "Johnson Controls International plc"),
    ("TGT", "TARGET CORP"),
    ("BAC", "BANK OF AMERICA CORP /DE/"),
    ("T", "AT&T INC."),
    ("META", "Meta Platforms, Inc."),
]
REG = CompanyRegistry.from_rows(ROWS)


@pytest.mark.parametrize(
    "question,expected",
    [
        ("What did Apple say about supply chain risk in 2025?", ["AAPL"]),
        ("What did AAPL say about tariffs?", ["AAPL"]),
        ("Compare Microsoft and Amazon cloud revenue", ["MSFT", "AMZN"]),
        ("What does Berkshire say about insurance float?", ["BRK-B"]),
        ("BRK-B risk factors", ["BRK-B"]),
        ("Tell me about Meta Platforms and Meta's reality labs", ["META"]),
        ("Johnson & Johnson talc litigation", ["JNJ"]),
        ("Bank of America credit losses", ["BAC"]),
        ("What does $T say about spectrum?", ["T"]),
    ],
)
def test_company_detection(question, expected):
    assert REG.detect(question) == expected


@pytest.mark.parametrize(
    "question",
    [
        "What is the target market for new products?",   # lowercase 'target' is a common word
        "Which bank regulations affect lenders?",
        "How did apple harvests change?",                  # lowercase 'apple'
        "Johnson reported strong sales",                   # ambiguous alias (JNJ vs JCI)
        "What does IT spending look like?",                # 'IT' is not a ticker here
        "What is the weather today",
    ],
)
def test_no_false_positive_companies(question):
    assert REG.detect(question) == []


def test_capitalised_target_is_detected_as_the_company():
    assert REG.detect("What did Target say about shrink?") == ["TGT"]


def test_detect_years():
    today = date(2026, 12, 4)
    assert detect_years("revenue in 2025 vs 2024", today) == [2024, 2025]
    assert detect_years("FY25 outlook and fiscal 2023", today) == [2023, 2025]
    assert detect_years("paid $2,025 million", today) == []
    assert detect_years("since 1999 and in 2099", today) == []
    assert detect_years("the 2025.", today) == [2025]


def test_detect_filters_combines_both():
    f = detect_filters("What did Apple say about supply chain risk in 2025?", REG, date(2026, 1, 1))
    assert f == SearchFilters(("AAPL",), (2025,), ())


def test_explicit_filters_override_detected_ones_per_field():
    detected = SearchFilters(("AAPL",), (2025,), ())
    explicit = SearchFilters((), (2024,), ("Item 1A. Risk Factors",))
    merged = explicit.merged_over(detected)
    assert merged == SearchFilters(("AAPL",), (2024,), ("Item 1A. Risk Factors",))
    assert SearchFilters().is_empty() and not merged.is_empty()


def test_keyword_terms_drop_question_words_and_keep_content():
    q = "What did Apple say about supply chain risk in 2025?"
    assert keyword_terms(q) == ["apple", "supply", "chain", "risk", "2025"]


def test_keyword_tsquery_is_an_or_query_of_safe_tokens():
    q = keyword_tsquery("Does Tesla's 10-K mention 'lithium' & cobalt; DROP TABLE x --?")
    assert q is not None
    assert all(part.strip().isalnum() for part in q.split("|"))
    assert " | " in q and "lithium" in q and "cobalt" in q


def test_keyword_tsquery_empty_for_only_stopwords():
    assert keyword_tsquery("what is the of a") is None
    assert keyword_tsquery("???") is None


def test_keyword_terms_are_unique_and_limited():
    terms = keyword_terms(" ".join(["revenue"] * 5 + [f"word{i}" for i in range(60)]), limit=24)
    assert terms.count("revenue") == 1 and len(terms) == 24
