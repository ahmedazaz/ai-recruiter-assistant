"""Ranking metrics, checked against values computed by hand, and the evaluation guard rails."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import evaluate  # noqa: E402
import metrics  # noqa: E402


def test_ndcg_by_hand() -> None:
    ranked = [0, 3, 2]
    dcg = 0 + 7 / math.log2(3) + 3 / math.log2(4)   # gains 2^l - 1 = 0, 7, 3
    ideal = 7 + 3 / math.log2(3)                     # order 3, 2, 0
    assert metrics.ndcg(ranked, ranked, 3) == pytest.approx(dcg / ideal)


def test_ndcg_edges() -> None:
    assert metrics.ndcg([3, 2, 1, 0], [3, 2, 1, 0], 10) == 1.0
    assert metrics.ndcg([0, 1, 2, 3], [0, 1, 2, 3], 2) == pytest.approx((1 / math.log2(3)) / (7 + 3 / math.log2(3)))
    assert metrics.ndcg([0, 0, 0], [0, 0, 0], 5) is None, "no relevant candidate: undefined, not 0"


def test_precision_and_recall_use_label_2_as_relevant() -> None:
    ranked = [3, 1, 2, 0, 0, 2]       # relevant: positions 1, 3, 6
    assert metrics.precision(ranked, 5) == 2 / 5
    assert metrics.recall(ranked, ranked, 5) == 2 / 3
    assert metrics.recall([1, 0], [1, 0], 5) is None


def test_mean_skips_undefined_jobs() -> None:
    labels = {("C1", "J1"): 3, ("C2", "J1"): 0, ("C1", "J2"): 0, ("C2", "J2"): 0}
    result = evaluate.score_rankings({"J1": ["C2", "C1"], "J2": ["C1", "C2"]}, labels)
    assert result["per_job"]["J2"]["ndcg@10"] is None
    assert result["mean"]["ndcg@10"] == result["per_job"]["J1"]["ndcg@10"] == pytest.approx(1 / math.log2(3))


def test_hard_case_metrics() -> None:
    labels = {("S", "J1"): 0, ("A", "J1"): 3, ("B", "J1"): 1, ("C", "J1"): 0, ("G", "J1"): 2}
    row = evaluate.score_rankings({"J1": ["S", "B", "A", "C", "G"]}, labels, stuffers={"S", "G"})["per_job"]["J1"]
    assert row["stuffers@5"] == 1, "G is a stuffer but a good fit, so it does not count"
    in_domain = [1, 3, 2]                     # B, A, G in the ranker's order; S and C (label 0) dropped
    assert row["ndcg_in_domain@10"] == pytest.approx(metrics.ndcg(in_domain, in_domain, 10))
    assert row["ndcg_in_domain@10"] < 1


def test_test_split_needs_final() -> None:
    assert evaluate.main(["--ranker", "bm25", "--split", "test"]) == 2
