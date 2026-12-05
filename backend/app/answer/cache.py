"""Answer cache: repeated questions cost nothing.

The key covers everything that could change the answer: the normalised question, the
filters, the model, the prompt version, the number of passages, and the corpus version
(bumped whenever a filing is (re)indexed), so a stale answer is never served after the
index changed. Only answers that passed verification, and refusals, are cached.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from app.answer.kv import KV
from app.config import CORPUS_VERSION_KEY
from app.search.queryparse import SearchFilters


@dataclass
class CachedAnswer:
    answer: str
    refused: bool
    citations: List[int]
    cited_chunk_ids: List[int]
    passages: List[Dict[str, Any]]
    verification: Optional[Dict[str, Any]] = None
    notes: List[str] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> "CachedAnswer":
        return cls(**json.loads(raw))


def normalize_question(question: str) -> str:
    return re.sub(r"\s+", " ", question.strip().lower()).rstrip("?! .")


def make_cache_key(
    question: str,
    filters: SearchFilters,
    auto_filters: bool,
    *,
    model: str,
    prompt_version: str,
    top_k: int,
    corpus_version: str,
) -> str:
    material = json.dumps(
        {
            "q": normalize_question(question),
            "f": filters.to_dict(),
            "auto": auto_filters,
            "model": model,
            "prompt": prompt_version,
            "k": top_k,
            "corpus": corpus_version,
        },
        sort_keys=True,
    )
    return "answer:" + hashlib.sha256(material.encode("utf-8")).hexdigest()


class AnswerCache:
    def __init__(self, kv: KV, ttl_seconds: int = 86400):
        self._kv = kv
        self._ttl = ttl_seconds

    def corpus_version(self) -> str:
        return self._kv.get(CORPUS_VERSION_KEY) or "0"

    def get(self, key: str) -> Optional[CachedAnswer]:
        raw = self._kv.get(key)
        if raw is None:
            return None
        try:
            return CachedAnswer.from_json(raw)
        except (ValueError, TypeError):
            return None  # corrupt or from an older schema: treat as a miss

    def put(self, key: str, value: CachedAnswer) -> None:
        self._kv.set(key, value.to_json(), self._ttl)


def cacheable(refused: bool, verification_passed: Optional[bool]) -> bool:
    return refused or bool(verification_passed)

