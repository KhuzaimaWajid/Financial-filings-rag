"""Regression gate: compare a fresh run with the committed baseline.

Baselines live in eval/baseline.json, one block per embedder, because hashing-embedder numbers
and MiniLM numbers are not comparable:

    {"version": 1, "tolerance": 0.02,
     "baselines": {"all-MiniLM-L6-v2": {"retrieval": {"auto": {"hybrid": {"recall@5": 0.9, "mrr": 0.8}, ...}, "none": {...}},
                                        "answers": {"refusal_accuracy": 0.9, ...}}}}

A check fails when current < floor - tolerance. On top of that there is one invariant that does
not depend on any baseline: hybrid Recall@5 must not fall below vector-only Recall@5 (minus
tolerance) in any filter mode. If it does, the keyword half or the fusion is hurting.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

# Answer metrics where bigger is better, and the ones where smaller is better.
HIGHER_IS_BETTER = ("refusal_accuracy", "verification_pass_rate", "citation_relevance", "answer_match_rate")
LOWER_IS_BETTER = ("false_refusal_rate",)
RETRIEVAL_METRICS = ("recall@5", "mrr")


@dataclass(frozen=True)
class Check:
    name: str
    current: Optional[float]
    bound: float
    ok: bool
    kind: str = "floor"  # floor | ceiling | invariant
    skipped: bool = False


@dataclass
class GateResult:
    checks: List[Check]
    messages: List[str]

    @property
    def passed(self) -> bool:
        return all(c.ok for c in self.checks) and not any("FAIL" in m for m in self.messages)

    @property
    def failures(self) -> List[Check]:
        return [c for c in self.checks if not c.ok]


def load_baseline(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {"version": 1, "tolerance": 0.02, "baselines": {}}
    data: Dict[str, Any] = json.loads(path.read_text())
    data.setdefault("tolerance", 0.02)
    data.setdefault("baselines", {})
    return data


def retrieval_metrics(result: Dict[str, Any]) -> Dict[str, Dict[str, Dict[str, float]]]:
    """{filters: {mode: {metric: value}}} for the metrics the gate looks at."""
    out: Dict[str, Dict[str, Dict[str, float]]] = {}
    for filters, modes in result.get("retrieval", {}).items():
        out[filters] = {}
        for mode, summary in modes.items():
            out[filters][mode] = {m: float(summary["summary"][m]) for m in RETRIEVAL_METRICS if m in summary["summary"]}
    return out


def answer_metrics(result: Dict[str, Any]) -> Dict[str, float]:
    answers = result.get("answers")
    if not answers:
        return {}
    return {k: float(v) for k, v in answers["summary"].items() if v is not None and k in HIGHER_IS_BETTER + LOWER_IS_BETTER}


def evaluate_gate(
    result: Dict[str, Any], baseline_file: Dict[str, Any], embedder: str, require_answers: bool = False
) -> GateResult:
    tol = float(baseline_file.get("tolerance", 0.02))
    checks: List[Check] = []
    messages: List[str] = []
    current = retrieval_metrics(result)

    # 1. invariant: hybrid >= vector, whatever the baseline says
    for filters, modes in current.items():
        if "hybrid" in modes and "vector" in modes:
            h, v = modes["hybrid"].get("recall@5"), modes["vector"].get("recall@5")
            if h is not None and v is not None:
                checks.append(Check(f"invariant {filters}: hybrid recall@5 >= vector recall@5", h, v - tol, h >= v - tol - 1e-12, "invariant"))

    # 2. floors from the baseline of this embedder
    base = baseline_file.get("baselines", {}).get(embedder)
    if base is None:
        messages.append(
            f"FAIL: no baseline for embedder {embedder!r} in the baseline file. "
            f"Run once with --update-baseline after checking the numbers by eye."
        )
        return GateResult(checks, messages)

    for filters, modes in base.get("retrieval", {}).items():
        for mode, floors in modes.items():
            for metric, floor in floors.items():
                value = current.get(filters, {}).get(mode, {}).get(metric)
                name = f"retrieval {filters}/{mode} {metric}"
                if value is None:
                    checks.append(Check(name, None, float(floor) - tol, False))
                else:
                    checks.append(Check(name, value, float(floor) - tol, value >= float(floor) - tol - 1e-12))

    base_answers: Dict[str, float] = base.get("answers", {})
    now_answers = answer_metrics(result)
    if base_answers and not now_answers:
        if require_answers:
            messages.append("FAIL: answer metrics are required but no LLM run was made (set ANTHROPIC_API_KEY).")
        else:
            messages.append("NOTE: answer metrics skipped (no LLM run). The answer part of the gate did not run.")
            for metric in base_answers:
                checks.append(Check(f"answers {metric}", None, float(base_answers[metric]), True, skipped=True))
    else:
        errors = (result.get("answers") or {}).get("summary", {}).get("errors", 0) or 0
        if errors:
            messages.append(f"FAIL: {int(errors)} answer request(s) errored; the answer metrics cannot be trusted.")
        for metric, bound in base_answers.items():
            value = now_answers.get(metric)
            name = f"answers {metric}"
            if metric in LOWER_IS_BETTER:
                checks.append(Check(name, value, float(bound) + tol, value is not None and value <= float(bound) + tol + 1e-12, "ceiling"))
            else:
                checks.append(Check(name, value, float(bound) - tol, value is not None and value >= float(bound) - tol - 1e-12))
    return GateResult(checks, messages)


def updated_baseline(baseline_file: Dict[str, Any], result: Dict[str, Any], embedder: str) -> Dict[str, Any]:
    """Return a copy of the baseline file with this embedder's block replaced by the measured numbers."""
    out = json.loads(json.dumps(baseline_file))
    block: Dict[str, Any] = {"retrieval": {}}
    for filters, modes in retrieval_metrics(result).items():
        block["retrieval"][filters] = {
            mode: {m: round(v, 4) for m, v in metrics.items()}
            for mode, metrics in modes.items()
            if mode in ("vector", "hybrid")
        }
    measured = answer_metrics(result)
    if measured:
        block["answers"] = {k: round(v, 4) for k, v in measured.items()}
    elif embedder in out["baselines"] and "answers" in out["baselines"][embedder]:
        block["answers"] = out["baselines"][embedder]["answers"]  # keep the old answer floors; this run had none
    out["baselines"][embedder] = block
    return out


def format_gate(result: GateResult) -> str:
    lines = []
    for c in result.checks:
        mark = "skip" if c.skipped else ("ok  " if c.ok else "FAIL")
        cur = "n/a" if c.current is None else f"{c.current:.3f}"
        op = "<=" if c.kind == "ceiling" else ">="
        lines.append(f"  [{mark}] {c.name}: {cur} (needs {op} {c.bound:.3f})")
    lines.extend(f"  {m}" for m in result.messages)
    lines.append("GATE " + ("PASSED" if result.passed else "FAILED"))
    return "\n".join(lines)
