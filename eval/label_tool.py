"""Local labelling tool for the benchmark (Phase 3).

Serves a small web page on 127.0.0.1 that shows one CV next to the three job descriptions and
records a 0-3 label per (CV, job) pair, following eval/labels/RUBRIC.md.

Blind by design: this tool reads only data/ and eval/labels/. It never opens eval/gold/.

Every click is saved immediately to eval/labels/labels_<reviewer>.csv (upsert by pair), so the
reviewer can close the browser and resume later. The CV order is shuffled per reviewer.

Usage:
    uv run eval/label_tool.py --reviewer primary
    uv run eval/label_tool.py --reviewer reviewer2      # uses eval/labels/queues/queue_reviewer2.csv
    uv run eval/label_tool.py --reviewer primary --practice   # 3 calibration CVs, not counted
Then open http://127.0.0.1:8765
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import logging
import os
import random
import re
import tempfile
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
JOBS_DIR = DATA / "jobs"
LABEL_DIR = ROOT / "eval" / "labels"
QUEUE_DIR = LABEL_DIR / "queues"
CALIBRATION_DIR = LABEL_DIR / "calibration"  # practice CVs (P001-P003), never part of the benchmark
PAGE = Path(__file__).with_name("label_tool.html")

JOB_IDS = ("J1", "J2", "J3")
FIELDS = ["cv_id", "job_id", "label", "unsure", "note", "reviewer", "labelled_at", "seconds", "checks"]

# Core items per job (RUBRIC.md quick reference), as 0-based positions in the job description's
# "## Requirements" bullet list. tests/test_label_tool.py pins these to the expected wording.
CORE_BULLETS = {"J1": (1, 2, 3), "J2": (1, 2, 3), "J3": (1, 2, 4)}
CHECKS = re.compile(r"^R=([01]+);P=([01]*)$")
CV_ID = re.compile(r"^[CP]\d{3}$")
REVIEWER = re.compile(r"^[a-z0-9_]{1,32}$")
MAX_NOTE = 500

log = logging.getLogger("label_tool")


# ---------------------------------------------------------------- data access

def load_manifest(cv_root: Path | None = None) -> dict[str, dict[str, str]]:
    with ((cv_root or DATA) / "MANIFEST.csv").open() as f:
        return {r["cv_id"]: r for r in csv.DictReader(f)}


def load_queue(reviewer: str, manifest: dict[str, dict[str, str]], use_queue_file: bool = True) -> list[str]:
    """CV ids for this reviewer, in a stable per-reviewer shuffled order."""
    queue_file = QUEUE_DIR / f"queue_{reviewer}.csv"
    if use_queue_file and queue_file.exists():
        with queue_file.open() as f:
            ids = [r["cv_id"] for r in csv.DictReader(f)]
        unknown = [i for i in ids if i not in manifest]
        if unknown:
            raise ValueError(f"queue has unknown CVs: {unknown}")
    else:
        ids = sorted(manifest)
    random.Random(f"order-{reviewer}").shuffle(ids)
    return ids


def job_html(job_id: str) -> tuple[str, str]:
    """Render our small Markdown subset (headings, bullets, **bold**) to HTML. Returns (title, html)."""
    path = next(JOBS_DIR.glob(f"{job_id}_*.md"))
    out: list[str] = []
    title = job_id
    in_list = False
    para: list[str] = []  # consecutive plain lines form one paragraph (Markdown soft wraps)

    def flush() -> None:
        if para:
            out.append(f"<p>{' '.join(para)}</p>")
            para.clear()

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(raw.strip()))
        if line.startswith("- "):
            flush()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{line[2:]}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if line.startswith("# "):
            flush()
            title = line[2:]
            out.append(f"<h2>{line[2:]}</h2>")
        elif line.startswith("## "):
            flush()
            out.append(f"<h3>{line[3:]}</h3>")
        elif re.match(r"<b>[^<]+:</b>", line):
            flush()  # "**Company:** ..." metadata lines stay on their own line
            out.append(f"<p>{line}</p>")
        elif line:
            para.append(line)
        else:
            flush()
    flush()
    if in_list:
        out.append("</ul>")
    return title, "\n".join(out)


def job_checklist(job_id: str) -> dict[str, list[Any]]:
    """Required and preferred items for the checklist, read from the job description bullets."""
    path = next(JOBS_DIR.glob(f"{job_id}_*.md"))
    sections: dict[str, list[str]] = {}
    current = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
        elif line.startswith("- ") and current in ("Requirements", "Nice to have"):
            sections.setdefault(current, []).append(line[2:].strip())
    required = sections.get("Requirements", [])
    core = set(CORE_BULLETS[job_id])
    if max(core) >= len(required):
        raise ValueError(f"{job_id}: core positions {sorted(core)} exceed {len(required)} requirements")
    return {"required": [{"text": t, "core": i in core} for i, t in enumerate(required)],
            "preferred": sections.get("Nice to have", [])}


def suggest_label(job_id: str, required_met: list[bool], preferred_met: list[bool]) -> tuple[int, int]:
    """The mechanical part of RUBRIC.md §1. Returns the allowed (min, max) label.

    Any core item missing, or 2+ required items missing -> 0 or 1 (reviewer judges relevance).
    All required met and >= 2 preferred met -> 3. Otherwise -> 2.
    """
    core = CORE_BULLETS[job_id]
    missing = [i for i, met in enumerate(required_met) if not met]
    if any(i in core for i in missing) or len(missing) >= 2:
        return (0, 1)
    if not missing and sum(preferred_met) >= 2:
        return (3, 3)
    return (2, 2)


def docx_html(path: Path) -> str:
    """Readable HTML view of a DOCX (browsers cannot display DOCX natively)."""
    doc = Document(str(path))

    def para(p: Paragraph) -> str:
        text = html.escape(p.text)
        if not text.strip():
            return ""
        if p.style is not None and p.style.name.startswith("List"):
            return f"<li>{text}</li>"
        if p.runs and all(r.bold for r in p.runs if r.text.strip()):
            return f"<p><b>{text}</b></p>"
        return f"<p>{text}</p>"

    parts: list[str] = []
    for child in doc.element.body.iterchildren():
        if child.tag.endswith("}p"):
            parts.append(para(Paragraph(child, doc)))
        elif child.tag.endswith("}tbl"):
            rows = []
            for row in Table(child, doc).rows:
                cells = "".join("<td>" + "".join(para(p) for p in cell.paragraphs) + "</td>" for cell in row.cells)
                rows.append(f"<tr>{cells}</tr>")
            parts.append("<table>" + "".join(rows) + "</table>")
    body = "\n".join(parts).replace("</li>\n<li>", "</li><li>")
    return ("<!doctype html><meta charset='utf-8'><style>body{font:14px/1.45 Arial,sans-serif;margin:24px;"
            "color:#222}td{vertical-align:top;padding:6px 10px;border-bottom:1px solid #ddd}"
            "li{margin:2px 0}</style>" + body)


class LabelStore:
    """CSV-backed labels, upserted by (cv_id, job_id) and written atomically."""

    def __init__(self, reviewer: str, label_dir: Path | None = None) -> None:
        self.reviewer = reviewer
        self.label_dir = label_dir or LABEL_DIR  # resolved at call time so tests can redirect it
        self.path = self.label_dir / f"labels_{reviewer}.csv"
        self.lock = threading.Lock()
        self.rows: dict[tuple[str, str], dict[str, str]] = {}
        if self.path.exists():
            with self.path.open() as f:
                for r in csv.DictReader(f):
                    r.setdefault("checks", "")  # files written before the checklist existed
                    r["checks"] = r["checks"] or ""
                    self.rows[(r["cv_id"], r["job_id"])] = r

    def save(self, cv_id: str, job_id: str, label: int, unsure: bool, note: str, seconds: int,
             checks: str = "") -> None:
        with self.lock:
            # Build the new state, write it, and only then keep it in memory. If the write fails,
            # memory still matches the file, so a label reported as "not saved" never resurfaces.
            rows = {**self.rows, (cv_id, job_id): {
                "cv_id": cv_id, "job_id": job_id, "label": str(label), "unsure": str(unsure).lower(),
                "note": note, "reviewer": self.reviewer,
                "labelled_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "seconds": str(seconds), "checks": checks,
            }}
            self.label_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=self.label_dir, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=FIELDS)
                    w.writeheader()
                    w.writerows(rows[k] for k in sorted(rows))
                os.replace(tmp, self.path)  # atomic: a crash never leaves a half-written file
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
            self.rows = rows


# ---------------------------------------------------------------- HTTP

class App:
    def __init__(self, reviewer: str, practice: bool = False) -> None:
        self.reviewer = reviewer
        self.practice = practice
        # Practice mode reads the calibration CVs and writes to a separate labels file there.
        self.cv_root = CALIBRATION_DIR if practice else DATA
        self.manifest = load_manifest(self.cv_root)
        self.queue = load_queue(reviewer, self.manifest, use_queue_file=not practice)
        self.store = LabelStore(reviewer, LABEL_DIR / "calibration" if practice else None)
        self.jobs = {j: job_html(j) for j in JOB_IDS}
        self.checklists = {j: job_checklist(j) for j in JOB_IDS}

    def state(self) -> dict[str, Any]:
        return {
            "reviewer": self.reviewer,
            "practice": self.practice,
            "queue": [{"cv_id": c, "format": self.manifest[c]["format"]} for c in self.queue],
            "jobs": [{"id": j, "title": self.jobs[j][0], "html": self.jobs[j][1], **self.checklists[j]}
                     for j in JOB_IDS],
            "labels": {f"{c}|{j}": {"label": int(r["label"]), "unsure": r["unsure"] == "true", "note": r["note"],
                                    "checks": r.get("checks", "")}
                       for (c, j), r in self.store.rows.items()},
        }

    def validate_checks(self, job_id: str, checks: str, label: int, note: str) -> None:
        """Checks look like 'R=10110111;P=01000'. A label outside the rubric's suggestion needs a note."""
        m = CHECKS.match(checks)
        if not m:
            raise ValueError("checks must look like R=0101...;P=01...")
        req, pref = m.group(1), m.group(2)
        cl = self.checklists[job_id]
        if len(req) != len(cl["required"]) or len(pref) != len(cl["preferred"]):
            raise ValueError("checks do not match the job's requirement count")
        lo, hi = suggest_label(job_id, [c == "1" for c in req], [c == "1" for c in pref])
        if not lo <= label <= hi and not note:
            allowed = str(lo) if lo == hi else f"{lo} or {hi}"
            raise ValueError(f"label {label} differs from the rubric suggestion ({allowed}); add a note explaining why")


def make_handler(app: App) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # quieter, no CV content in logs
            log.debug("%s %s", self.command, self.path)

        def send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def error(self, status: int, msg: str) -> None:
            self.send(status, json.dumps({"error": msg}).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/":
                self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self.send(200, json.dumps(app.state()).encode(), "application/json")
            elif m := re.fullmatch(r"/cv/([CP]\d{3})", self.path):
                cv_id = m.group(1)
                if cv_id not in app.queue:
                    return self.error(HTTPStatus.NOT_FOUND, "unknown CV")
                fmt = app.manifest[cv_id]["format"]
                path = app.cv_root / app.manifest[cv_id]["file"]
                if not path.is_file():
                    log.error("%s is in the manifest but its file is missing", cv_id)
                    return self.error(HTTPStatus.NOT_FOUND, "CV file missing; re-run datagen/render.py")
                try:
                    if fmt == "pdf":
                        body, ctype = path.read_bytes(), "application/pdf"
                    else:
                        body, ctype = docx_html(path).encode(), "text/html; charset=utf-8"
                except Exception:  # noqa: BLE001 - a corrupt file must not kill the request
                    log.exception("could not read the file for %s", cv_id)
                    return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, "CV file unreadable; re-run datagen/render.py")
                self.send(200, body, ctype)
            else:
                self.error(HTTPStatus.NOT_FOUND, "not found")

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/api/label":
                return self.error(HTTPStatus.NOT_FOUND, "not found")
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 10_000:
                    raise ValueError("body too large")
                body = json.loads(self.rfile.read(length))
                cv_id, job_id, label = body["cv_id"], body["job_id"], body["label"]
                if not (isinstance(cv_id, str) and CV_ID.match(cv_id) and cv_id in app.queue):
                    raise ValueError("bad cv_id")
                if job_id not in JOB_IDS:
                    raise ValueError("bad job_id")
                if not (isinstance(label, int) and not isinstance(label, bool) and 0 <= label <= 3):
                    raise ValueError("label must be an integer 0-3")
                note = str(body.get("note", ""))[:MAX_NOTE].replace("\n", " ").strip()
                seconds = max(0, min(int(body.get("seconds", 0)), 24 * 3600))
                checks = str(body.get("checks", ""))
                if checks:  # optional for API clients; the page always sends it
                    app.validate_checks(job_id, checks, label, note)
                app.store.save(cv_id, job_id, label, bool(body.get("unsure", False)), note, seconds, checks)
            except (KeyError, ValueError, TypeError, json.JSONDecodeError) as e:
                return self.error(HTTPStatus.BAD_REQUEST, str(e))
            except OSError as e:
                log.error("could not write labels file: %s", e.strerror)
                return self.error(HTTPStatus.INTERNAL_SERVER_ERROR, "label NOT saved: could not write the labels file")
            self.send(200, b'{"ok": true}', "application/json")

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reviewer", required=True, help="reviewer id, e.g. primary or reviewer2")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--practice", action="store_true", help="label the 3 calibration CVs (not counted)")
    args = parser.parse_args()
    if not REVIEWER.match(args.reviewer):
        parser.error("reviewer must match [a-z0-9_]{1,32}")

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    app = App(args.reviewer, practice=args.practice)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app))
    done = sum(1 for c in app.queue for j in JOB_IDS if (c, j) in app.store.rows)
    log.info("%sReviewer %r: %d CVs (%d pairs), %d already labelled -> %s", "PRACTICE · " if app.practice else "",
             args.reviewer, len(app.queue), 3 * len(app.queue), done, app.store.path.relative_to(ROOT))
    log.info("Open http://127.0.0.1:%d  (Ctrl+C to stop)", args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("stopped")


if __name__ == "__main__":
    main()
