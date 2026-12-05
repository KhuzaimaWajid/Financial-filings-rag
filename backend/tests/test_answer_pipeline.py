"""End-to-end behaviour of AnswerPipeline with a scripted retriever and a scripted LLM."""

import asyncio
from typing import List, Optional

import pytest

from app.answer.budget import BudgetExceeded, RateLimited, TokenBudget, UserRateLimiter
from app.answer.cache import AnswerCache
from app.answer.kv import InMemoryKV
from app.answer.llm import TextDelta, Usage
from app.answer.pipeline import AnswerPipeline
from app.answer.prompt import NOT_FOUND_MESSAGE, REJECTED_MESSAGE
from app.ratelimit import InMemoryTokenBucket
from app.search.queryparse import SearchFilters
from app.search.results import SearchHit, SearchResult

PASSAGE = "Total net sales were $416.2 billion in 2025, up 6%."
HEADER = "Apple Inc. (AAPL) | Form 10-K | Fiscal year 2025 | Item 7. MD&A"


def make_hit(chunk_id=11, text=PASSAGE):
    return SearchHit(
        chunk_id=chunk_id, filing_id=1, ticker="AAPL", company="Apple Inc.", fiscal_year=2025, form_type="10-K",
        section="Item 7. MD&A", kind="text", text=text, context=HEADER, token_count=12, url="http://sec/x",
        accession_no="0000-1", score=0.5,
    )


class FakeRetriever:
    def __init__(self, hits: List[SearchHit], notes: Optional[List[str]] = None):
        self.hits, self.notes, self.calls = hits, notes or [], 0

    def search(self, query, *, mode="hybrid", limit=5, filters=None, auto_filters=True):
        self.calls += 1
        return SearchResult(query, mode, list(self.hits), filters or SearchFilters(), list(self.notes), not self.hits)


class ScriptedLLM:
    model = "fake-model"

    def __init__(self, pieces, usage=Usage(100, 20), fail=False):
        self.pieces, self.usage, self.fail, self.calls = pieces, usage, fail, 0

    async def stream(self, system, user, max_tokens):
        self.calls += 1
        if self.fail:
            raise RuntimeError("boom")
        for p in self.pieces:
            yield TextDelta(p)
        yield self.usage


class MemoryStore:
    def __init__(self):
        self.rows = []

    def log(self, **kw):
        self.rows.append(kw)
        return len(self.rows)


def collect(pipeline, prepared):
    async def go():
        return [ev async for ev in pipeline.run(prepared)]

    return asyncio.run(go())


def kinds(events):
    return [e["event"] for e in events]


def text_of(events):
    return "".join(e["data"]["text"] for e in events if e["event"] == "token")


def build(hits=None, pieces=("Net sales were $416.2 billion [1].",), **kw):
    retriever = FakeRetriever([make_hit()] if hits is None else hits)
    llm = kw.pop("llm", None) or ScriptedLLM(list(pieces))
    return retriever, llm, AnswerPipeline(retriever, llm, **kw)


def test_good_answer_streams_verifies_and_reports_citations():
    store = MemoryStore()
    retriever, llm, pipe = build(pieces=("Net sales were ", "$416.2 billion ", "[1]."), store=store)
    events = collect(pipe, pipe.prepare(5, "What were Apple's net sales?"))
    assert kinds(events) == ["meta", "token", "token", "token", "verification", "done"]
    assert text_of(events) == "Net sales were $416.2 billion [1]."
    meta, verification, done = events[0]["data"], events[-2]["data"], events[-1]["data"]
    assert meta["passages"][0]["n"] == 1 and meta["passages"][0]["chunk_id"] == 11 and meta["cached"] is False
    assert verification["passed"] is True and verification["citations"] == [1]
    assert done["refused"] is False and done["cited_chunk_ids"] == [11] and done["tokens_used"] == 120
    assert store.rows[0]["verification_passed"] is True and store.rows[0]["user_id"] == 5 and done["query_id"] == 1


def test_model_refusal_is_replaced_by_the_standard_message_and_never_shows_the_token():
    _, _, pipe = build(pieces=("NOT_", "FOUND"))
    events = collect(pipe, pipe.prepare(1, "What is the CEO's favourite colour?"))
    assert kinds(events) == ["meta", "token", "done"]
    assert text_of(events) == NOT_FOUND_MESSAGE and "NOT_FOUND" not in text_of(events)
    assert events[-1]["data"]["refused"] is True and events[-1]["data"]["cited_chunk_ids"] == []


def test_no_retrieved_passages_means_refusal_without_calling_the_model():
    retriever, llm, pipe = build(hits=[])
    events = collect(pipe, pipe.prepare(1, "Anything"))
    assert text_of(events) == NOT_FOUND_MESSAGE and llm.calls == 0
    assert events[-1]["data"]["refused"] is True and events[-1]["data"]["tokens_used"] == 0


def test_invented_number_is_flagged_in_flag_mode_and_the_text_is_kept():
    _, _, pipe = build(pieces=("Net sales were $999 billion [1].",))
    events = collect(pipe, pipe.prepare(1, "q"))
    assert "replace" not in kinds(events)
    ver = next(e["data"] for e in events if e["event"] == "verification")
    assert ver["passed"] is False and ver["unsupported_numbers"] == ["999"] and ver["mode"] == "flag"
    assert "999" in text_of(events)


def test_reject_mode_replaces_an_unverified_answer_and_does_not_cache_it():
    kv = InMemoryKV()
    cache = AnswerCache(kv)
    _, llm, pipe = build(pieces=("Net sales were $999 billion [1].",), cache=cache, number_check_mode="reject")
    events = collect(pipe, pipe.prepare(1, "q"))
    assert kinds(events)[-3:] == ["replace", "verification", "done"]
    assert next(e["data"]["text"] for e in events if e["event"] == "replace") == REJECTED_MESSAGE
    again = collect(pipe, pipe.prepare(1, "q"))
    assert llm.calls == 2 and again[0]["data"]["cached"] is False


def test_answer_without_citations_fails_verification():
    _, _, pipe = build(pieces=("Sales went up.",))
    ver = next(e["data"] for e in collect(pipe, pipe.prepare(1, "q")) if e["event"] == "verification")
    assert ver["passed"] is False and ver["has_citations"] is False


def test_cache_hit_skips_retrieval_and_llm_and_costs_nothing():
    kv = InMemoryKV()
    store = MemoryStore()
    retriever, llm, pipe = build(cache=AnswerCache(kv), budget=TokenBudget(kv, 10_000), store=store)
    first = collect(pipe, pipe.prepare(1, "What were Apple's net sales?"))
    assert llm.calls == 1 and retriever.calls == 1

    second = collect(pipe, pipe.prepare(2, "  what were apple's NET sales ?"))
    assert llm.calls == 1 and retriever.calls == 1
    assert second[0]["data"]["cached"] is True and second[0]["data"]["passages"] == first[0]["data"]["passages"]
    assert text_of(second) == text_of(first)
    assert second[-1]["data"]["tokens_used"] == 0 and second[-1]["data"]["cached"] is True
    assert pipe.budget.used(2) == 0 and pipe.budget.used(1) == 120
    assert [r["cached"] for r in store.rows] == [False, True]


def test_refusals_are_cached_too():
    kv = InMemoryKV()
    retriever, llm, pipe = build(pieces=("NOT_FOUND",), cache=AnswerCache(kv))
    collect(pipe, pipe.prepare(1, "unanswerable"))
    again = collect(pipe, pipe.prepare(1, "unanswerable"))
    assert llm.calls == 1 and again[0]["data"]["cached"] is True and again[-1]["data"]["refused"] is True


def test_new_filings_invalidate_cached_answers():
    from app.config import CORPUS_VERSION_KEY

    kv = InMemoryKV()
    retriever, llm, pipe = build(cache=AnswerCache(kv))
    collect(pipe, pipe.prepare(1, "q"))
    kv.incrby(CORPUS_VERSION_KEY, 1, 10**6)  # what the ingest pipeline does when a filing becomes ready
    collect(pipe, pipe.prepare(1, "q"))
    assert llm.calls == 2


def test_different_filters_do_not_share_cache_entries():
    kv = InMemoryKV()
    retriever, llm, pipe = build(cache=AnswerCache(kv))
    collect(pipe, pipe.prepare(1, "q", SearchFilters(("AAPL",), (), ())))
    collect(pipe, pipe.prepare(1, "q", SearchFilters(("MSFT",), (), ())))
    assert llm.calls == 2


def test_llm_failure_emits_error_and_charges_and_caches_nothing():
    kv = InMemoryKV()
    store = MemoryStore()
    retriever, llm, pipe = build(
        llm=ScriptedLLM([], fail=True), cache=AnswerCache(kv), budget=TokenBudget(kv, 1000), store=store
    )
    events = collect(pipe, pipe.prepare(1, "q"))
    assert kinds(events) == ["meta", "error"] and "RuntimeError" in events[-1]["data"]["message"]
    assert pipe.budget.used(1) == 0 and store.rows == []
    collect(pipe, pipe.prepare(1, "q"))
    assert llm.calls == 2


def test_missing_llm_reports_an_error_event():
    retriever = FakeRetriever([make_hit()])
    pipe = AnswerPipeline(retriever, None)
    events = collect(pipe, pipe.prepare(1, "q"))
    assert kinds(events) == ["meta", "error"]


def test_budget_exhaustion_and_rate_limit_stop_the_request_before_retrieval():
    kv = InMemoryKV()
    budget = TokenBudget(kv, 100)
    limiter = UserRateLimiter(InMemoryTokenBucket(), per_minute=60, burst=1)
    retriever, llm, pipe = build(budget=budget, rate_limiter=limiter)

    pipe.prepare(1, "q")  # uses the single burst token
    with pytest.raises(RateLimited):
        pipe.prepare(1, "q")

    budget.charge(2, 500)
    with pytest.raises(BudgetExceeded):
        pipe.prepare(2, "q")
    assert retriever.calls == 1


def test_a_failing_query_log_does_not_break_the_answer():
    class BrokenStore:
        def log(self, **kw):
            raise RuntimeError("db down")

    _, _, pipe = build(store=BrokenStore())
    events = collect(pipe, pipe.prepare(1, "q"))
    assert events[-1]["event"] == "done" and events[-1]["data"]["query_id"] is None


def test_answer_once_returns_an_outcome_without_limits_or_caching():
    kv = InMemoryKV()
    retriever, llm, pipe = build(
        cache=AnswerCache(kv), budget=TokenBudget(kv, 1), rate_limiter=UserRateLimiter(InMemoryTokenBucket(), 1, 1)
    )
    for _ in range(3):  # would trip both limits and hit the cache if they were applied
        out = asyncio.run(pipe.answer_once("What were net sales?"))
    assert llm.calls == 3 and not out.refused and not out.cached
    assert out.answer == "Net sales were $416.2 billion [1]." and out.cited_chunk_ids == [11]
    assert out.verification is not None and out.verification.passed and out.error is None
    assert out.tokens_used == 120 and [h.chunk_id for h in out.hits] == [11]


def test_answer_once_reports_replaced_text_and_errors():
    _, _, pipe = build(pieces=("Sales were $999 [1].",), number_check_mode="reject")
    assert asyncio.run(pipe.answer_once("q")).answer == REJECTED_MESSAGE
    _, _, failing = build(llm=ScriptedLLM([], fail=True))
    assert asyncio.run(failing.answer_once("q")).error is not None
