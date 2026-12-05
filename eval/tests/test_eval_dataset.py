import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.ingest.chunker import ChunkConfig, process_filing_html
from evalkit.dataset import DatasetError, Evidence, Question, load_questions, normalize, parse_question, question_files, split

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = ROOT / "eval" / "questions"
FIXTURES = ROOT / "eval" / "fixtures"


def hit(ticker="NWRB", year=2025, section="Item 1A. Risk Factors", text="We depend on a Single   Supplier, Aurelian Optics."):
    return SimpleNamespace(ticker=ticker, fiscal_year=year, section=section, text=text)


def q(**kw):
    base = dict(id="x", question="Who?", answerable=True,
                evidence=[{"ticker": "nwrb", "fiscal_year": 2025, "section": "Item 1A", "contains": "single supplier, aurelian"}])
    base.update(kw)
    return parse_question(base, "t")


def test_relevance_ignores_case_whitespace_and_checks_ticker_year_section():
    question = q()
    assert question.is_relevant(hit())
    assert not question.is_relevant(hit(ticker="CTSE"))
    assert not question.is_relevant(hit(year=2024))
    assert not question.is_relevant(hit(section="Item 7. MD&A"))
    assert not question.is_relevant(hit(text="no such phrase"))


def test_section_is_optional_and_any_evidence_item_counts():
    question = q(evidence=[
        {"ticker": "NWRB", "fiscal_year": 2025, "contains": "aurelian optics"},
        {"ticker": "CTSE", "fiscal_year": 2025, "contains": "argus 900"},
    ])
    assert question.is_relevant(hit(section="Anything"))
    assert question.is_relevant(hit(ticker="CTSE", text="The Argus 900 system"))


def test_answer_matches_needs_all_strings():
    question = q(answer_contains=["842.6", "Revenue"])
    assert question.answer_matches("Revenue was $842.6 million [1].")
    assert not question.answer_matches("Revenue was large.")
    assert q().answer_matches("anything")  # no expectations


@pytest.mark.parametrize(
    "patch,fragment",
    [
        ({"id": None}, None),
        ({"answerable": "yes"}, "true or false"),
        ({"question": "  "}, "empty question"),
        ({"evidence": []}, "needs at least one evidence"),
        ({"answerable": False}, "must not have evidence"),
        ({"evidence": [{"ticker": "A", "fiscal_year": "abc", "contains": "long enough phrase"}]}, "integer"),
        ({"evidence": [{"ticker": "A", "fiscal_year": 2025, "contains": "ab"}]}, "too short"),
        ({"evidence": [{"fiscal_year": 2025, "contains": "long enough phrase"}]}, "missing 'ticker'"),
        ({"tags": "exact_term"}, "must be lists"),
    ],
)
def test_malformed_questions_are_rejected_with_a_reason(patch, fragment):
    raw = {"id": "x", "question": "Who?", "answerable": True,
           "evidence": [{"ticker": "NWRB", "fiscal_year": 2025, "contains": "long enough phrase"}]}
    raw.update(patch)
    if patch == {"id": None}:
        del raw["id"]
        fragment = "missing 'id'"
    with pytest.raises(DatasetError, match=fragment):
        parse_question(raw, "file.jsonl:3")


def test_loader_reports_line_numbers_duplicates_and_skips_comments(tmp_path):
    good = {"id": "a", "question": "Q?", "answerable": False}
    f = tmp_path / "q.jsonl"
    f.write_text("# comment\n\n" + json.dumps(good) + "\n")
    assert [x.id for x in load_questions([f])] == ["a"]
    f.write_text(json.dumps(good) + "\n{bad json\n")
    with pytest.raises(DatasetError, match=r"q.jsonl:2: invalid JSON"):
        load_questions([f])
    f.write_text(json.dumps(good) + "\n" + json.dumps(good) + "\n")
    with pytest.raises(DatasetError, match="duplicate id 'a'"):
        load_questions([f])
    f.write_text("")
    with pytest.raises(DatasetError, match="no questions"):
        load_questions([f])


def test_split():
    a, u = split([q(), q(id="y", answerable=False, evidence=[])])
    assert [x.id for x in a] == ["x"] and [x.id for x in u] == ["y"]


# ---------------------------------------------------------------- the shipped fixture set

def load_fixture_questions():
    return load_questions(question_files(QUESTIONS))


def test_shipped_questions_have_enough_of_each_kind():
    questions = load_fixture_questions()
    answerable, unanswerable = split(questions)
    assert len(answerable) >= 30 and len(unanswerable) >= 10
    tags = {t for x in questions for t in x.tags}
    assert {"exact_term", "semantic", "table", "year_specific", "unknown_company", "missing_year", "near_miss"} <= tags


def test_fixture_files_are_up_to_date_with_their_generator():
    spec = importlib.util.spec_from_file_location("build_fixtures", FIXTURES / "build_fixtures.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for rel, content in module.build().items():
        assert (FIXTURES / rel).read_text() == content, f"{rel} is stale: run python eval/fixtures/build_fixtures.py"


def test_every_evidence_phrase_exists_in_the_chunked_fixture_filing():
    """Guards the dataset against drift: change the parser, chunker or a fixture and a question
    that can no longer be answered fails here instead of silently lowering recall."""
    manifest = json.loads((FIXTURES / "manifest.json").read_text())["filings"]
    chunks_by_filing = {}
    for entry in manifest:
        parsed = process_filing_html((FIXTURES / "filings" / entry["file"]).read_bytes(), ChunkConfig())
        chunks_by_filing[(entry["ticker"], entry["fiscal_year"])] = parsed.chunks

    problems = []
    for question in split(load_fixture_questions())[0]:
        for e in question.evidence:
            chunks = chunks_by_filing.get((e.ticker, e.fiscal_year), [])
            found = [c for c in chunks if e.matches(SimpleNamespace(ticker=e.ticker, fiscal_year=e.fiscal_year, section=c.section, text=c.text))]
            if not found:
                problems.append(f"{question.id}: {e.contains!r} not in {e.ticker} FY{e.fiscal_year} {e.section}")
    assert not problems, "\n".join(problems)


def test_answer_contains_strings_appear_in_the_evidence_text():
    """If the expected key figure is not in the evidence passage, no honest answer could contain it."""
    manifest = json.loads((FIXTURES / "manifest.json").read_text())["filings"]
    texts = {}
    for entry in manifest:
        parsed = process_filing_html((FIXTURES / "filings" / entry["file"]).read_bytes(), ChunkConfig())
        texts[(entry["ticker"], entry["fiscal_year"])] = [normalize(c.text) for c in parsed.chunks]
    for question in split(load_fixture_questions())[0]:
        e = question.evidence[0]
        blob = " ".join(texts[(e.ticker, e.fiscal_year)])
        for needle in question.answer_contains:
            assert normalize(needle) in blob, f"{question.id}: expected answer text {needle!r} is not in the filing"


def test_unanswerable_questions_are_really_not_answerable_from_the_fixtures():
    """No unanswerable question may be answered by a phrase that is present in the corpus."""
    manifest = json.loads((FIXTURES / "manifest.json").read_text())["filings"]
    blob = " ".join(
        normalize(c.text)
        for entry in manifest
        for c in process_filing_html((FIXTURES / "filings" / entry["file"]).read_bytes(), ChunkConfig()).chunks
    )
    for banned in ("chief executive", "ceo", "texas", "india", "alzheimer", "canadian", "cloud", "fiscal 2019", "fiscal 2021", "fiscal 2022", "stock price"):
        assert banned not in blob, f"fixture text contains {banned!r}, which would make an 'unanswerable' question answerable"
