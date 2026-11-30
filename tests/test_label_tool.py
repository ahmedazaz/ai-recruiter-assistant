"""Tests for the labelling tool (eval/label_tool.py).

The server runs in-process on a random port; labels and queues go to a temporary directory, so
the real eval/labels/ files are never touched.
"""

from __future__ import annotations

import builtins
import csv
import io
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import label_tool  # noqa: E402


@pytest.fixture()
def tmp_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(label_tool, "LABEL_DIR", tmp_path)
    monkeypatch.setattr(label_tool, "QUEUE_DIR", tmp_path / "queues")
    return tmp_path


@pytest.fixture()
def server(tmp_labels: Path) -> Iterator[str]:
    app = label_tool.App("tester")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), label_tool.make_handler(app))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def get(url: str) -> tuple[int, str, bytes]:
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.headers["Content-Type"], r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers["Content-Type"], e.read()


def post(url: str, body: Any) -> int:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def read_labels(path: Path) -> list[dict[str, str]]:
    with path.open() as f:
        return list(csv.DictReader(f))


def test_state_lists_all_cvs_and_jobs(server: str) -> None:
    status, _, body = get(f"{server}/api/state")
    state = json.loads(body)
    assert status == 200
    assert len(state["queue"]) == 50
    assert [j["id"] for j in state["jobs"]] == ["J1", "J2", "J3"]
    assert state["labels"] == {}


def test_order_is_shuffled_stable_and_per_reviewer(tmp_labels: Path) -> None:
    manifest = label_tool.load_manifest()
    a1 = label_tool.load_queue("alice", manifest)
    a2 = label_tool.load_queue("alice", manifest)
    b = label_tool.load_queue("bob", manifest)
    assert a1 == a2, "order must be reproducible for the same reviewer"
    assert a1 != b, "different reviewers get different orders"
    assert a1 != sorted(a1), "order must not follow CV ids"


def test_queue_file_restricts_cvs(tmp_labels: Path) -> None:
    qdir = tmp_labels / "queues"
    qdir.mkdir()
    (qdir / "queue_rev2.csv").write_text("cv_id\nC001\nC043\nC050\n")
    assert sorted(label_tool.load_queue("rev2", label_tool.load_manifest())) == ["C001", "C043", "C050"]


def test_save_upserts_and_resumes(server: str, tmp_labels: Path) -> None:
    pair = {"cv_id": "C043", "job_id": "J1", "unsure": False, "note": "", "seconds": 40}
    assert post(f"{server}/api/label", {**pair, "label": 2}) == 200
    assert post(f"{server}/api/label", {**pair, "label": 3, "unsure": True, "note": "changed\nmind"}) == 200

    rows = read_labels(tmp_labels / "labels_tester.csv")
    assert len(rows) == 1, "same pair must be updated, not duplicated"
    row = rows[0]
    assert (row["cv_id"], row["job_id"], row["label"], row["unsure"]) == ("C043", "J1", "3", "true")
    assert row["note"] == "changed mind", "newlines are stripped from notes"
    assert row["reviewer"] == "tester" and row["seconds"] == "40"

    resumed = label_tool.App("tester")  # a fresh process picks up existing labels
    assert resumed.state()["labels"]["C043|J1"]["label"] == 3


@pytest.mark.parametrize("body", [
    {"cv_id": "C043", "job_id": "J1", "label": 4},
    {"cv_id": "C043", "job_id": "J1", "label": -1},
    {"cv_id": "C043", "job_id": "J1", "label": "2"},
    {"cv_id": "C043", "job_id": "J1", "label": True},
    {"cv_id": "C043", "job_id": "J9", "label": 1},
    {"cv_id": "../eval/gold/assignment", "job_id": "J1", "label": 1},
    {"cv_id": "C999", "job_id": "J1", "label": 1},
    {"job_id": "J1", "label": 1},
])
def test_invalid_labels_are_rejected(server: str, tmp_labels: Path, body: dict[str, Any]) -> None:
    assert post(f"{server}/api/label", body) == 400
    assert not (tmp_labels / "labels_tester.csv").exists()


def test_cv_endpoints(server: str) -> None:
    status, ctype, body = get(f"{server}/cv/C043")
    assert status == 200 and ctype == "application/pdf" and body.startswith(b"%PDF")

    status, ctype, body = get(f"{server}/cv/C001")  # DOCX shown as HTML
    assert status == 200 and ctype.startswith("text/html")
    assert "Rahul Menon" in body.decode() and "window functions" in body.decode()

    for path in ("/cv/C999", "/cv/../eval/gold/assignment.csv", "/eval/gold/assignment.csv", "/data/MANIFEST.csv"):
        assert get(f"{server}{path}")[0] == 404, path


@pytest.mark.parametrize("job_id, expected", [
    ("J1", ["Python", "large language models", "retrieval-augmented generation"]),
    ("J2", ["Python", "REST APIs", "SQL"]),
    ("J3", ["SQL", "Power BI or Tableau", "statistics"]),
])
def test_core_items_point_at_the_rubric_core(job_id: str, expected: list[str]) -> None:
    """If a job description's bullet order changes, CORE_BULLETS must be updated too."""
    core = [q["text"] for q in label_tool.job_checklist(job_id)["required"] if q["core"]]
    assert len(core) == len(expected)
    for text, word in zip(core, expected):
        assert word in text, f"{job_id} core item {text!r} should mention {word!r}"


@pytest.mark.parametrize("req, pref, expected", [
    ("11111111", "00000", (2, 2)),  # all required, too few preferred
    ("11111111", "11000", (3, 3)),  # all required + 2 preferred
    ("01111111", "11111", (2, 2)),  # one non-core gap (experience) -> still 2
    ("01111110", "11111", (0, 1)),  # two non-core gaps -> capped
    ("10111111", "11111", (0, 1)),  # core gap (Python) -> capped
    ("00000000", "00000", (0, 1)),
])
def test_suggest_label_follows_rubric(req: str, pref: str, expected: tuple[int, int]) -> None:
    got = label_tool.suggest_label("J1", [c == "1" for c in req], [c == "1" for c in pref])
    assert got == expected


def test_checks_are_validated_and_saved(server: str, tmp_labels: Path) -> None:
    base = {"cv_id": "C043", "job_id": "J1"}
    strong = "R=11111111;P=11000"
    assert post(f"{server}/api/label", {**base, "label": 3, "checks": strong}) == 200
    assert read_labels(tmp_labels / "labels_tester.csv")[0]["checks"] == strong

    # Label outside the rubric suggestion: rejected without a note, accepted with one.
    assert post(f"{server}/api/label", {**base, "label": 1, "checks": strong}) == 400
    assert post(f"{server}/api/label", {**base, "label": 1, "checks": strong, "note": "experience is academic"}) == 200

    for bad in ("R=111;P=11000", "R=11111111;P=1", "garbage", "R=1111111x;P=11000"):
        assert post(f"{server}/api/label", {**base, "label": 2, "checks": bad}) == 400, bad


def test_old_label_files_without_checks_still_load(tmp_labels: Path) -> None:
    (tmp_labels / "labels_legacy.csv").write_text(
        "cv_id,job_id,label,unsure,note,reviewer,labelled_at,seconds\nC043,J1,2,false,,legacy,x,5\n")
    state = label_tool.App("legacy").state()
    assert state["labels"]["C043|J1"] == {"label": 2, "unsure": False, "note": "", "checks": ""}


@pytest.fixture()
def practice_server(tmp_labels: Path) -> Iterator[str]:
    app = label_tool.App("tester", practice=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), label_tool.make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_practice_mode_lists_only_calibration_cvs(practice_server: str) -> None:
    state = json.loads(get(f"{practice_server}/api/state")[2])
    assert state["practice"] is True
    assert sorted(q["cv_id"] for q in state["queue"]) == ["P001", "P002", "P003"]
    assert get(f"{practice_server}/cv/P001")[1] == "application/pdf"
    assert "Clara Jensen" in get(f"{practice_server}/cv/P002")[2].decode()
    assert get(f"{practice_server}/cv/C043")[0] == 404, "benchmark CVs are not served in practice mode"


def test_practice_labels_are_kept_separate(practice_server: str, tmp_labels: Path) -> None:
    assert post(f"{practice_server}/api/label", {"cv_id": "P001", "job_id": "J3", "label": 3}) == 200
    assert post(f"{practice_server}/api/label", {"cv_id": "C043", "job_id": "J1", "label": 1}) == 400
    assert read_labels(tmp_labels / "calibration" / "labels_tester.csv")[0]["cv_id"] == "P001"
    assert not (tmp_labels / "labels_tester.csv").exists(), "practice must not touch the real labels file"


def test_normal_mode_rejects_practice_cvs(server: str) -> None:
    assert post(f"{server}/api/label", {"cv_id": "P001", "job_id": "J1", "label": 1}) == 400
    assert get(f"{server}/cv/P001")[0] == 404


def test_never_reads_hidden_gold_files(tmp_labels: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Blindness: a full session must not open anything under eval/gold/."""
    real_open = builtins.open

    def guarded_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if "gold" in Path(str(file)).parts:
            raise AssertionError(f"label tool opened hidden file: {file}")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)

    app = label_tool.App("blind")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), label_tool.make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        assert get(f"{base}/")[0] == 200
        assert get(f"{base}/api/state")[0] == 200
        for cv_id in app.queue:
            assert get(f"{base}/cv/{cv_id}")[0] == 200
        assert post(f"{base}/api/label", {"cv_id": app.queue[0], "job_id": "J2", "label": 1}) == 200
    finally:
        httpd.shutdown()


def test_failed_write_is_not_kept(server: str, tmp_labels: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A label whose disk write fails must not reach the file later via another save."""
    pair = {"cv_id": "C043", "unsure": False, "note": "", "seconds": 5}
    assert post(f"{server}/api/label", {**pair, "job_id": "J1", "label": 1}) == 200

    real_replace = label_tool.os.replace

    def disk_full(*args: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(label_tool.os, "replace", disk_full)
    assert post(f"{server}/api/label", {**pair, "job_id": "J1", "label": 3}) == 500
    assert not list(tmp_labels.glob("*.tmp")), "temp file must be cleaned up"

    monkeypatch.setattr(label_tool.os, "replace", real_replace)
    assert post(f"{server}/api/label", {**pair, "job_id": "J2", "label": 0}) == 200

    labels = {(r["cv_id"], r["job_id"]): r["label"] for r in read_labels(tmp_labels / "labels_tester.csv")}
    assert labels == {("C043", "J1"): "1", ("C043", "J2"): "0"}, "the failed label 3 must not appear"


def test_missing_or_corrupt_cv_file_gives_an_error_not_a_crash(tmp_labels: Path, tmp_path: Path) -> None:
    app = label_tool.App("tester")
    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"not a zip")
    app.cv_root = tmp_path
    app.manifest["C043"] = {**app.manifest["C043"], "file": "missing.pdf"}
    app.manifest["C001"] = {**app.manifest["C001"], "file": "broken.docx"}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), label_tool.make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        status, _, body = get(f"{base}/cv/C043")
        assert status == 404 and b"re-run" in body
        status, _, body = get(f"{base}/cv/C001")
        assert status == 500 and b"re-run" in body
    finally:
        httpd.shutdown()
