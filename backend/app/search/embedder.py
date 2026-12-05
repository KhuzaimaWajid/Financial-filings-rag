"""Text -> vector.

MiniLM (sentence-transformers/all-MiniLM-L6-v2, 384 dims, cosine) is the real model.
It reads at most 256 word pieces, so the *start* of a long chunk (or table) is what gets
embedded; the keyword index sees the whole text, which is one reason hybrid search helps.

HashingEmbedder is a deterministic, dependency-free bag-of-words embedder used by tests
and offline demos (EMBEDDING_BACKEND=hash). It is not meant to be good.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
from collections import Counter
from typing import List, Optional, Protocol, Sequence

from app.config import EMBEDDING_DIM, Settings

_WORD_RE = re.compile(r"[a-z0-9]+")


class Embedder(Protocol):
    name: str
    dim: int

    def encode(self, texts: Sequence[str]) -> List[List[float]]:
        """Return one L2-normalised vector per text."""


class HashingEmbedder:
    name = "hashing-bow"

    def __init__(self, dim: int = EMBEDDING_DIM):
        self.dim = dim

    def encode(self, texts: Sequence[str]) -> List[List[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> List[float]:
        vec = [0.0] * self.dim
        for token, count in Counter(_WORD_RE.findall(text.lower())).items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[index] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(x * x for x in vec))
        if norm == 0.0:
            return vec
        return [x / norm for x in vec]


class MiniLMEmbedder:
    def __init__(self, model_name: str, batch_size: int = 64):
        self.name = model_name
        self.dim = EMBEDDING_DIM
        self._batch_size = batch_size
        self._model: Optional[object] = None
        self._lock = threading.Lock()

    def _load(self) -> object:
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer  # heavy import, load lazily

                self._model = SentenceTransformer(self.name)
            return self._model

    def encode(self, texts: Sequence[str]) -> List[List[float]]:
        if not texts:
            return []
        model = self._load()
        vectors = model.encode(  # type: ignore[attr-defined]
            list(texts),
            batch_size=self._batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
            convert_to_numpy=True,
        )
        out = vectors.tolist()
        if out and len(out[0]) != self.dim:
            raise RuntimeError(f"model {self.name} returned {len(out[0])} dims, expected {self.dim}")
        return out  # type: ignore[no-any-return]

    def warm_up(self) -> None:
        self._load()


_cache: dict[tuple[str, str, int], Embedder] = {}
_cache_lock = threading.Lock()


def get_embedder(settings: Settings) -> Embedder:
    """One embedder instance per (backend, model, batch) per process."""
    key = (settings.embedding_backend, settings.embedding_model, settings.embedding_batch_size)
    with _cache_lock:
        if key not in _cache:
            if settings.embedding_backend == "hash":
                _cache[key] = HashingEmbedder()
            else:
                _cache[key] = MiniLMEmbedder(settings.embedding_model, settings.embedding_batch_size)
        return _cache[key]
