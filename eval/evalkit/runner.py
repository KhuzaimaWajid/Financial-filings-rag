"""Run the retriever and the answer pipeline over a question set and collect raw results."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol, Sequence, Tuple

from evalkit.dataset import Question
from evalkit.metrics import MAX_K, AnswerRecord, first_relevant_rank


class SearcherLike(Protocol):
    def search(self, query: str, *, mode: str = ..., limit: int = ..., filters: Any = ..., auto_filters: bool = ...) -> Any: ...


class AnswererLike(Protocol):
    async def answer_once(self, question: str, filters: Any = ..., auto_filters: bool = ...) -> Any: ...


@dataclass
class RetrievalRun:
    """Results of one configuration (mode x filters) over the answerable questions."""

    mode: str
    filters: str  # "auto" = company/year detected from the question text, "none" = raw search
    ranks: List[Optional[int]] = field(default_factory=list)
    latencies_ms: List[float] = field(default_factory=list)
    notes: List[List[str]] = field(default_factory=list)


def run_retrieval(
    retriever: SearcherLike,
    questions: Sequence[Question],
    modes: Sequence[str],
    filter_modes: Sequence[str],
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[Tuple[str, str], RetrievalRun]:
    runs: Dict[Tuple[str, str], RetrievalRun] = {}
    for filters in filter_modes:
        for mode in modes:
            run = RetrievalRun(mode, filters)
            for q in questions:
                started = time.perf_counter()
                result = retriever.search(q.question, mode=mode, limit=MAX_K, auto_filters=(filters == "auto"))
                run.latencies_ms.append((time.perf_counter() - started) * 1000)
                run.ranks.append(first_relevant_rank(result.hits, q))
                run.notes.append(list(result.notes))
            runs[(filters, mode)] = run
            if progress:
                progress(f"retrieval {filters}/{mode}: {len(questions)} questions")
    return runs


async def run_answers(
    pipeline: AnswererLike,
    questions: Sequence[Question],
    concurrency: int = 4,
    progress: Optional[Callable[[str], None]] = None,
) -> Tuple[List[AnswerRecord], Dict[str, str]]:
    """Returns (records, {question id: answer text}). A failing question never aborts the run."""
    gate = asyncio.Semaphore(max(1, concurrency))
    texts: Dict[str, str] = {}
    done = 0

    async def one(q: Question) -> AnswerRecord:
        nonlocal done
        async with gate:
            try:
                out = await pipeline.answer_once(q.question)
            except Exception as exc:  # keep going; the error is counted and shown in the report
                done += 1
                return AnswerRecord(q.id, q.answerable, False, None, None, None, error=f"{type(exc).__name__}: {exc}", tags=q.tags)
        done += 1
        if progress and done % 10 == 0:
            progress(f"answers {done}/{len(questions)}")
        texts[q.id] = out.answer
        if out.error:
            return AnswerRecord(q.id, q.answerable, False, None, None, None, error=out.error, tags=q.tags)
        cited_relevant: Optional[bool] = None
        if q.answerable and not out.refused:
            by_id = {h.chunk_id: h for h in out.hits}
            cited_relevant = any(q.is_relevant(by_id[c]) for c in out.cited_chunk_ids if c in by_id)
        matches: Optional[bool] = None
        if q.answerable and q.answer_contains:
            matches = (not out.refused) and q.answer_matches(out.answer)
        return AnswerRecord(
            question_id=q.id,
            answerable=q.answerable,
            refused=out.refused,
            verification_passed=None if out.verification is None else out.verification.passed,
            cited_relevant=cited_relevant,
            answer_matches=matches,
            tokens=out.tokens_used,
            latency_ms=out.latency_ms,
            tags=q.tags,
        )

    records = await asyncio.gather(*(one(q) for q in questions))
    return list(records), texts
