#!/usr/bin/env python3
"""Evaluate retrieval and grounded answers on a question set, and gate regressions.

    python eval/run_eval.py                    # retrieval metrics (+ answers if ANTHROPIC_API_KEY is set)
    python eval/run_eval.py --gate             # exit 1 if a metric fell below eval/baseline.json
    python eval/run_eval.py --update-baseline  # record this run as the new baseline (review the numbers first)
    python eval/run_eval.py --validate         # only check that every question's evidence is in the database

Needs the database (DATABASE_URL) filled with filings: `python -m app.cli seed-fixtures` for the
synthetic corpus, or real ingestion for EDGAR filings. Results go to eval/results/latest.{json,md}.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "eval")]

from evalkit import gate as gate_mod  # noqa: E402
from evalkit.corpus_check import check_evidence, corpus_size  # noqa: E402
from evalkit.dataset import DatasetError, load_questions, question_files, split  # noqa: E402
from evalkit.report import build_result, to_markdown  # noqa: E402
from evalkit.runner import run_answers, run_retrieval  # noqa: E402


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--questions", nargs="*", type=Path, help="JSONL files (default: every file in eval/questions)")
    p.add_argument("--filters", choices=["auto", "none", "both"], default="both", help="company/year filters from the question text")
    p.add_argument("--modes", nargs="*", default=["vector", "keyword", "hybrid"], choices=["vector", "keyword", "hybrid"])
    p.add_argument("--answers", choices=["auto", "yes", "no"], default="auto", help="generate and score answers (needs an API key)")
    p.add_argument("--max-answer-questions", type=int, default=0, help="cap how many questions get an LLM answer (cost control); 0 = all")
    p.add_argument("--concurrency", type=int, default=4)
    p.add_argument("--out", type=Path, default=ROOT / "eval" / "results")
    p.add_argument("--baseline", type=Path, default=ROOT / "eval" / "baseline.json")
    p.add_argument("--gate", action="store_true", help="exit 1 when a metric is below the baseline")
    p.add_argument("--require-answers", action="store_true", help="with --gate: fail if answer metrics were not measured")
    p.add_argument("--update-baseline", action="store_true")
    p.add_argument("--validate", action="store_true", help="only check evidence against the database")
    p.add_argument("--no-validate", action="store_true", help="skip the evidence check before the run")
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        files = args.questions or question_files(ROOT / "eval" / "questions")
        questions = load_questions(files)
    except DatasetError as exc:
        say(f"dataset error: {exc}")
        return 2
    answerable, unanswerable = split(questions)
    say(f"{len(answerable)} answerable and {len(unanswerable)} unanswerable questions from {len(files)} file(s)")

    from app.answer.llm import AnthropicLLM
    from app.answer.pipeline import AnswerPipeline
    from app.config import get_settings
    from app.db import session_scope
    from app.search.embedder import get_embedder
    from app.search.results import RetrievalConfig
    from app.search.retriever import Retriever

    settings = get_settings()
    size = corpus_size(session_scope)
    if size["chunks"] == 0:
        say("the database has no searchable filings. Run `python -m app.cli seed-fixtures` or ingest filings first.")
        return 2

    if args.validate or not args.no_validate:
        problems = check_evidence(session_scope, answerable)
        if problems:
            say(f"{len(problems)} evidence item(s) are not in the corpus; metrics would be meaningless:")
            for line in problems[:40]:
                say("  " + line)
            return 1
        say("all evidence found in the corpus")
        if args.validate:
            return 0

    embedder = get_embedder(settings)
    retriever = Retriever(
        session_scope,
        embedder,
        RetrievalConfig(candidates=settings.candidates_per_retriever, rrf_k=settings.rrf_k, hnsw_ef_search=settings.hnsw_ef_search),
    )
    filter_modes: List[str] = ["auto", "none"] if args.filters == "both" else [args.filters]
    runs = run_retrieval(retriever, answerable, args.modes, filter_modes, progress=say)

    records = texts = None
    llm_model: Optional[str] = None
    want_answers = args.answers == "yes" or (args.answers == "auto" and bool(settings.anthropic_api_key))
    if want_answers:
        if not settings.anthropic_api_key:
            say("--answers yes needs ANTHROPIC_API_KEY")
            return 2
        llm = AnthropicLLM(settings.anthropic_api_key, settings.llm_model)
        pipeline = AnswerPipeline(
            retriever, llm, top_k=settings.answer_top_k, max_output_tokens=settings.llm_max_output_tokens,
            number_check_mode=settings.number_check_mode,
        )
        subset = list(questions)
        if args.max_answer_questions and args.max_answer_questions < len(subset):
            # keep both kinds: first N answerable-proportional slice, never only one class
            ratio = len(unanswerable) / len(questions)
            n_un = max(1, round(args.max_answer_questions * ratio))
            subset = answerable[: args.max_answer_questions - n_un] + unanswerable[:n_un]
        say(f"asking {llm.model} {len(subset)} questions (concurrency {args.concurrency})")
        records, texts = asyncio.run(run_answers(pipeline, subset, args.concurrency, progress=say))
        llm_model = llm.model
    else:
        say("no ANTHROPIC_API_KEY: answer metrics (refusal accuracy, verification) are NOT measured in this run")

    result = build_result(
        questions=questions, runs=runs, answers=records, answer_texts=texts,
        embedder=embedder.name, llm_model=llm_model, corpus=size,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "latest.json").write_text(json.dumps(result, indent=2) + "\n")
    markdown = to_markdown(result)
    (args.out / "latest.md").write_text(markdown)
    print(markdown)

    status = 0
    baseline = gate_mod.load_baseline(args.baseline)
    if args.update_baseline:
        args.baseline.write_text(json.dumps(gate_mod.updated_baseline(baseline, result, embedder.name), indent=2) + "\n")
        say(f"baseline for {embedder.name!r} written to {args.baseline}")
    elif args.gate:
        outcome = gate_mod.evaluate_gate(result, baseline, embedder.name, require_answers=args.require_answers)
        say(gate_mod.format_gate(outcome))
        status = 0 if outcome.passed else 1
    return status


if __name__ == "__main__":
    raise SystemExit(main())
