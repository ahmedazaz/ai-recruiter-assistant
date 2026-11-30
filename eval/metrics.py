"""Ranking metrics over graded labels (0-3).

`ranked` is the list of labels in the order the system ranked the candidates; `labels` are all the
labels of the pool (needed for the ideal ranking and for recall).

  * NDCG@k: gain 2^label - 1, discount 1 / log2(rank + 1). None when no candidate has gain.
  * Precision@k / Recall@k: a candidate is relevant when label >= RELEVANT (2 = good fit).
    Precision divides by k; Recall is None when the pool has no relevant candidate.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

RELEVANT = 2


def dcg(labels: Sequence[int], k: int) -> float:
    return sum((2 ** rel - 1) / math.log2(i + 2) for i, rel in enumerate(labels[:k]))


def ndcg(ranked: Sequence[int], labels: Sequence[int], k: int) -> float | None:
    ideal = dcg(sorted(labels, reverse=True), k)
    return dcg(ranked, k) / ideal if ideal else None


def precision(ranked: Sequence[int], k: int) -> float:
    return sum(rel >= RELEVANT for rel in ranked[:k]) / k


def recall(ranked: Sequence[int], labels: Sequence[int], k: int) -> float | None:
    total = sum(rel >= RELEVANT for rel in labels)
    return sum(rel >= RELEVANT for rel in ranked[:k]) / total if total else None


def all_metrics(ranked: Sequence[int], ks: Sequence[int] = (5, 10)) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for k in ks:
        out[f"ndcg@{k}"] = ndcg(ranked, ranked, k)
        out[f"precision@{k}"] = precision(ranked, k)
        out[f"recall@{k}"] = recall(ranked, ranked, k)
    return out
