"""Phase 11: the LLM-free rankers' fusion and the offline ablation variants."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import ablation  # noqa: E402
import rankers  # noqa: E402

W = {"required": 3.0, "preferred": 1.0}


def v(cv: str, kind: str, pos: int, verdict: str, rationale: str = "", job: str = "J1") -> ablation.V:
    return ablation.V(cv, job, kind, pos, "skill", verdict, rationale)


def test_rrf_rewards_agreement_between_rankings() -> None:
    a = [("x", 9.0), ("y", 5.0), ("z", 1.0)]
    b = [("y", 0.9), ("x", 0.8), ("z", 0.1)]
    fused = [cv for cv, _ in rankers.rrf(a, b)]
    assert fused[2] == "z" and set(fused[:2]) == {"x", "y"}


def test_rules_are_undone_from_the_rationale_prefix() -> None:
    listed = v("C1", "required", 0, "unknown", f"{ablation.LISTED}, so unverified. r")
    equiv = v("C1", "required", 7, "met", f"{ablation.EQUIVALENT}: the experience requirement is met. Was: r")
    other = v("C1", "required", 1, "unknown", "quote not found in the CV, so unknown. r")
    assert ablation.undo_listed(listed).verdict == "met"
    assert ablation.undo_listed(other).verdict == "unknown"
    assert ablation.undo_equivalence(equiv).verdict == "unknown"


def test_rank_by_score_upper_and_core_gate() -> None:
    # A: its core item met, little else. B: more met weight, but a core item (J1 R3) unknown.
    verdicts = [v("A", "required", 1, "met"), v("A", "required", 4, "unknown"), v("A", "preferred", 0, "unknown"),
                v("B", "required", 2, "unknown"), v("B", "required", 4, "met"), v("B", "preferred", 0, "met"),
                v("B", "preferred", 1, "not_met")]
    assert ablation.rank(verdicts, W)["J1"] == ["B", "A"]            # score 4/8 > 3/7
    assert ablation.rank(verdicts, W, "upper")["J1"] == ["A", "B"]    # upper 7/7 > 7/8
    assert ablation.rank(verdicts, W, "core")["J1"] == ["A", "B"]     # only A has its core items met


def test_inversions_count_pairs_against_the_labels() -> None:
    labels = {("a", "J1"): 3, ("b", "J1"): 0, ("c", "J1"): 2}
    inv = ablation.inversions(["b", "a", "c"], labels, "J1")
    assert inv == {"b": 2, "a": 1, "c": 1}
