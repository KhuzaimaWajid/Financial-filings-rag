"""Question files (JSONL) and the definition of a "relevant" passage.

One JSON object per line:

    {"id": "a001",
     "question": "Which supplier is the single source of Northwind's lidar sensors?",
     "answerable": true,
     "evidence": [{"ticker": "NWRB", "fiscal_year": 2025, "section": "Item 1A",
                   "contains": "single supplier, Aurelian Optics"}],
     "answer_contains": ["Aurelian Optics"],
     "tags": ["exact_term"]}

* A retrieved chunk is RELEVANT when it comes from the evidence's ticker and fiscal year, its
  section label starts with `section` (optional), and its text contains `contains`
  (case and whitespace are ignored). With several evidence items, matching any one counts.
* `answer_contains` (optional) are strings the final answer must include, e.g. the key number.
  This is a cheap correctness check, not a judge of wording.
* Unanswerable questions have `"answerable": false` and no evidence. The right behaviour is to refuse.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple

_WS = re.compile(r"\s+")


class DatasetError(ValueError):
    """The question file is malformed. The message names the file and line."""


def normalize(text: str) -> str:
    """Lower-case and collapse whitespace, so table layout and line breaks do not matter."""
    return _WS.sub(" ", text.lower()).strip()


class HitLike(Protocol):
    ticker: str
    fiscal_year: int
    section: str
    text: str


@dataclass(frozen=True)
class Evidence:
    ticker: str
    fiscal_year: int
    contains: str
    section: Optional[str] = None

    def matches(self, hit: HitLike) -> bool:
        if hit.ticker.upper() != self.ticker or int(hit.fiscal_year) != self.fiscal_year:
            return False
        if self.section and not normalize(hit.section).startswith(normalize(self.section)):
            return False
        return normalize(self.contains) in normalize(hit.text)


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    answerable: bool
    evidence: Tuple[Evidence, ...] = ()
    answer_contains: Tuple[str, ...] = ()
    tags: Tuple[str, ...] = ()

    def is_relevant(self, hit: HitLike) -> bool:
        return any(e.matches(hit) for e in self.evidence)

    def answer_matches(self, answer: str) -> bool:
        flat = normalize(answer)
        return all(normalize(s) in flat for s in self.answer_contains)


def _parse_evidence(raw: Any, where: str) -> Evidence:
    if not isinstance(raw, dict):
        raise DatasetError(f"{where}: each evidence item must be an object")
    for key in ("ticker", "fiscal_year", "contains"):
        if key not in raw:
            raise DatasetError(f"{where}: evidence is missing '{key}'")
    contains = str(raw["contains"]).strip()
    if len(normalize(contains)) < 6:
        raise DatasetError(f"{where}: evidence 'contains' is too short to identify a passage: {contains!r}")
    try:
        year = int(raw["fiscal_year"])
    except (TypeError, ValueError):
        raise DatasetError(f"{where}: fiscal_year must be an integer") from None
    section = raw.get("section")
    return Evidence(str(raw["ticker"]).strip().upper(), year, contains, str(section).strip() if section else None)


def parse_question(raw: Any, where: str) -> Question:
    if not isinstance(raw, dict):
        raise DatasetError(f"{where}: expected a JSON object")
    for key in ("id", "question", "answerable"):
        if key not in raw:
            raise DatasetError(f"{where}: missing '{key}'")
    if not isinstance(raw["answerable"], bool):
        raise DatasetError(f"{where}: 'answerable' must be true or false")
    text = str(raw["question"]).strip()
    if not text:
        raise DatasetError(f"{where}: empty question")
    evidence = tuple(_parse_evidence(e, where) for e in raw.get("evidence", []))
    if raw["answerable"] and not evidence:
        raise DatasetError(f"{where}: answerable question {raw['id']!r} needs at least one evidence item")
    if not raw["answerable"] and evidence:
        raise DatasetError(f"{where}: unanswerable question {raw['id']!r} must not have evidence")
    tags = raw.get("tags", [])
    answer_contains = raw.get("answer_contains", [])
    if not isinstance(tags, list) or not isinstance(answer_contains, list):
        raise DatasetError(f"{where}: 'tags' and 'answer_contains' must be lists")
    return Question(
        id=str(raw["id"]),
        question=text,
        answerable=bool(raw["answerable"]),
        evidence=evidence,
        answer_contains=tuple(str(s) for s in answer_contains),
        tags=tuple(str(t) for t in tags),
    )


def load_questions(paths: Iterable[Path]) -> List[Question]:
    questions: List[Question] = []
    seen: Dict[str, str] = {}
    for path in paths:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            where = f"{path.name}:{number}"
            try:
                raw = json.loads(line)
            except json.JSONDecodeError as exc:
                raise DatasetError(f"{where}: invalid JSON ({exc.msg})") from None
            q = parse_question(raw, where)
            if q.id in seen:
                raise DatasetError(f"{where}: duplicate id {q.id!r} (first used in {seen[q.id]})")
            seen[q.id] = where
            questions.append(q)
    if not questions:
        raise DatasetError("no questions found")
    return questions


def question_files(directory: Path) -> List[Path]:
    return sorted(directory.glob("*.jsonl"))


def split(questions: Sequence[Question]) -> Tuple[List[Question], List[Question]]:
    return [q for q in questions if q.answerable], [q for q in questions if not q.answerable]
