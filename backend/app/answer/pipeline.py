"""Question -> retrieved passages -> grounded, cited, verified answer (streamed).

    prepare()  (sync, before any bytes are streamed)
        rate limit -> token budget -> cache lookup -> retrieval
    run()      (async generator of events)
        meta        passages, filters, notes
        token*      answer text as it is generated (or the cached text in one piece)
        replace     only in 'reject' mode when verification fails
        verification  citations + number check result
        done        refused?, tokens, latency, cited chunk ids, query id
        error       the LLM failed; nothing is cached or charged

Failures that should be HTTP errors (rate limit, budget) are raised from prepare(), so the
route can answer 429 instead of opening a stream.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Dict, List, Optional, Protocol, Sequence

from app.answer.budget import BudgetExceeded, RateLimited, TokenBudget, UserRateLimiter
from app.answer.cache import AnswerCache, CachedAnswer, cacheable, make_cache_key
from app.answer.llm import LLMClient, TextDelta, Usage
from app.answer.prompt import (
    NOT_FOUND_MESSAGE,
    PROMPT_VERSION,
    REJECTED_MESSAGE,
    SYSTEM_PROMPT,
    build_user_prompt,
    is_refusal,
)
from app.answer.stream import RefusalGate
from app.answer.verifier import Verification, verify_answer
from app.search.queryparse import SearchFilters
from app.search.results import SearchHit, SearchResult

Event = Dict[str, Any]


class Searcher(Protocol):
    def search(
        self, query: str, *, mode: str = ..., limit: int = ..., filters: Optional[SearchFilters] = ..., auto_filters: bool = ...
    ) -> SearchResult: ...


class QueryStore(Protocol):
    def log(
        self,
        *,
        user_id: Optional[int],
        question: str,
        answer: str,
        cited_chunk_ids: Sequence[int],
        latency_ms: int,
        tokens_used: int,
        cached: bool,
        refused: bool,
        verification_passed: Optional[bool],
    ) -> Optional[int]: ...


@dataclass
class Prepared:
    user_id: Optional[int]
    question: str
    filters: SearchFilters
    auto_filters: bool
    hits: List[SearchHit]
    notes: List[str]
    started: float
    cache_key: Optional[str] = None
    cached: Optional[CachedAnswer] = None
    no_filings: bool = False


@dataclass
class Outcome:
    """Everything a caller (the eval harness) needs from one finished answer."""

    answer: str
    refused: bool
    verification: Optional[Verification]
    cited_chunk_ids: List[int]
    hits: List[SearchHit]
    tokens_used: int
    latency_ms: int
    cached: bool
    error: Optional[str] = None


def passage_payload(n: int, hit: SearchHit) -> Dict[str, Any]:
    return {
        "n": n,
        "chunk_id": hit.chunk_id,
        "ticker": hit.ticker,
        "company": hit.company,
        "fiscal_year": hit.fiscal_year,
        "form_type": hit.form_type,
        "section": hit.section,
        "kind": hit.kind,
        "text": hit.text,
        "url": hit.url,
    }


class AnswerPipeline:
    def __init__(
        self,
        retriever: Searcher,
        llm: Optional[LLMClient],
        *,
        cache: Optional[AnswerCache] = None,
        budget: Optional[TokenBudget] = None,
        rate_limiter: Optional[UserRateLimiter] = None,
        store: Optional[QueryStore] = None,
        top_k: int = 5,
        max_output_tokens: int = 700,
        number_check_mode: str = "flag",
    ):
        self.retriever = retriever
        self.llm = llm
        self.cache = cache
        self.budget = budget
        self.rate_limiter = rate_limiter
        self.store = store
        self.top_k = top_k
        self.max_output_tokens = max_output_tokens
        self.number_check_mode = number_check_mode

    # -- step 1: everything that can say "no" before streaming starts -------------

    def prepare(
        self,
        user_id: Optional[int],
        question: str,
        filters: Optional[SearchFilters] = None,
        auto_filters: bool = True,
        *,
        enforce_limits: bool = True,
        use_cache: bool = True,
    ) -> Prepared:
        started = time.perf_counter()
        if enforce_limits and user_id is not None:
            if self.rate_limiter is not None:
                self.rate_limiter.check(user_id)
            if self.budget is not None:
                self.budget.check(user_id)

        filters = filters or SearchFilters()
        cache_key: Optional[str] = None
        if use_cache and self.cache is not None and self.llm is not None:
            cache_key = make_cache_key(
                question,
                filters,
                auto_filters,
                model=self.llm.model,
                prompt_version=PROMPT_VERSION,
                top_k=self.top_k,
                corpus_version=self.cache.corpus_version(),
            )
            cached = self.cache.get(cache_key)
            if cached is not None:
                return Prepared(user_id, question, filters, auto_filters, [], cached.notes, started, cache_key, cached)

        result = self.retriever.search(
            question, mode="hybrid", limit=self.top_k, filters=filters, auto_filters=auto_filters
        )
        return Prepared(
            user_id,
            question,
            result.filters,
            auto_filters,
            list(result.hits),
            list(result.notes),
            started,
            cache_key,
            None,
            result.no_matching_filings,
        )

    # -- step 2: the event stream ----------------------------------------------------

    async def run(self, p: Prepared) -> AsyncIterator[Event]:
        if p.cached is not None:
            async for ev in self._replay_cached(p):
                yield ev
            return

        passages = [passage_payload(i, h) for i, h in enumerate(p.hits, start=1)]
        yield {"event": "meta", "data": {"filters": p.filters.to_dict(), "notes": p.notes, "passages": passages, "cached": False}}

        if not p.hits:
            async for ev in self._finish(p, NOT_FOUND_MESSAGE, refused=True, verification=None, tokens=0, cached=False):
                yield ev
            return
        if self.llm is None:
            yield {"event": "error", "data": {"message": "No LLM is configured on the server (set ANTHROPIC_API_KEY)."}}
            return

        gate = RefusalGate()
        collected: List[str] = []
        usage: Optional[Usage] = None
        user_prompt = build_user_prompt(p.question, p.hits, p.notes)
        try:
            async for item in self.llm.stream(SYSTEM_PROMPT, user_prompt, self.max_output_tokens):
                if isinstance(item, TextDelta):
                    collected.append(item.text)
                    shown = gate.feed(item.text)
                    if shown:
                        yield {"event": "token", "data": {"text": shown}}
                elif isinstance(item, Usage):
                    usage = item
            tail = gate.finish()
            if tail:
                yield {"event": "token", "data": {"text": tail}}
        except Exception as exc:  # network, auth, overload: tell the client, record nothing
            yield {"event": "error", "data": {"message": f"The language model request failed ({type(exc).__name__})."}}
            return

        full = "".join(collected).strip()
        tokens = usage.total if usage else (len(user_prompt) + len(SYSTEM_PROMPT) + len(full)) // 4

        if is_refusal(full):
            async for ev in self._finish(p, NOT_FOUND_MESSAGE, refused=True, verification=None, tokens=tokens, cached=False):
                yield ev
            return

        haystacks = {i: f"{h.context}\n{h.text}" for i, h in enumerate(p.hits, start=1)}
        verification = verify_answer(full, haystacks)
        answer = full
        if not verification.passed and self.number_check_mode == "reject":
            answer = REJECTED_MESSAGE
            yield {"event": "replace", "data": {"text": answer}}
        yield {"event": "verification", "data": {**verification.to_dict(), "mode": self.number_check_mode}}
        async for ev in self._finish(p, answer, refused=False, verification=verification, tokens=tokens, cached=False, rejected=answer is not full):
            yield ev

    async def _replay_cached(self, p: Prepared) -> AsyncIterator[Event]:
        c = p.cached
        assert c is not None
        yield {"event": "meta", "data": {"filters": p.filters.to_dict(), "notes": c.notes, "passages": c.passages, "cached": True}}
        yield {"event": "token", "data": {"text": c.answer}}
        if c.verification is not None:
            yield {"event": "verification", "data": c.verification}
        latency = int((time.perf_counter() - p.started) * 1000)
        query_id = await self._log(p, c.answer, c.cited_chunk_ids, latency, 0, True, c.refused, (c.verification or {}).get("passed"))
        yield {
            "event": "done",
            "data": {"query_id": query_id, "refused": c.refused, "cached": True, "tokens_used": 0,
                     "latency_ms": latency, "cited_chunk_ids": c.cited_chunk_ids, "citations": c.citations},
        }

    async def _finish(
        self,
        p: Prepared,
        answer: str,
        *,
        refused: bool,
        verification: Optional[Verification],
        tokens: int,
        cached: bool,
        rejected: bool = False,
    ) -> AsyncIterator[Event]:
        if refused:
            yield {"event": "token", "data": {"text": answer}}
        citations = [n for n in (verification.citations if verification else []) if 1 <= n <= len(p.hits)]
        cited_ids = [p.hits[n - 1].chunk_id for n in citations]
        passed = None if refused else (verification.passed if verification else None)
        latency = int((time.perf_counter() - p.started) * 1000)

        if p.user_id is not None and self.budget is not None and tokens:
            await asyncio.to_thread(self.budget.charge, p.user_id, tokens)
        if self.cache is not None and p.cache_key and not rejected and cacheable(refused, passed):
            entry = CachedAnswer(
                answer=answer,
                refused=refused,
                citations=citations,
                cited_chunk_ids=cited_ids,
                passages=[passage_payload(i, h) for i, h in enumerate(p.hits, start=1)],
                verification=({**verification.to_dict(), "mode": self.number_check_mode} if verification else None),
                notes=p.notes,
            )
            await asyncio.to_thread(self.cache.put, p.cache_key, entry)
        query_id = await self._log(p, answer, cited_ids, latency, tokens, cached, refused, passed)
        yield {
            "event": "done",
            "data": {"query_id": query_id, "refused": refused, "cached": cached, "tokens_used": tokens,
                     "latency_ms": latency, "cited_chunk_ids": cited_ids, "citations": citations},
        }

    async def _log(
        self, p: Prepared, answer: str, cited_ids: Sequence[int], latency: int, tokens: int,
        cached: bool, refused: bool, passed: Optional[bool],
    ) -> Optional[int]:
        if self.store is None:
            return None
        try:
            return await asyncio.to_thread(
                lambda: self.store.log(  # type: ignore[union-attr]
                    user_id=p.user_id, question=p.question, answer=answer, cited_chunk_ids=list(cited_ids),
                    latency_ms=latency, tokens_used=tokens, cached=cached, refused=refused,
                    verification_passed=passed,
                )
            )
        except Exception:
            return None  # a logging failure must never fail the user's answer

    # -- convenience for evaluation and tests --------------------------------------------

    async def answer_once(self, question: str, filters: Optional[SearchFilters] = None, auto_filters: bool = True) -> Outcome:
        """Run the full pipeline without limits, cache or logging side effects on the user."""
        p = await asyncio.to_thread(
            self.prepare, None, question, filters, auto_filters, enforce_limits=False, use_cache=False
        )
        text_parts: List[str] = []
        verification: Optional[Verification] = None
        done: Dict[str, Any] = {}
        error: Optional[str] = None
        async for ev in self.run(p):
            kind, data = ev["event"], ev["data"]
            if kind == "token":
                text_parts.append(data["text"])
            elif kind == "replace":
                text_parts = [data["text"]]
            elif kind == "verification":
                verification = Verification(
                    citations=list(data["citations"]),
                    invalid_citations=list(data["invalid_citations"]),
                    unsupported_numbers=list(data["unsupported_numbers"]),
                    checked_numbers=int(data["checked_numbers"]),
                )
            elif kind == "done":
                done = data
            elif kind == "error":
                error = data["message"]
        return Outcome(
            answer="".join(text_parts),
            refused=bool(done.get("refused", False)),
            verification=verification,
            cited_chunk_ids=list(done.get("cited_chunk_ids", [])),
            hits=p.hits,
            tokens_used=int(done.get("tokens_used", 0)),
            latency_ms=int(done.get("latency_ms", 0)),
            cached=bool(done.get("cached", False)),
            error=error,
        )


__all__ = ["AnswerPipeline", "Outcome", "Prepared", "RateLimited", "BudgetExceeded"]
