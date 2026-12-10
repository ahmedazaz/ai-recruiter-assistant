"""The end-to-end pipeline behind the API (Phase 12): a queue of CV submissions and one worker.

    POST /cvs → submit(): ingest (dedup, extract, redact) → submissions row (queued)
    worker    → claim() → process(): profile → chunks → match each job → done
              → notify(): POST a summary to the n8n webhook (NOTIFY_WEBHOOK_URL)

The submissions table is the queue, so a restart loses nothing: rows left in `processing` go back to
`queued` when the worker starts. If Ollama is down, the submission is queued again (up to
MAX_ATTEMPTS) and never marked failed for that reason alone. Nothing is rejected automatically: the
output is a ranking with evidence for a person to review.

The notification summary goes to an external service (Telegram, through n8n), so it carries no CV
text and no quotes: ids, scores, rank and the job's requirement texts only. The full report with
quotes stays behind the API (report()).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from recruiter import chunks, db, extract_profiles, ingest, llm, match, retrieve

MAX_ATTEMPTS = 3
POLL_S = 5.0
RENOTIFY_S = 60.0
SECRET_HEADER = "X-Webhook-Secret"
FINISHED = ("done", "failed", "needs_review")

log = logging.getLogger("recruiter.pipeline")


class PipelineError(RuntimeError):
    pass


@dataclass(frozen=True)
class Submission:
    id: int
    document_id: int
    status: str
    duplicate: bool
    job_refs: list[str]
    error: str | None = None


# --- submitting -------------------------------------------------------------------------------

def open_jobs(conn: psycopg.Connection) -> dict[str, str]:
    """{ref: title} of open, analysed jobs."""
    return dict(conn.execute(
        "SELECT j.external_ref, j.title FROM jobs j WHERE j.status = 'open' AND j.external_ref IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM job_requirements r WHERE r.job_id = j.id) ORDER BY j.external_ref").fetchall())


def resolve_jobs(conn: psycopg.Connection, text: str | None) -> list[str]:
    """Job refs named in the text (e.g. an email subject "[J2] CV"), or every open job."""
    jobs = open_jobs(conn)
    if not jobs:
        raise PipelineError("no open, analysed job; run: uv run src/recruiter/jobs.py data/jobs")
    named = [ref for ref in jobs if text and re.search(rf"(?<![A-Za-z0-9]){re.escape(ref)}(?![A-Za-z0-9])", text,
                                                       re.IGNORECASE)]
    return named or list(jobs)


def submit(conn: psycopg.Connection, data: bytes, filename: str, source: str, jobs_text: str | None,
           root: Path | None = None) -> Submission:
    """Ingest one file and queue it. Raises ingest.IngestRejected for a file refused before storage."""
    refs = resolve_jobs(conn, jobs_text)
    r = ingest.ingest(conn, data, filename, source, root=root)
    status, error = ("failed", r.error or "extraction failed") if r.status == "failed" else ("queued", None)
    sub_id = conn.execute("INSERT INTO submissions (document_id, job_refs, status, error) VALUES (%s, %s, %s, %s) "
                          "RETURNING id", (r.document_id, refs, status, error)).fetchone()[0]
    log.info("submission %d: document %d%s, jobs %s, %s", sub_id, r.document_id,
             " (duplicate)" if r.duplicate else "", refs, status)
    return Submission(sub_id, r.document_id, status, r.duplicate, refs, error)


def get(conn: psycopg.Connection, sub_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT id, document_id, job_refs, status, error, attempts, match_run_id, created_at, "
                       "updated_at FROM submissions WHERE id = %s", (sub_id,)).fetchone()
    if not row:
        return None
    keys = ("id", "document_id", "job_refs", "status", "error", "attempts", "match_run_id", "created_at",
            "updated_at")
    return dict(zip(keys, row))


# --- processing -------------------------------------------------------------------------------

def recover(conn: psycopg.Connection) -> int:
    """Put submissions left in `processing` by a stopped worker back in the queue."""
    return conn.execute("UPDATE submissions SET status = 'queued', updated_at = now() "
                        "WHERE status = 'processing'").rowcount


def claim(conn: psycopg.Connection) -> tuple[int, int, list[str], int | None, int] | None:
    return conn.execute(
        "UPDATE submissions SET status = 'processing', attempts = attempts + 1, updated_at = now() "
        "WHERE id = (SELECT id FROM submissions WHERE status = 'queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1) "
        "RETURNING id, document_id, job_refs, match_run_id, attempts").fetchone()


def _finish(conn: psycopg.Connection, sub_id: int, status: str, error: str | None = None) -> str:
    conn.execute("UPDATE submissions SET status = %s, error = %s, updated_at = now() WHERE id = %s",
                 (status, error, sub_id))
    return status


def process(conn: psycopg.Connection, sub_id: int, doc_id: int, job_refs: list[str], run_id: int | None,
            attempts: int, model: str | None = None, as_of: dt.date | None = None) -> str:
    """Profile, index and match one submission. Returns its new status (queued when retried)."""
    model = model or llm.model_name()
    as_of = as_of or dt.date.today().replace(day=1)
    try:
        doc = conn.execute("SELECT status, candidate_id, redacted_text, page_offsets, error FROM documents "
                           "WHERE id = %s", (doc_id,)).fetchone()
        if doc is None or doc[0] == "failed":
            return _finish(conn, sub_id, "failed", (doc[4] if doc else None) or "document not available")
        status, cand, text, offsets, _ = doc
        if status == "extracted":
            outcome = extract_profiles.process(conn, doc_id, cand, text, as_of, model)
            if outcome == "needs_review":
                return _finish(conn, sub_id, "needs_review", "name not found during redaction; needs a human check")
            if outcome == "failed":
                err = conn.execute("SELECT error FROM documents WHERE id = %s", (doc_id,)).fetchone()[0]
                return _finish(conn, sub_id, "failed", err or "profile extraction failed")
        if not conn.execute("SELECT 1 FROM cv_chunks WHERE document_id = %s LIMIT 1", (doc_id,)).fetchone():
            chunks.index_document(conn, doc_id, text, offsets, llm.embed_model_name())
        profile = conn.execute("SELECT profile FROM candidate_profiles WHERE document_id = %s "
                               "ORDER BY created_at DESC LIMIT 1", (doc_id,)).fetchone()[0]
        cfg = match.load_config()
        if run_id is None:
            run_id = match.create_run(conn, cfg, model)
            conn.execute("UPDATE submissions SET match_run_id = %s WHERE id = %s", (run_id, sub_id))
        for ref in job_refs:
            job_id, reqs = match.load_requirements(conn, ref)
            if conn.execute("SELECT 1 FROM match_results WHERE run_id = %s AND job_id = %s AND candidate_id = %s",
                            (run_id, job_id, cand)).fetchone():
                continue  # already matched before a restart
            vectors = {r.id: retrieve.query_vector(r.text) for r in reqs}
            results = match.match_candidate(conn, doc_id, text, profile, reqs, vectors, cfg["retrieval"]["k"], model)
            s = match.store(conn, run_id, job_id, cand, results, cfg["weights"])
            log.info("submission %d: %s score %.2f", sub_id, ref, s)
        return _finish(conn, sub_id, "done")
    except llm.LLMError as e:  # Ollama down or slow: try again later, never a candidate failure
        if attempts < MAX_ATTEMPTS:
            log.warning("submission %d: %s; queued again (attempt %d of %d)", sub_id, e, attempts, MAX_ATTEMPTS)
            return _finish(conn, sub_id, "queued")
        return _finish(conn, sub_id, "failed", f"LLM unavailable after {attempts} attempts: {e}")
    except (match.MatchError, PipelineError) as e:
        log.error("submission %d: %s", sub_id, e)
        return _finish(conn, sub_id, "failed", str(e))


# --- reading results --------------------------------------------------------------------------

def ranking(conn: psycopg.Connection, job_ref: str, include_benchmark: bool = False) -> list[dict[str, Any]]:
    """Latest result per candidate for one job, best first (score, then score_upper)."""
    rows = conn.execute(
        "SELECT * FROM (SELECT DISTINCT ON (m.candidate_id) d.id, d.source, d.source_ref, m.score, m.score_upper, "
        "m.n_met, m.n_not_met, m.n_unknown, m.created_at FROM match_results m JOIN jobs j ON j.id = m.job_id "
        "JOIN documents d ON d.candidate_id = m.candidate_id WHERE j.external_ref = %s "
        "AND (%s OR d.source <> 'benchmark') ORDER BY m.candidate_id, m.id DESC) t "
        "ORDER BY score DESC, score_upper DESC, id", (job_ref, include_benchmark)).fetchall()
    keys = ("document_id", "source", "source_ref", "score", "score_upper", "n_met", "n_not_met", "n_unknown",
            "matched_at")
    return [{"rank": i, **dict(zip(keys, r))} for i, r in enumerate(rows, 1)]


def _verdicts(conn: psycopg.Connection, doc_id: int, job_ref: str, run_id: int | None = None) -> list[tuple]:
    """Verdict rows of the latest (or the given run's) result for one document and job."""
    return conn.execute(
        "WITH m AS (SELECT m.id, m.score, m.score_upper FROM match_results m JOIN jobs j ON j.id = m.job_id "
        "JOIN documents d ON d.candidate_id = m.candidate_id WHERE d.id = %s AND j.external_ref = %s "
        "AND (%s::bigint IS NULL OR m.run_id = %s) ORDER BY m.id DESC LIMIT 1) "
        "SELECT m.score, m.score_upper, r.kind, r.category, r.text, v.verdict, v.quote, v.verified, v.rationale, "
        "v.evidence_section FROM m JOIN requirement_verdicts v ON v.match_result_id = m.id "
        "JOIN job_requirements r ON r.id = v.requirement_id ORDER BY r.ord",
        (doc_id, job_ref, run_id, run_id)).fetchall()


def report(conn: psycopg.Connection, doc_id: int, job_ref: str) -> dict[str, Any] | None:
    """The full explanation for a recruiter: every requirement with its verdict, quote and reason."""
    rows = _verdicts(conn, doc_id, job_ref)
    if not rows:
        return None
    benchmark = conn.execute("SELECT source = 'benchmark' FROM documents WHERE id = %s", (doc_id,)).fetchone()[0]
    board = ranking(conn, job_ref, include_benchmark=benchmark)  # the same pool as GET /jobs/{ref}/ranking
    rank = next((r["rank"] for r in board if r["document_id"] == doc_id), None)
    return {"document_id": doc_id, "job": job_ref, "score": rows[0][0], "score_upper": rows[0][1], "rank": rank,
            "requirements": [{"kind": k, "category": c, "requirement": t, "verdict": v, "quote": q, "verified": ok,
                              "reason": why, "section": sec} for _, _, k, c, t, v, q, ok, why, sec in rows]}


def summary(conn: psycopg.Connection, sub_id: int, base_url: str) -> dict[str, Any]:
    """The notification payload. No CV text and no quotes: it leaves the machine (Telegram)."""
    sub = get(conn, sub_id)
    if sub is None:
        raise PipelineError(f"submission {sub_id} not found")
    doc = sub["document_id"]
    out: dict[str, Any] = {"submission_id": sub_id, "status": sub["status"], "document_id": doc,
                           "error": sub["error"], "file_url": f"{base_url}/cvs/{doc}/file", "jobs": []}
    if sub["status"] != "done":
        return out
    titles = open_jobs(conn)
    for ref in sub["job_refs"]:
        rows = _verdicts(conn, doc, ref, sub["match_run_id"])
        if not rows:
            continue
        board = ranking(conn, ref)
        by_verdict: dict[str, list[str]] = {"met": [], "not_met": [], "unknown": []}
        for r in rows:  # (score, score_upper, kind, category, text, verdict, ...)
            kind, text, verdict = r[2], r[4], r[5]
            by_verdict[verdict].append(("" if kind == "required" else "(preferred) ") + text)
        out["jobs"].append({
            "job": ref, "title": titles.get(ref, ref), "score": rows[0][0], "score_upper": rows[0][1],
            "rank": next((r["rank"] for r in board if r["document_id"] == doc), None), "of": len(board),
            **by_verdict, "report_url": f"{base_url}/reports/{doc}?job={ref}"})
    return out


def file_path(conn: psycopg.Connection, doc_id: int) -> Path | None:
    """The stored original, found by its hash (paths stored by other hosts may differ)."""
    row = conn.execute("SELECT sha256, mime_type FROM documents WHERE id = %s", (doc_id,)).fetchone()
    if not row:
        return None
    path = ingest.storage_dir() / row[0][:2] / f"{row[0]}{ingest.EXTENSIONS.get(row[1], '.bin')}"
    return path if path.is_file() else None


def stats(conn: psycopg.Connection, days: int = 30) -> dict[str, Any]:
    """Basic monitoring over the submissions of the last `days` days. Counts and times only, no CV
    content. The time runs from submission to finish, so it includes waiting in the queue."""
    window = "created_at >= now() - make_interval(days => %s)"
    by_status = {s: 0 for s in ("queued", "processing", *FINISHED)}
    by_status.update(dict(conn.execute(f"SELECT status, count(*) FROM submissions WHERE {window} GROUP BY status",
                                       (days,)).fetchall()))
    finished = sum(by_status[s] for s in FINISHED)
    median, p90 = conn.execute(
        "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM updated_at - created_at)), "
        "percentile_cont(0.9) WITHIN GROUP (ORDER BY extract(epoch FROM updated_at - created_at)) "
        f"FROM submissions WHERE status = 'done' AND {window}", (days,)).fetchone()
    verdicts = {v: 0 for v in ("met", "not_met", "unknown")}
    verdicts.update(dict(conn.execute(
        "SELECT v.verdict, count(*) FROM submissions s JOIN documents d ON d.id = s.document_id "
        "JOIN match_results m ON m.run_id = s.match_run_id AND m.candidate_id = d.candidate_id "
        "JOIN requirement_verdicts v ON v.match_result_id = m.id "
        f"WHERE s.status = 'done' AND s.{window} GROUP BY v.verdict", (days,)).fetchall()))
    pending = conn.execute(f"SELECT count(*) FROM submissions WHERE status = ANY(%s) AND notified_at IS NULL "
                           f"AND {window}", (list(FINISHED), days)).fetchone()[0]
    n_verdicts = sum(verdicts.values())
    return {
        "days": days,
        "submissions": {**by_status, "total": sum(by_status.values())},
        "failure_rate": round(by_status["failed"] / finished, 3) if finished else None,
        "seconds_to_finish": {"median": round(median, 1) if median is not None else None,
                              "p90": round(p90, 1) if p90 is not None else None},
        "verdicts": verdicts,
        # A sudden rise in unknown usually means extraction or retrieval broke, not weaker candidates.
        "unknown_share": round(verdicts["unknown"] / n_verdicts, 3) if n_verdicts else None,
        "notifications_pending": pending,
    }


# --- notification and the worker --------------------------------------------------------------

def notify(url: str, payload: dict[str, Any], secret: str, timeout: float = 10.0) -> None:
    """POST the summary to n8n. The secret header lets the n8n Webhook node refuse anyone else."""
    req = urllib.request.Request(url, data=json.dumps(payload, default=str).encode("utf-8"),
                                 headers={"Content-Type": "application/json", SECRET_HEADER: secret},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status >= 300:
                raise PipelineError(f"webhook answered {r.status}")
    except (urllib.error.URLError, OSError) as e:
        raise PipelineError(f"webhook not reachable: {e}") from e


def notify_pending(conn: psycopg.Connection, url: str, base_url: str, secret: str,
                   only: int | None = None) -> int:
    """Send summaries of finished submissions not notified yet. Returns how many were sent."""
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM submissions WHERE status = ANY(%s) AND notified_at IS NULL "
        "AND (%s::bigint IS NULL OR id = %s) ORDER BY id LIMIT 20", (list(FINISHED), only, only))]
    sent = 0
    for sub_id in ids:
        try:
            notify(url, summary(conn, sub_id, base_url), secret)
        except PipelineError as e:
            log.warning("submission %d: notification not sent (%s); will retry", sub_id, e)
            break
        conn.execute("UPDATE submissions SET notified_at = now() WHERE id = %s", (sub_id,))
        sent += 1
    return sent


def settings() -> dict[str, str | None]:
    """Worker settings. A webhook without a strong secret is refused (RuntimeError)."""
    db.load_env_file()
    webhook = os.environ.get("NOTIFY_WEBHOOK_URL") or None
    secret = os.environ.get("NOTIFY_WEBHOOK_SECRET", "")
    if webhook and (len(secret) < 16 or secret == "change-me"):
        raise RuntimeError("NOTIFY_WEBHOOK_SECRET must be set in .env when NOTIFY_WEBHOOK_URL is "
                           "(at least 16 characters; openssl rand -hex 24)")
    return {"webhook": webhook, "secret": secret,
            "base_url": os.environ.get("PUBLIC_API_URL", "http://localhost:8000").rstrip("/")}


def work(stop: threading.Event, poll_s: float = POLL_S) -> None:
    """The worker loop: one submission at a time, until `stop` is set."""
    cfg = settings()
    last_retry = 0.0
    while not stop.is_set():
        try:
            with db.connect() as conn:
                if n := recover(conn):
                    log.info("worker: %d interrupted submission(s) queued again", n)
                while not stop.is_set():
                    job = claim(conn)
                    if job:
                        sub_id, doc_id, refs, run_id, attempts = job
                        status = process(conn, sub_id, doc_id, refs, run_id, attempts)
                        if cfg["webhook"] and status in FINISHED:
                            notify_pending(conn, cfg["webhook"], cfg["base_url"], cfg["secret"], only=sub_id)
                        continue
                    if cfg["webhook"] and time.monotonic() - last_retry > RENOTIFY_S:
                        last_retry = time.monotonic()
                        notify_pending(conn, cfg["webhook"], cfg["base_url"], cfg["secret"])
                    stop.wait(poll_s)
        except (psycopg.Error, RuntimeError) as e:
            log.error("worker: %s; restarting in %.0fs", e, poll_s * 4)
            stop.wait(poll_s * 4)
