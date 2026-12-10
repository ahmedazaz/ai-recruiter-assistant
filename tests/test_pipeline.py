"""Phase 12: the submission queue, the worker steps, the notification summary and the HTTP API.

The LLM steps are replaced by fakes; the database is a throwaway schema (conftest.py).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from recruiter import chunks, extract_profiles, llm, match, pipeline, retrieve

CV = Path(__file__).resolve().parents[1] / "data" / "cvs" / "C002.pdf"
KEY = "k" * 32


def add_job(conn: psycopg.Connection, ref: str) -> int:
    job = conn.execute("INSERT INTO jobs (external_ref, title, description) VALUES (%s, %s, 'd') RETURNING id",
                       (ref, f"Job {ref}")).fetchone()[0]
    for i, kind in enumerate(["required", "required", "preferred"]):
        conn.execute("INSERT INTO job_requirements (job_id, ord, kind, category, text) VALUES (%s, %s, %s, 'skill', %s)",
                     (job, i, kind, f"{ref} requirement {i}"))
    return job


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """Profile, chunks and the judge without Ollama. The judge meets the first requirement only."""
    calls = {"profile": 0, "index": 0, "match": 0}

    def profile(conn, doc_id, cand, text, as_of, model):  # type: ignore[no-untyped-def]
        calls["profile"] += 1
        conn.execute("INSERT INTO candidate_profiles (candidate_id, document_id, profile, model, prompt_version) "
                     "VALUES (%s, %s, '{}', 'fake', 'fake')", (cand, doc_id))
        conn.execute("UPDATE documents SET status = 'profiled' WHERE id = %s", (doc_id,))
        return "profiled"

    def index(conn, doc_id, text, offsets, model):  # type: ignore[no-untyped-def]
        calls["index"] += 1
        conn.execute("INSERT INTO cv_chunks (document_id, ord, section, char_start, char_end, text) "
                     "VALUES (%s, 0, 'experience', 0, 10, 'x')", (doc_id,))
        return 1

    def judge(conn, doc_id, text, prof, reqs, vectors, k, model):  # type: ignore[no-untyped-def]
        calls["match"] += 1
        return [match.Result(r, "met", quote="SECRET QUOTE", start=0, end=5, verified=True, section="experience")
                if i == 0 else match.Result(r, "unknown", rationale="no evidence") for i, r in enumerate(reqs)]

    monkeypatch.setattr(extract_profiles, "process", profile)
    monkeypatch.setattr(chunks, "index_document", index)
    monkeypatch.setattr(match, "match_candidate", judge)
    monkeypatch.setattr(retrieve, "query_vector", lambda text, model=None: "[0]")
    return calls


def run_next(conn: psycopg.Connection) -> str:
    sub_id, doc_id, refs, run_id, attempts = pipeline.claim(conn)
    return pipeline.process(conn, sub_id, doc_id, refs, run_id, attempts, model="fake")


def test_jobs_come_from_the_subject_or_default_to_all_open_jobs(migrated: psycopg.Connection) -> None:
    with pytest.raises(pipeline.PipelineError):
        pipeline.resolve_jobs(migrated, "[J1]")
    add_job(migrated, "J1"), add_job(migrated, "J2"), add_job(migrated, "J12")
    assert pipeline.resolve_jobs(migrated, "Application [j2] - CV") == ["J2"]
    assert pipeline.resolve_jobs(migrated, "CV for J12") == ["J12"], "J1 must not match inside J12"
    assert pipeline.resolve_jobs(migrated, "Hello") == ["J1", "J12", "J2"]


def test_submission_is_processed_end_to_end(migrated: psycopg.Connection, tmp_path: Path,
                                            fakes: dict[str, int]) -> None:
    add_job(migrated, "J1"), add_job(migrated, "J2")
    sub = pipeline.submit(migrated, CV.read_bytes(), "Elena_Petrova.pdf", "gmail", "[J2]", root=tmp_path)
    assert (sub.status, sub.job_refs, sub.duplicate) == ("queued", ["J2"], False)
    assert run_next(migrated) == "done" and pipeline.claim(migrated) is None
    assert fakes == {"profile": 1, "index": 1, "match": 1}

    board = pipeline.ranking(migrated, "J2")
    assert board[0]["document_id"] == sub.document_id and board[0]["score"] == pytest.approx(3 / 7, abs=1e-4)
    rep = pipeline.report(migrated, sub.document_id, "J2")
    assert rep["requirements"][0]["quote"] == "SECRET QUOTE" and rep["rank"] == 1

    s = pipeline.summary(migrated, sub.id, "http://api")
    assert s["jobs"][0]["met"] == ["J2 requirement 0"] and s["jobs"][0]["unknown"][1].startswith("(preferred)")
    assert (s["jobs"][0]["rank"], s["jobs"][0]["of"]) == (1, 1)
    text = json.dumps(s, default=str)
    assert "SECRET QUOTE" not in text and "Elena" not in text, "the notification leaves the machine"


def test_stats_counts_statuses_times_and_verdicts(migrated: psycopg.Connection, tmp_path: Path,
                                                  fakes: dict[str, int]) -> None:
    empty = pipeline.stats(migrated)
    assert empty["submissions"]["total"] == 0 and empty["failure_rate"] is None and empty["unknown_share"] is None
    add_job(migrated, "J1")
    pipeline.submit(migrated, CV.read_bytes(), "a.pdf", "gmail", "[J1]", root=tmp_path)
    pipeline.submit(migrated, b"not a cv", "x.txt", "gmail", None, root=tmp_path)   # failed at once
    assert run_next(migrated) == "done"
    s = pipeline.stats(migrated, days=7)
    assert s["submissions"] == {"queued": 0, "processing": 0, "done": 1, "failed": 1, "needs_review": 0,
                                     "total": 2}
    assert s["failure_rate"] == 0.5 and s["notifications_pending"] == 2
    assert s["verdicts"] == {"met": 1, "not_met": 0, "unknown": 2} and s["unknown_share"] == 0.667
    assert s["seconds_to_finish"]["median"] >= 0
    assert "SECRET QUOTE" not in json.dumps(s)


def test_duplicate_cv_reuses_profile_and_chunks(migrated: psycopg.Connection, tmp_path: Path,
                                                fakes: dict[str, int]) -> None:
    add_job(migrated, "J1")
    pipeline.submit(migrated, CV.read_bytes(), "a.pdf", "gmail", None, root=tmp_path)
    run_next(migrated)
    again = pipeline.submit(migrated, CV.read_bytes(), "b.pdf", "gmail", None, root=tmp_path)
    assert again.duplicate and run_next(migrated) == "done"
    assert fakes == {"profile": 1, "index": 1, "match": 2}


def test_llm_down_requeues_then_fails(migrated: psycopg.Connection, tmp_path: Path, fakes: dict[str, int],
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    add_job(migrated, "J1")

    def down(*a: Any, **k: Any) -> Any:
        raise llm.LLMError("Ollama not reachable")
    monkeypatch.setattr(match, "match_candidate", down)
    sub = pipeline.submit(migrated, CV.read_bytes(), "a.pdf", "gmail", None, root=tmp_path)
    assert [run_next(migrated) for _ in range(pipeline.MAX_ATTEMPTS)] == ["queued", "queued", "failed"]
    assert "LLM unavailable" in pipeline.get(migrated, sub.id)["error"]


def test_bad_file_fails_at_once_and_interrupted_work_is_recovered(migrated: psycopg.Connection,
                                                                  tmp_path: Path) -> None:
    add_job(migrated, "J1")
    bad = pipeline.submit(migrated, b"not a cv", "x.txt", "gmail", None, root=tmp_path)
    assert bad.status == "failed" and pipeline.claim(migrated) is None
    good = pipeline.submit(migrated, CV.read_bytes(), "a.pdf", "gmail", None, root=tmp_path)
    pipeline.claim(migrated)                                   # the worker stops here
    assert pipeline.recover(migrated) == 1 and pipeline.claim(migrated)[0] == good.id


def test_notifications_are_sent_once_and_retried_on_failure(migrated: psycopg.Connection, tmp_path: Path,
                                                            monkeypatch: pytest.MonkeyPatch) -> None:
    add_job(migrated, "J1")
    pipeline.submit(migrated, b"not a cv", "x.txt", "gmail", None, root=tmp_path)   # failed = finished
    sent: list[dict[str, Any]] = []

    def broken(url: str, payload: dict[str, Any], secret: str) -> None:
        raise pipeline.PipelineError("webhook not reachable")
    monkeypatch.setattr(pipeline, "notify", broken)
    assert pipeline.notify_pending(migrated, "http://n8n", "http://api", KEY) == 0
    monkeypatch.setattr(pipeline, "notify", lambda url, payload, secret: sent.append(payload))
    assert pipeline.notify_pending(migrated, "http://n8n", "http://api", KEY) == 1
    assert pipeline.notify_pending(migrated, "http://n8n", "http://api", KEY) == 0
    assert sent[0]["status"] == "failed" and sent[0]["jobs"] == []


def test_notify_sends_the_secret_header() -> None:
    seen: dict[str, Any] = {}

    class Hook(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            seen["secret"] = self.headers.get(pipeline.SECRET_HEADER)
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200 if seen["secret"] == KEY else 403)
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/hook"
    try:
        pipeline.notify(url, {"submission_id": 1}, KEY)
        assert seen == {"secret": KEY, "body": {"submission_id": 1}}
        with pytest.raises(pipeline.PipelineError):   # n8n answers 403 to a wrong secret
            pipeline.notify(url, {"submission_id": 1}, "wrong")
    finally:
        server.shutdown()


@pytest.mark.parametrize("secret", ["", "change-me", "short"])
def test_webhook_without_a_strong_secret_is_refused(monkeypatch: pytest.MonkeyPatch, secret: str) -> None:
    monkeypatch.setattr(pipeline.db, "load_env_file", lambda: None)
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "http://n8n:5678/webhook/recruiter-notify")
    monkeypatch.setenv("NOTIFY_WEBHOOK_SECRET", secret)
    with pytest.raises(RuntimeError, match="NOTIFY_WEBHOOK_SECRET"):
        pipeline.settings()
    monkeypatch.setenv("NOTIFY_WEBHOOK_SECRET", KEY)
    assert pipeline.settings()["secret"] == KEY


# --- HTTP API ---------------------------------------------------------------------------------

@pytest.fixture
def client(migrated: psycopg.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("API_KEY", KEY)
    monkeypatch.setenv("WORKER", "0")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    from api.app import main
    main.app.dependency_overrides[main.connection] = lambda: migrated
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()


def test_api_needs_the_key(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/submissions/1").status_code == 401
    assert client.get("/submissions/1", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/submissions/1", headers={"X-API-Key": KEY}).status_code == 404


def test_api_accepts_a_cv_and_reports_status(client: TestClient, migrated: psycopg.Connection) -> None:
    add_job(migrated, "J1")
    h = {"X-API-Key": KEY}
    r = client.post("/cvs", headers=h, files={"file": ("cv.pdf", CV.read_bytes(), "application/pdf")},
                    data={"jobs": "[J1] application", "source": "gmail"})
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["jobs"] == ["J1"]
    assert client.get(f"/submissions/{r.json()['submission_id']}", headers=h).json()["status"] == "queued"
    file = client.get(f"/cvs/{r.json()['document_id']}/file", headers=h)
    assert file.status_code == 200 and file.content == CV.read_bytes()
    assert client.post("/cvs", headers=h, files={"file": ("cv.pdf", b"x")}, data={"source": "ftp"}).status_code == 422
    assert client.get("/jobs/J9/ranking", headers=h).status_code == 404
    assert client.get("/jobs", headers=h).json() == {"J1": "Job J1"}
    assert client.get("/stats").status_code == 401
    assert client.get("/stats?days=0", headers=h).status_code == 422
    assert client.get("/stats", headers=h).json()["submissions"]["queued"] == 1
