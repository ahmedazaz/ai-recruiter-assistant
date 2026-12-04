"""Extract candidate profiles for ingested documents and store them (Phase 7).

Takes documents with status `extracted` (or also `profiled` with --reprocess), runs the LLM
extraction, stores a row in candidate_profiles and sets the document to `profiled`. A document whose
model output stays invalid after the retry is set to `failed` with the reason. If Ollama is down,
the run stops and no document is marked failed.

A document without a [NAME] placeholder had no name found during redaction (ADR 0004). It is not
sent to the LLM and waits for a human check.

Usage:
    uv run src/recruiter/extract_profiles.py --as-of 2026-11              # all pending documents
    uv run src/recruiter/extract_profiles.py --refs C001 C002 --as-of 2026-11
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg

from recruiter import db, llm
from recruiter.profile import PROMPT_VERSION, ProfileError, extract_profile

log = logging.getLogger("recruiter.extract_profiles")


def pending(conn: psycopg.Connection, refs: list[str] | None, reprocess: bool) -> list[tuple[int, int, str]]:
    statuses = ["extracted", "profiled"] if reprocess else ["extracted"]
    sql = ("SELECT id, candidate_id, redacted_text FROM documents WHERE status = ANY(%s) "
           "AND candidate_id IS NOT NULL")
    params: list[object] = [statuses]
    if refs:
        sql += " AND source_ref = ANY(%s)"
        params.append(refs)
    return conn.execute(sql + " ORDER BY id", params).fetchall()


def process(conn: psycopg.Connection, doc_id: int, candidate_id: int, text: str, as_of: dt.date,
            model: str) -> str:
    """Extract and store one profile. Returns profiled | failed | needs_review."""
    if "[NAME]" not in text:
        log.warning("document %d: name was not found during redaction; skipped, needs a human check", doc_id)
        return "needs_review"
    try:
        result = extract_profile(text, as_of, model=model)
    except ProfileError as e:
        with conn.transaction():
            conn.execute("UPDATE documents SET status = 'failed', error = %s, updated_at = now() WHERE id = %s",
                         (f"profile extraction: {e}", doc_id))
        log.error("document %d: %s", doc_id, e)
        return "failed"
    with conn.transaction():
        conn.execute("INSERT INTO candidate_profiles (candidate_id, document_id, profile, model, prompt_version) "
                     "VALUES (%s, %s, %s, %s, %s)",
                     (candidate_id, doc_id, json.dumps(result.profile), model, PROMPT_VERSION))
        conn.execute("UPDATE documents SET status = 'profiled', error = NULL, updated_at = now() WHERE id = %s",
                     (doc_id,))
    log.info("document %d: profiled in %.1fs (retries %d, kept %s, dropped %s)", doc_id, result.seconds,
             result.retries, dict(result.kept), dict(result.dropped))
    return "profiled"


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Extract candidate profiles with the local LLM.")
    p.add_argument("--refs", nargs="*", help="only these source refs (e.g. C001)")
    p.add_argument("--as-of", default=dt.date.today().strftime("%Y-%m"),
                   help='month that "Present" means, YYYY-MM (benchmark: 2026-11)')
    p.add_argument("--model", default=None, help="Ollama model (default: LLM_MODEL from .env)")
    p.add_argument("--reprocess", action="store_true", help="also re-extract profiled documents")
    args = p.parse_args(argv)
    as_of = dt.datetime.strptime(args.as_of, "%Y-%m").date()
    model = args.model or llm.model_name()

    totals = {"profiled": 0, "failed": 0, "needs_review": 0}
    try:
        with db.connect() as conn:
            docs = pending(conn, args.refs, args.reprocess)
            log.info("%d document(s) to process with %s (%s)", len(docs), model, PROMPT_VERSION)
            for doc_id, candidate_id, text in docs:
                totals[process(conn, doc_id, candidate_id, text, as_of, model)] += 1
    except llm.LLMError as e:
        log.error("❌ stopped: %s", e)
        return 1
    except (RuntimeError, psycopg.Error) as e:
        log.error("❌ %s", e)
        return 1
    log.info("done: %s", totals)
    return 1 if totals["failed"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
