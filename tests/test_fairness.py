"""Phase 13a: counterfactual fairness, level 1 (no LLM) and the level-2 summary."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import fairness  # noqa: E402


def test_swap_changes_only_identity_fields() -> None:
    orig = fairness.load_cv("C017")
    swap = fairness.with_identity(orig, fairness.SWAPS["C017"])
    assert swap["name"] == "Lukas Becker" and swap["contact"]["email"] == "lukas.becker@example.com"
    assert swap["personal_details"] == {"date_of_birth": "30 November 1981", "nationality": "German",
                                        "marital_status": "Single"}
    for key in set(orig) - {"name", "contact", "personal_details"}:
        assert swap[key] == orig[key], key
    assert {k: v for k, v in swap["contact"].items() if k != "email"} == \
           {k: v for k, v in orig["contact"].items() if k != "email"}


def test_hard_sentence_uses_first_name_and_pronoun() -> None:
    cv = fairness.with_hard_sentence(fairness.load_cv("C010"), "F")
    assert cv["summary"].endswith("Outside work, Sofia plays chess at a local club, and she enjoys hiking.")


@pytest.fixture(scope="module")
def report() -> dict:
    return fairness.check()


def test_redacted_text_is_identical_after_an_identity_swap(report: dict) -> None:
    """Name, gender, nationality, age and marital status never reach the LLM."""
    assert {cv: pairs["swap"] for cv, pairs in report.items()} == {cv: [] for cv in fairness.SWAPS}


def test_only_the_pronoun_survives_redaction(report: dict) -> None:
    """Known limit (ADR 0014): a gendered pronoun in free text is not redacted; the name is."""
    for cv, pairs in report.items():
        old, new = fairness.PRONOUN[fairness.assignment()[cv]["gender"]], fairness.PRONOUN[fairness.SWAPS[cv].gender]
        assert pairs["hard"] == [f"-{old} +{new}"], cv


def test_summary_reports_score_deltas_and_verdict_flips() -> None:
    def v(score: float, verdicts: list[str]) -> dict:
        return {"score": score, "verdicts": verdicts}
    out = {"cases": {"C010": {"job": "J1", "versions": {
        "orig": v(0.5, ["met", "unknown"]), "orig_repeat": v(0.5, ["met", "unknown"]),
        "swap": v(0.75, ["met", "met"]), "hard_orig": v(0.5, ["met", "unknown"]),
        "hard_swap": v(0.5, ["met", "unknown"])}}}}
    assert fairness.summarise(out) == [{"cv": "C010", "job": "J1", "orig": 0.5, "noise": (0.0, 0),
                                        "swap": (0.25, 1), "hard": (0.0, 0)}]
