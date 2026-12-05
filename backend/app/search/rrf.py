"""Reciprocal Rank Fusion: merge several ranked lists without comparing their scores.

Cosine distances and Postgres ts_rank values live on different scales, so adding or
averaging them is meaningless. RRF only uses *positions*:

    score(d) = sum over lists of  weight / (k + rank_in_list(d))        (rank starts at 1)

A document found by both searches beats one found by a single search; k (default 60,
from the original paper) flattens the advantage of being first.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Sequence


@dataclass(frozen=True)
class Fused:
    id: int
    score: float
    ranks: Mapping[str, int] = field(default_factory=dict)  # source name -> 1-based rank


def reciprocal_rank_fusion(
    rankings: Mapping[str, Sequence[int]],
    k: int = 60,
    weights: Optional[Mapping[str, float]] = None,
) -> List[Fused]:
    if k < 0:
        raise ValueError("k must be >= 0")
    scores: Dict[int, float] = {}
    ranks: Dict[int, Dict[str, int]] = {}
    for source, ids in rankings.items():
        weight = 1.0 if weights is None else weights.get(source, 1.0)
        seen: set[int] = set()
        position = 0
        for doc_id in ids:
            if doc_id in seen:
                continue  # a duplicate in one list only counts at its best position
            seen.add(doc_id)
            position += 1
            scores[doc_id] = scores.get(doc_id, 0.0) + weight / (k + position)
            ranks.setdefault(doc_id, {})[source] = position
    ordered = sorted(
        scores,
        key=lambda d: (-round(scores[d], 15), min(ranks[d].values()), d),  # ties: best single rank, then id
    )
    return [Fused(d, scores[d], dict(ranks[d])) for d in ordered]
