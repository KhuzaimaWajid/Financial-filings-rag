"""Assemble the result dictionary and render it as Markdown."""

from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Optional, Sequence

from evalkit.dataset import Question
from evalkit.metrics import AnswerRecord, answer_summary, by_tag, failures, latency_summary, retrieval_summary
from evalkit.runner import RetrievalRun

MODE_ORDER = ("vector", "keyword", "hybrid")


def build_result(
    *,
    questions: Sequence[Question],
    runs: Dict[Any, RetrievalRun],
    answers: Optional[Sequence[AnswerRecord]],
    answer_texts: Optional[Dict[str, str]],
    embedder: str,
    llm_model: Optional[str],
    corpus: Dict[str, int],
    miss_cutoff: int = 5,
) -> Dict[str, Any]:
    answerable = [q for q in questions if q.answerable]
    retrieval: Dict[str, Dict[str, Any]] = {}
    for (filters, mode), run in runs.items():
        misses = [
            {"id": q.id, "question": q.question, "rank": rank, "notes": notes}
            for q, rank, notes in zip(answerable, run.ranks, run.notes)
            if rank is None or rank > miss_cutoff
        ]
        retrieval.setdefault(filters, {})[mode] = {
            "summary": retrieval_summary(run.ranks),
            "by_tag": by_tag(answerable, run.ranks),
            "latency": latency_summary(run.latencies_ms),
            "misses": misses,
        }
    result: Dict[str, Any] = {
        "meta": {
            "timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "embedder": embedder,
            "llm_model": llm_model,
            "n_answerable": len(answerable),
            "n_unanswerable": len(questions) - len(answerable),
            "corpus": corpus,
        },
        "retrieval": retrieval,
        "answers": None,
    }
    if answers is not None:
        texts = answer_texts or {}
        by_id = {q.id: q for q in questions}
        result["answers"] = {
            "summary": answer_summary(answers),
            "failures": [
                {
                    "id": r.question_id,
                    "question": by_id[r.question_id].question,
                    "answerable": r.answerable,
                    "refused": r.refused,
                    "verification_passed": r.verification_passed,
                    "cited_relevant": r.cited_relevant,
                    "answer_matches": r.answer_matches,
                    "error": r.error,
                    "answer": texts.get(r.question_id, "")[:600],
                }
                for r in failures(answers)
            ],
        }
    return result


def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _row(cells: Sequence[str]) -> str:
    return "| " + " | ".join(cells) + " |"


def to_markdown(result: Dict[str, Any]) -> str:
    meta = result["meta"]
    out: List[str] = [
        "# Evaluation results",
        "",
        f"- Run at: {meta['timestamp']}",
        f"- Embedder: `{meta['embedder']}`; LLM: `{meta['llm_model'] or 'not used (no API key)'}`",
        f"- Questions: {meta['n_answerable']} answerable, {meta['n_unanswerable']} unanswerable",
        f"- Corpus: {meta['corpus'].get('filings', '?')} filings, {meta['corpus'].get('chunks', '?')} chunks",
        "",
        "## Retrieval: Recall@5, vector-only vs hybrid",
        "",
        "`auto` = company and year are detected in the question and used as filters (what the product does). "
        "`none` = no filters (tests the ranking itself).",
        "",
        _row(["Filters", "Mode", "Recall@1", "Recall@3", "Recall@5", "Recall@10", "MRR", "p50 ms", "p95 ms"]),
        _row(["---"] * 9),
    ]
    for filters in sorted(result["retrieval"]):
        for mode in MODE_ORDER:
            entry = result["retrieval"][filters].get(mode)
            if not entry:
                continue
            s, lat = entry["summary"], entry["latency"]
            out.append(
                _row(
                    [filters, mode]
                    + [_pct(s.get(f"recall@{k}")) for k in (1, 3, 5, 10)]
                    + [f"{s.get('mrr', 0):.3f}", f"{lat.get('p50_ms', 0):.0f}", f"{lat.get('p95_ms', 0):.0f}"]
                )
            )

    out += ["", "### Recall@5 by question type", ""]
    for filters in sorted(result["retrieval"]):
        modes = [m for m in MODE_ORDER if m in result["retrieval"][filters]]
        tags = sorted({t for m in modes for t in result["retrieval"][filters][m]["by_tag"]})
        if not tags:
            continue
        out += [f"Filters `{filters}`", "", _row(["Tag", "n"] + modes), _row(["---"] * (2 + len(modes)))]
        for tag in tags:
            n = int(result["retrieval"][filters][modes[0]]["by_tag"][tag]["n"])
            out.append(_row([tag, str(n)] + [_pct(result["retrieval"][filters][m]["by_tag"][tag].get("recall@5")) for m in modes]))
        out.append("")

    out += ["### Questions missing from the top 5", ""]
    any_miss = False
    for filters in sorted(result["retrieval"]):
        for mode in ("hybrid",):
            entry = result["retrieval"][filters].get(mode)
            if entry and entry["misses"]:
                any_miss = True
                out.append(f"`{filters}/{mode}`:")
                for m in entry["misses"][:25]:
                    where = "not found in top 10" if m["rank"] is None else f"rank {m['rank']}"
                    out.append(f"- {m['id']} ({where}): {m['question']}")
                out.append("")
    if not any_miss:
        out += ["None for hybrid search.", ""]

    answers = result.get("answers")
    out += ["## Answers", ""]
    if not answers:
        out += ["Not measured: no `ANTHROPIC_API_KEY` was available, so no answers were generated.", ""]
    else:
        s = answers["summary"]
        out += [
            _row(["Metric", "Value"]),
            _row(["---", "---"]),
            _row(["Refusal accuracy on unanswerable questions", _pct(s["refusal_accuracy"])]),
            _row(["False refusals on answerable questions", _pct(s["false_refusal_rate"])]),
            _row(["Answers whose citations and numbers verified", _pct(s["verification_pass_rate"])]),
            _row(["Answers citing at least one relevant passage", _pct(s["citation_relevance"])]),
            _row(["Answers containing the expected figure/term", _pct(s["answer_match_rate"])]),
            _row(["Requests that errored", str(int(s["errors"] or 0))]),
            _row(["Mean tokens per question", "n/a" if s["mean_tokens"] is None else f"{s['mean_tokens']:.0f}"]),
            "",
        ]
        if answers["failures"]:
            out += ["### Answers worth reading", ""]
            for f in answers["failures"][:25]:
                flags = [k for k in ("refused", "verification_passed", "cited_relevant", "answer_matches") if f[k] is not None]
                detail = ", ".join(f"{k}={f[k]}" for k in flags)
                out.append(f"- {f['id']} ({'answerable' if f['answerable'] else 'unanswerable'}; {detail}): {f['question']}")
                if f["error"]:
                    out.append(f"  - error: {f['error']}")
                elif f["answer"]:
                    out.append(f"  - answer: {f['answer'][:200]!r}")
            out.append("")
    return "\n".join(out) + "\n"
