import asyncio
import json
from types import SimpleNamespace

import pytest

from evalkit import gate
from evalkit.dataset import parse_question
from evalkit.metrics import (
    AnswerRecord, answer_summary, by_tag, failures, first_relevant_rank, latency_summary, retrieval_summary,
)
from evalkit.report import build_result, to_markdown
from evalkit.runner import RetrievalRun, run_answers, run_retrieval


def question(qid="q1", tags=(), answerable=True, contains="alpha beta", **kw):
    raw = {"id": qid, "question": f"question {qid}?", "answerable": answerable, "tags": list(tags),
           "evidence": [{"ticker": "AAA", "fiscal_year": 2025, "contains": contains}] if answerable else []}
    raw.update(kw)
    return parse_question(raw, "t")


def hit(text, chunk_id=1, ticker="AAA", year=2025, section="Item 1"):
    return SimpleNamespace(ticker=ticker, fiscal_year=year, section=section, text=text, chunk_id=chunk_id)


# ------------------------------------------------------------------ retrieval metrics

def test_first_relevant_rank():
    hits = [hit("nothing"), hit("has ALPHA   beta inside"), hit("alpha beta")]
    assert first_relevant_rank(hits, question()) == 2
    assert first_relevant_rank([hit("zzz")], question()) is None
    assert first_relevant_rank([], question()) is None


def test_recall_and_mrr():
    s = retrieval_summary([1, 3, None, 6, 2])
    assert s["n"] == 5
    assert s["recall@1"] == pytest.approx(0.2) and s["recall@3"] == pytest.approx(0.6)
    assert s["recall@5"] == pytest.approx(0.6) and s["recall@10"] == pytest.approx(0.8)
    assert s["mrr"] == pytest.approx((1 + 1 / 3 + 0 + 1 / 6 + 1 / 2) / 5)
    assert retrieval_summary([]) == {"n": 0.0}


def test_breakdown_by_tag_counts_a_question_in_every_tag_it_has():
    qs = [question("a", ["x", "y"]), question("b", ["x"]), question("c", ["y"])]
    out = by_tag(qs, [1, None, 7])
    assert out["x"]["n"] == 2 and out["x"]["recall@5"] == pytest.approx(0.5)
    assert out["y"]["n"] == 2 and out["y"]["recall@5"] == pytest.approx(0.5)


def test_latency_summary():
    assert latency_summary([]) == {}
    s = latency_summary([10, 20, 30, 40, 100])
    assert s["p50_ms"] == 30 and s["p95_ms"] == 100 and s["max_ms"] == 100


# ------------------------------------------------------------------ answer metrics

def rec(qid, answerable, refused, verified=None, cited=None, match=None, error=None):
    return AnswerRecord(qid, answerable, refused, verified, cited, match, tokens=100, latency_ms=50, error=error)


def test_answer_summary_rates_and_error_exclusion():
    records = [
        rec("a1", True, False, True, True, True),
        rec("a2", True, False, False, True, False),
        rec("a3", True, True),                      # false refusal
        rec("a4", True, False, error="boom"),
        rec("u1", False, True),
        rec("u2", False, False, True),              # answered an unanswerable question
        rec("u3", False, True),
    ]
    s = answer_summary(records)
    assert s["errors"] == 1 and s["n_answerable"] == 3 and s["n_unanswerable"] == 3
    assert s["refusal_accuracy"] == pytest.approx(2 / 3)
    assert s["false_refusal_rate"] == pytest.approx(1 / 3)
    assert s["verification_pass_rate"] == pytest.approx(1 / 2)   # over the 2 answered answerable
    assert s["citation_relevance"] == pytest.approx(1.0)
    assert s["answer_match_rate"] == pytest.approx(1 / 2)        # only a1 and a2 had expectations
    assert s["mean_tokens"] == 100
    assert {r.question_id for r in failures(records)} == {"a2", "a3", "a4", "u2"}


def test_rates_are_none_when_the_denominator_is_empty():
    s = answer_summary([rec("a1", True, False, True, True, None)])
    assert s["refusal_accuracy"] is None and s["answer_match_rate"] is None


# ------------------------------------------------------------------ runner

class FakeRetriever:
    def __init__(self, table):
        self.table, self.calls = table, []

    def search(self, query, *, mode="hybrid", limit=5, filters=None, auto_filters=True):
        self.calls.append((query, mode, limit, auto_filters))
        return SimpleNamespace(hits=self.table.get((query, mode), []), notes=["n"] if not auto_filters else [])


def test_run_retrieval_covers_every_mode_and_filter_setting():
    qs = [question("q1"), question("q2")]
    retriever = FakeRetriever({("question q1?", "hybrid"): [hit("x"), hit("alpha beta")], ("question q2?", "hybrid"): [hit("alpha beta")]})
    runs = run_retrieval(retriever, qs, ["vector", "hybrid"], ["auto", "none"])
    assert set(runs) == {("auto", "vector"), ("auto", "hybrid"), ("none", "vector"), ("none", "hybrid")}
    assert runs[("auto", "hybrid")].ranks == [2, 1] and runs[("auto", "vector")].ranks == [None, None]
    assert all(limit == 10 for _, _, limit, _ in retriever.calls)
    assert {a for *_, a in retriever.calls} == {True, False}


class FakePipeline:
    async def answer_once(self, text, filters=None, auto_filters=True):
        if "boom" in text:
            raise RuntimeError("down")
        refused = text.startswith("unans")
        verification = None if refused else SimpleNamespace(passed=True)
        return SimpleNamespace(
            answer="NOT FOUND" if refused else "Revenue was 842.6 [1].", refused=refused, verification=verification,
            cited_chunk_ids=[] if refused else [7], hits=[] if refused else [hit("alpha beta", chunk_id=7)],
            tokens_used=120, latency_ms=30, error=None,
        )


def test_run_answers_scores_relevance_match_and_survives_failures():
    qs = [
        question("a1", answer_contains=["842.6"]),
        question("a2", answer_contains=["999"]),
        parse_question({"id": "u1", "question": "unans?", "answerable": False}, "t"),
        parse_question({"id": "e1", "question": "boom", "answerable": False}, "t"),
    ]
    records, texts = asyncio.run(run_answers(FakePipeline(), qs, concurrency=2))
    by_id = {r.question_id: r for r in records}
    assert by_id["a1"].cited_relevant is True and by_id["a1"].answer_matches is True
    assert by_id["a2"].answer_matches is False
    assert by_id["u1"].refused is True and by_id["u1"].cited_relevant is None
    assert by_id["e1"].error and "RuntimeError" in by_id["e1"].error
    assert texts["a1"].startswith("Revenue")


def test_report_contains_the_numbers_and_notes_a_missing_llm():
    qs = [question("q1", ["exact_term"]), question("q2", ["semantic"])]
    runs = {("auto", "hybrid"): RetrievalRun("hybrid", "auto", [1, None], [5.0, 7.0], [[], []]),
            ("auto", "vector"): RetrievalRun("vector", "auto", [2, None], [5.0, 7.0], [[], []])}
    result = build_result(questions=qs, runs=runs, answers=None, answer_texts=None, embedder="hashing-bow", llm_model=None, corpus={"filings": 5, "chunks": 40})
    md = to_markdown(result)
    assert "| auto | hybrid | 50.0% | 50.0% | 50.0% | 50.0% | 0.500 |" in md
    assert "Not measured: no `ANTHROPIC_API_KEY`" in md and "q2" in md
    json.dumps(result)  # serialisable


# ------------------------------------------------------------------ gate

def make_result(hybrid=0.9, vector=0.8, none_hybrid=0.7, none_vector=0.6, answers=None):
    def entry(r5, mrr):
        return {"summary": {"recall@5": r5, "mrr": mrr}}
    result = {"retrieval": {"auto": {"hybrid": entry(hybrid, 0.8), "vector": entry(vector, 0.7)},
                            "none": {"hybrid": entry(none_hybrid, 0.6), "vector": entry(none_vector, 0.5)}}, "answers": None}
    if answers is not None:
        result["answers"] = {"summary": answers}
    return result


BASE = {"tolerance": 0.02, "baselines": {"emb": {
    "retrieval": {"auto": {"hybrid": {"recall@5": 0.9, "mrr": 0.8}, "vector": {"recall@5": 0.8}}, "none": {"hybrid": {"recall@5": 0.7}}},
    "answers": {"refusal_accuracy": 0.9, "false_refusal_rate": 0.1},
}}}
GOOD_ANSWERS = {"refusal_accuracy": 0.95, "false_refusal_rate": 0.05, "errors": 0}


def test_gate_passes_when_nothing_regressed_and_tolerates_noise():
    assert gate.evaluate_gate(make_result(answers=GOOD_ANSWERS), BASE, "emb").passed
    assert gate.evaluate_gate(make_result(hybrid=0.885, answers=GOOD_ANSWERS), BASE, "emb").passed  # within 0.02


def test_gate_fails_on_a_retrieval_drop_beyond_tolerance():
    out = gate.evaluate_gate(make_result(hybrid=0.85, vector=0.8, answers=GOOD_ANSWERS), BASE, "emb")
    assert not out.passed
    assert [c.name for c in out.failures] == ["retrieval auto/hybrid recall@5"]


def test_hybrid_worse_than_vector_trips_the_invariant_even_without_a_baseline_floor():
    out = gate.evaluate_gate(make_result(hybrid=0.7, vector=0.9, answers=GOOD_ANSWERS), {"tolerance": 0.02, "baselines": {"emb": {"retrieval": {}}}}, "emb")
    assert not out.passed and out.failures[0].kind == "invariant"


def test_answer_floors_and_ceilings():
    bad = dict(GOOD_ANSWERS, refusal_accuracy=0.8)
    assert not gate.evaluate_gate(make_result(answers=bad), BASE, "emb").passed
    too_many_refusals = dict(GOOD_ANSWERS, false_refusal_rate=0.2)
    out = gate.evaluate_gate(make_result(answers=too_many_refusals), BASE, "emb")
    assert [c.kind for c in out.failures] == ["ceiling"]


def test_missing_answers_are_skipped_unless_required():
    out = gate.evaluate_gate(make_result(), BASE, "emb")
    assert out.passed and any("skipped" in m for m in out.messages)
    assert all(c.skipped for c in out.checks if c.name.startswith("answers"))
    assert not gate.evaluate_gate(make_result(), BASE, "emb", require_answers=True).passed


def test_errored_answer_requests_fail_the_gate():
    out = gate.evaluate_gate(make_result(answers=dict(GOOD_ANSWERS, errors=2)), BASE, "emb")
    assert not out.passed and any("errored" in m for m in out.messages)


def test_unknown_embedder_fails_with_instructions():
    out = gate.evaluate_gate(make_result(), BASE, "other")
    assert not out.passed and "--update-baseline" in out.messages[0]


def test_update_baseline_replaces_only_this_embedders_block_and_keeps_old_answer_floors():
    result = make_result()
    new = gate.updated_baseline(BASE, result, "emb")
    block = new["baselines"]["emb"]
    assert block["retrieval"]["auto"]["hybrid"] == {"recall@5": 0.9, "mrr": 0.8}
    assert "keyword" not in block["retrieval"]["auto"]
    assert block["answers"] == BASE["baselines"]["emb"]["answers"]  # no LLM in this run: floors kept
    assert BASE["baselines"]["emb"]["retrieval"]["auto"]["hybrid"]["recall@5"] == 0.9  # input untouched

    fresh = gate.updated_baseline({"baselines": {}}, make_result(answers=GOOD_ANSWERS), "new-embedder")
    assert fresh["baselines"]["new-embedder"]["answers"]["refusal_accuracy"] == 0.95
    assert "errors" not in fresh["baselines"]["new-embedder"]["answers"]


def test_load_baseline_defaults_when_file_is_missing(tmp_path):
    assert gate.load_baseline(tmp_path / "none.json") == {"version": 1, "tolerance": 0.02, "baselines": {}}
    f = tmp_path / "b.json"
    f.write_text(json.dumps({"baselines": {"e": {}}}))
    assert gate.load_baseline(f)["tolerance"] == 0.02
    assert "GATE FAILED" in gate.format_gate(gate.evaluate_gate(make_result(hybrid=0.1), BASE, "emb"))
