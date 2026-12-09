"""HTTP API for n8n and recruiters (Phase 12).

Every endpoint except /health needs the header `X-API-Key` (API_KEY in .env). Processing a CV
takes minutes (profile, then about 50 s per job), so POST /cvs answers 202 at once and a worker
thread in this process works through the queue (src/recruiter/pipeline.py).

    POST /cvs                      file (PDF/DOCX), jobs (optional text, e.g. the email subject "[J2]"),
                                   source (gmail | manual) → 202 {submission_id, document_id, ...}
    GET  /submissions/{id}         processing status
    GET  /jobs                     open, analysed jobs: {ref: title}
    GET  /jobs/{ref}/ranking       latest result per candidate, best first
    GET  /reports/{doc}?job=J2     full explanation: verdicts, quotes, reasons
    GET  /cvs/{doc}/file           the original file
    GET  /stats?days=30            monitoring: counts by status, failure rate, time to finish, verdict mix

Run locally:  uv run uvicorn api.app.main:app --port 8000
"""

from __future__ import annotations

import hmac
import logging
import os
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import psycopg  # noqa: E402
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

from recruiter import db, ingest, pipeline  # noqa: E402
from recruiter.extract import MAX_BYTES  # noqa: E402

log = logging.getLogger("recruiter.api")


def api_key() -> str:
    db.load_env_file()
    key = os.environ.get("API_KEY", "")
    if len(key) < 16 or key == "change-me":
        raise RuntimeError("API_KEY must be set in .env (at least 16 characters; openssl rand -hex 24)")
    return key


def require_key(x_api_key: Annotated[str | None, Header()] = None) -> None:
    if not x_api_key or not hmac.compare_digest(x_api_key.encode(), api_key().encode()):
        raise HTTPException(status_code=401, detail="missing or wrong X-API-Key")


def connection() -> Iterator[psycopg.Connection]:
    try:
        conn = db.connect()
    except (psycopg.OperationalError, RuntimeError) as e:
        log.error("database not reachable: %s", e)
        raise HTTPException(status_code=503, detail="database not reachable") from None
    with conn:
        yield conn


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    api_key()  # refuse to start without a key
    pipeline.settings()  # refuse to start with a webhook but no secret
    stop = threading.Event()
    worker = None
    if os.environ.get("WORKER", "1") != "0":
        worker = threading.Thread(target=pipeline.work, args=(stop,), name="worker", daemon=True)
        worker.start()
    yield
    stop.set()
    if worker:
        worker.join(timeout=10)


app = FastAPI(title="AI Recruiter Assistant", version="0.12.0", lifespan=lifespan)
Conn = Annotated[psycopg.Connection, Depends(connection)]
Auth = [Depends(require_key)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/cvs", status_code=202, dependencies=Auth)
async def submit_cv(conn: Conn, file: Annotated[UploadFile, File()],
                    jobs: Annotated[str | None, Form()] = None,
                    source: Annotated[str, Form()] = "manual") -> dict[str, Any]:
    if source not in ("gmail", "manual"):
        raise HTTPException(status_code=422, detail="source must be gmail or manual")
    data = await file.read(MAX_BYTES + 1)
    try:
        sub = pipeline.submit(conn, data, file.filename or "upload", source, jobs)
    except ingest.IngestRejected as e:
        raise HTTPException(status_code=413, detail=str(e)) from None
    except pipeline.PipelineError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return {"submission_id": sub.id, "document_id": sub.document_id, "status": sub.status,
            "duplicate": sub.duplicate, "jobs": sub.job_refs, "error": sub.error}


@app.get("/submissions/{sub_id}", dependencies=Auth)
def submission(conn: Conn, sub_id: int) -> dict[str, Any]:
    sub = pipeline.get(conn, sub_id)
    if sub is None:
        raise HTTPException(status_code=404, detail="submission not found")
    return sub


@app.get("/jobs", dependencies=Auth)
def jobs(conn: Conn) -> dict[str, str]:
    return pipeline.open_jobs(conn)


@app.get("/jobs/{ref}/ranking", dependencies=Auth)
def job_ranking(conn: Conn, ref: str, include_benchmark: bool = False) -> dict[str, Any]:
    if ref not in pipeline.open_jobs(conn):
        raise HTTPException(status_code=404, detail="no open, analysed job with this ref")
    return {"job": ref, "candidates": pipeline.ranking(conn, ref, include_benchmark)}


@app.get("/stats", dependencies=Auth)
def monitoring(conn: Conn, days: Annotated[int, Query(ge=1, le=365)] = 30) -> dict[str, Any]:
    return pipeline.stats(conn, days)


@app.get("/reports/{doc_id}", dependencies=Auth)
def candidate_report(conn: Conn, doc_id: int, job: Annotated[str, Query()]) -> dict[str, Any]:
    rep = pipeline.report(conn, doc_id, job)
    if rep is None:
        raise HTTPException(status_code=404, detail="no match result for this document and job")
    return rep


@app.get("/cvs/{doc_id}/file", dependencies=Auth)
def cv_file(conn: Conn, doc_id: int) -> FileResponse:
    path = pipeline.file_path(conn, doc_id)
    if path is None:
        raise HTTPException(status_code=404, detail="file not found")
    return FileResponse(path, filename=f"cv-{doc_id}{path.suffix}")  # never the original (personal) name
