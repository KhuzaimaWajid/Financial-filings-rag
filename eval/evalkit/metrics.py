"""Metrics. Pure functions over already-collected results, so they are easy to test.

Retrieval (answerable questions only)
    rank of the first relevant chunk in the returned list (1-based) or None
    recall@k = share of questions whose first relevant chunk is within the top k
    MRR      = mean of 1/rank (0 when nothing relevant was returned)

    Recall@k here is "hit rate": did at least one relevant chunk make the top k. With one piece
    of evidence per question it is the same as classic recall.

Answers (needs an LLM)
    refusal_accuracy        unanswerable questions that were refused / all unanswerable
    false_refusal_rate      answerable questions that were refused / all answerable
    verification_pass_rate  answered questions whose citations and numbers verified
    citation_relevance      answered questions where at least one CITED passage is relevant evidence
    answer_match_rate       questions with `answer_contains` whose answer contains all of them
    Rows that errored (network, API) are excluded from every rate and counted in `errors`.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import median
from typing import Dict, List, Optional, Sequence

from evalkit.dataset import HitLike, Question

KS = (1, 3, 5, 10)
MAX_K = max(KS)


def first_relevant_rank(hits: Sequence[HitLike], question: Question) -> Optional[int]:
    for i, hit in enumerate(hits, start=1):
        if question.is_relevant(hit):
            return i
    return None


def _rate(numerator: int, denominator: int) -> Optional[float]:
    return None if denominator == 0 else numerator / denominator


def retrieval_summary(ranks: Sequence[Optional[int]], ks: Sequence[int] = KS) -> Dict[str, float]:
    n = len(ranks)
    out: Dict[str, float] = {"n": float(n)}
    if n == 0:
        return out
    for k in ks:
        out[f"recall@{k}"] = sum(1 for r in ranks if r is not None and r <= k) / n
    out["mrr"] = sum(1.0 / r for r in ranks if r is not None) / n
    return out


def by_tag(questions: Sequence[Question], ranks: Sequence[Optional[int]]) -> Dict[str, Dict[str, float]]:
    tags = sorted({t for q in questions for t in q.tags})
    result: Dict[str, Dict[str, float]] = {}
    for tag in tags:
        picked = [r for q, r in zip(questions, ranks) if tag in q.tags]
        result[tag] = retrieval_summary(picked, ks=(1, 5))
    return result


def latency_summary(values_ms: Sequence[float]) -> Dict[str, float]:
    if not values_ms:
        return {}
    ordered = sorted(values_ms)
    p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
    return {"p50_ms": float(median(ordered)), "p95_ms": float(p95), "max_ms": float(ordered[-1])}


@dataclass
class AnswerRecord:
    question_id: str
    answerable: bool
    refused: bool
    verification_passed: Optional[bool]
    cited_relevant: Optional[bool]  # None when nothing was cited or the question is unanswerable
    answer_matches: Optional[bool]  # None when the question has no `answer_contains`
    tokens: int = 0
    latency_ms: int = 0
    error: Optional[str] = None
    tags: Sequence[str] = ()


def answer_summary(records: Sequence[AnswerRecord]) -> Dict[str, Optional[float]]:
    ok = [r for r in records if r.error is None]
    answerable = [r for r in ok if r.answerable]
    unanswerable = [r for r in ok if not r.answerable]
    answered = [r for r in answerable if not r.refused]
    with_expected = [r for r in answerable if r.answer_matches is not None]
    return {
        "n_answerable": float(len(answerable)),
        "n_unanswerable": float(len(unanswerable)),
        "errors": float(len(records) - len(ok)),
        "refusal_accuracy": _rate(sum(1 for r in unanswerable if r.refused), len(unanswerable)),
        "false_refusal_rate": _rate(sum(1 for r in answerable if r.refused), len(answerable)),
        "verification_pass_rate": _rate(sum(1 for r in answered if r.verification_passed), len(answered)),
        "citation_relevance": _rate(sum(1 for r in answered if r.cited_relevant), len(answered)),
        "answer_match_rate": _rate(sum(1 for r in with_expected if r.answer_matches), len(with_expected)),
        "mean_tokens": (sum(r.tokens for r in ok) / len(ok)) if ok else None,
        "p95_latency_ms": latency_summary([float(r.latency_ms) for r in ok]).get("p95_ms"),
    }


def failures(records: Sequence[AnswerRecord]) -> List[AnswerRecord]:
    """Rows worth reading: wrong refusals, answers to unanswerable questions, failed checks."""
    bad: List[AnswerRecord] = []
    for r in records:
        if r.error is not None:
            bad.append(r)
        elif not r.answerable and not r.refused:
            bad.append(r)
        elif r.answerable and (r.refused or r.verification_passed is False or r.cited_relevant is False or r.answer_matches is False):
            bad.append(r)
    return bad
