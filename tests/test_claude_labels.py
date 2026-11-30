"""Tests for eval/claude_labels.py. Quotes are cut from the real CV text at run time."""

from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import claude_labels as cl  # noqa: E402
import label_tool  # noqa: E402

CV = "C043"


@pytest.fixture(scope="module")
def cv_text() -> str:
    manifest = label_tool.load_manifest()
    return cl.norm(cl.extract(label_tool.DATA / manifest[CV]["file"])[0])


def n_req(job_id: str) -> int:
    return len(label_tool.job_checklist(job_id)["required"])


def all_unknown(job_id: str, label: int | None = 0) -> dict[str, Any]:
    pair: dict[str, Any] = {"required": {f"R{i + 1}": {"verdict": "unknown"} for i in range(n_req(job_id))}}
    if label is not None:
        pair["label"] = label
    return pair


def all_met(job_id: str, quote: str) -> dict[str, Any]:
    return {"required": {f"R{i + 1}": {"verdict": "met", "quote": quote} for i in range(n_req(job_id))},
            "preferred": {"P1": {"verdict": "met", "quote": quote}, "P2": {"verdict": "met", "quote": [quote]}}}


def test_rubric_decides_the_label(cv_text: str) -> None:
    quote = cv_text[40:80]
    row = cl.label_pair(CV, "J1", all_met("J1", quote), cv_text)
    assert row["label"] == "3" and row["checks"] == "R=11111111;P=11000"

    row = cl.label_pair(CV, "J1", all_unknown("J1", label=0), cv_text)
    assert row["label"] == "0" and row["checks"] == "R=00000000;P=00000" and row["reviewer"] == "claude"


def test_quote_must_be_in_the_cv(cv_text: str) -> None:
    pair = all_met("J2", cv_text[40:80])
    pair["required"]["R3"]["quote"] = "Built a quantum compiler in COBOL"
    with pytest.raises(cl.VerdictError, match="R3: quote #1 is not in the CV text"):
        cl.label_pair(CV, "J2", pair, cv_text)


@pytest.mark.parametrize("edit, message", [
    (lambda p: p["required"].pop("R2"), "exactly R1-R"),
    (lambda p: p["required"]["R1"].update(verdict="maybe"), "verdict must be one of"),
    (lambda p: p["required"]["R1"].update(verdict="met"), "needs a quote"),
    (lambda p: p.pop("label"), "give a label"),
    (lambda p: p.update(label=3), "needs a note"),
    (lambda p: p.update(preferred={"P9": {"verdict": "met", "quote": "x"}}), "unknown preferred"),
])
def test_invalid_verdicts_are_rejected(cv_text: str, edit: Any, message: str) -> None:
    pair = all_unknown("J3")
    edit(pair)
    with pytest.raises(cl.VerdictError, match=message):
        cl.label_pair(CV, "J3", pair, cv_text)


def test_label_outside_rubric_is_allowed_with_a_note(cv_text: str) -> None:
    pair = {**all_unknown("J3", label=2), "note": "within 1 year of the minimum (§3.4)"}
    assert cl.label_pair(CV, "J3", pair, cv_text)["label"] == "2"


def test_main_writes_csv_only_for_a_full_valid_run(tmp_path: Path, cv_text: str) -> None:
    verdicts, out = tmp_path / "claude", tmp_path / "labels_claude.csv"
    verdicts.mkdir()
    doc = {"cv_id": CV, **{j: all_unknown(j) for j in label_tool.JOB_IDS}}
    (verdicts / f"{CV}.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")

    assert cl.main([CV], verdicts, out) == 0 and not out.exists(), "partial check must not write"
    assert cl.main([], verdicts, out) == 0
    with out.open() as f:
        rows = list(csv.DictReader(f))
    assert [(r["cv_id"], r["job_id"], r["label"]) for r in rows] == [(CV, "J1", "0"), (CV, "J2", "0"), (CV, "J3", "0")]

    doc["J2"]["required"]["R1"] = {"verdict": "met", "quote": "not in this CV at all xyz"}
    (verdicts / f"{CV}.yaml").write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    assert cl.main([], verdicts, out) == 1
