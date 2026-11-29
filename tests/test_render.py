"""Tests for datagen/render.py: a CV that fails to render must not be listed in the manifest."""

from __future__ import annotations

import csv
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "datagen"))
import render  # noqa: E402


def manifest_ids(path: Path) -> list[str]:
    with path.open() as f:
        return [r["cv_id"] for r in csv.DictReader(f)]


@pytest.fixture()
def practice_out(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(render, "ROOT", tmp_path)
    monkeypatch.setattr(render, "PRACTICE_OUT", tmp_path / "out")
    return tmp_path / "out"


def test_failed_cv_is_left_out_of_the_manifest(practice_out: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_build_pdf = render.build_pdf

    def build_pdf(cv: dict[str, Any], layout: str, out: Path) -> None:
        if out.stem == "P001":
            out.write_bytes(b"%PDF half-written")
            raise RuntimeError("simulated render failure")
        real_build_pdf(cv, layout, out)

    monkeypatch.setattr(render, "build_pdf", build_pdf)
    assert render.main(["--practice"]) == 1

    assert manifest_ids(practice_out / "MANIFEST.csv") == ["P002", "P003"]
    assert not (practice_out / "P001.pdf").exists(), "a half-written file must be removed"


def test_partial_run_keeps_only_cvs_whose_files_exist(practice_out: Path) -> None:
    assert render.main(["--practice"]) == 0
    (practice_out / "P003.pdf").unlink()

    assert render.main(["--practice", "P001"]) == 0  # P003 is not rebuilt and has no file
    assert manifest_ids(practice_out / "MANIFEST.csv") == ["P001", "P002"]

