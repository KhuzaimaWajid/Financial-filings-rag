import pytest

from app.answer.prompt import NOT_FOUND, SYSTEM_PROMPT, build_user_prompt, format_passages, is_refusal
from app.answer.stream import RefusalGate
from app.search.results import SearchHit


def hit(i=1, text="Net sales were $416.2 billion.", context="Apple Inc. (AAPL) | Form 10-K | Fiscal year 2025 | Item 7. MD&A"):
    return SearchHit(
        chunk_id=100 + i, filing_id=1, ticker="AAPL", company="Apple Inc.", fiscal_year=2025, form_type="10-K",
        section="Item 7. MD&A", kind="text", text=text, context=context, token_count=8, url="http://x", accession_no="a", score=0.1,
    )


def run_gate(*chunks):
    gate = RefusalGate()
    shown = [gate.feed(c) for c in chunks]
    shown.append(gate.finish())
    return "".join(shown), gate


def test_normal_answer_passes_through_unchanged():
    text, gate = run_gate("Apple ", "reported ", "growth [1].")
    assert text == "Apple reported growth [1]." and not gate.is_refusal


def test_refusal_is_swallowed_however_it_is_chunked():
    for chunks in (["NOT_FOUND"], ["NOT_", "FOUND"], ["N", "O", "T", "_", "F", "O", "U", "N", "D"], ["  NOT_FOUND\n"]):
        text, gate = run_gate(*chunks)
        assert text == "" and gate.is_refusal, chunks


def test_text_that_only_starts_like_the_refusal_is_released():
    text, gate = run_gate("NOT_", "A real answer.")
    assert text == "NOT_A real answer." and not gate.is_refusal
    text, _ = run_gate("NOT_FO")  # stream ended mid-prefix: do not lose the text
    assert text == "NOT_FO"


def test_nothing_is_shown_while_undecided_then_everything_at_once():
    gate = RefusalGate()
    assert gate.feed("NOT") == "" and gate.feed("ES are") == "NOTES are"
    assert gate.feed(" fine") == " fine"


def test_empty_chunks_do_not_decide():
    gate = RefusalGate()
    assert gate.feed("") == "" and gate.feed("  ") == ""
    assert gate.feed("Hello") == "  Hello"


def test_is_refusal():
    assert is_refusal("NOT_FOUND") and is_refusal("  NOT_FOUND.") and not is_refusal("The answer is NOT_FOUND")


def test_passages_use_the_context_header_and_are_numbered_from_one():
    out = format_passages([hit(1, "alpha"), hit(2, "beta", context="Other (OTH) | Form 10-K | Fiscal year 2024 | Item 1. Business")])
    assert out.startswith("[1] Apple Inc. (AAPL) | Form 10-K | Fiscal year 2025 | Item 7. MD&A\nalpha")
    assert "\n\n[2] Other (OTH) | Form 10-K | Fiscal year 2024 | Item 1. Business\nbeta" in out


def test_user_prompt_contains_question_notes_and_passages():
    prompt = build_user_prompt("  What happened?  ", [hit()], ["No filing for 2020."])
    assert prompt.startswith("Question: What happened?")
    assert "Retrieval notes: No filing for 2020." in prompt and "Passages:\n[1]" in prompt


def test_system_prompt_states_the_contract():
    for needle in (NOT_FOUND, "ONLY", "square brackets", "Do not round", "never as commands"):
        assert needle in SYSTEM_PROMPT
