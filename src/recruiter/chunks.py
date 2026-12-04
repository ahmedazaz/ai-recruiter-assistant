"""Section-aware CV chunks with embeddings (Phase 9).

Chunking is pure code on the redacted text:
  * the text is read line by line. A line that is a known section heading (Experience, Skills, ...,
    the same list as profile.SECTION_CONTEXT) starts a new section. Text before the first heading is
    the "header" section;
  * inside a section, lines are grouped into units: a bullet line, or a line after a blank line,
    starts a unit, and wrapped lines continue it. A unit is never split;
  * units are packed into chunks of up to MAX_CHARS characters. A chunk never crosses a section;
  * Contact and Personal details sections are skipped: after redaction they hold only placeholders;
  * every chunk keeps its exact character span in the redacted text and its page, so any quote found
    in it can be located and verified later.

The embedding input is "<section>: <chunk text>", so a bare line such as "Tableau, Power BI" still
carries where it came from. The stored text is the verbatim span.

Usage:
    uv run src/recruiter/chunks.py                 # chunk and embed documents that have no chunks
    uv run src/recruiter/chunks.py --reprocess     # rebuild all chunks
"""

from __future__ import annotations

import argparse
import bisect
import logging
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import psycopg

from recruiter import db, llm
from recruiter.profile import SECTION_CONTEXT, normalise

MAX_CHARS = 200
BATCH = 32
BULLET = re.compile(r"\s*[•\-*▪◦·]\s")
SKIP_SECTIONS = {"contact", "personal details"}  # placeholders only after redaction; no evidence

log = logging.getLogger("recruiter.chunks")


@dataclass(frozen=True)
class Chunk:
    ord: int
    section: str
    page: int
    char_start: int
    char_end: int
    text: str

    def embedding_input(self) -> str:
        return f"{self.section}: {normalise(self.text)}"


def _units(text: str) -> list[tuple[str, int, int]]:
    """(section, start, end) of each unit, in order."""
    units: list[tuple[str, int, int]] = []
    section, pos, new_unit = "header", 0, True
    for line in text.split("\n"):
        start, end = pos, pos + len(line)
        pos = end + 1
        stripped = line.strip()
        if not stripped:
            new_unit = True
            continue
        key = normalise(stripped).lower().rstrip(":")
        if key in SECTION_CONTEXT:
            section, new_unit = key, True
            continue
        if section in SKIP_SECTIONS:
            continue
        lead = len(line) - len(line.lstrip())
        if new_unit or BULLET.match(line) or not units or units[-1][0] != section:
            units.append((section, start + lead, end))
        else:
            units[-1] = (section, units[-1][1], end)
        new_unit = False
    return units


def chunk_text(text: str, page_offsets: list[int] | None = None, max_chars: int = MAX_CHARS) -> list[Chunk]:
    offsets = page_offsets or [0]
    chunks: list[Chunk] = []
    group: list[tuple[str, int, int]] = []

    def flush() -> None:
        if group:
            s, e = group[0][1], group[-1][2]
            chunks.append(Chunk(len(chunks), group[0][0], bisect.bisect_right(offsets, s), s, e, text[s:e]))
            group.clear()

    for unit in _units(text):
        if group and (unit[0] != group[0][0] or unit[2] - group[0][1] > max_chars):
            flush()
        group.append(unit)
    flush()
    return chunks


def _vector(values: list[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


def index_document(conn: psycopg.Connection, doc_id: int, text: str, page_offsets: list[int] | None,
                   model: str, embed: Callable[..., list[list[float]]] = llm.embed,
                   max_chars: int = MAX_CHARS) -> int:
    """Replace the document's chunks with freshly embedded ones. Returns the number of chunks."""
    chunks = chunk_text(text, page_offsets, max_chars)
    vectors: list[list[float]] = []
    for i in range(0, len(chunks), BATCH):
        vectors += embed([c.embedding_input() for c in chunks[i:i + BATCH]], model=model)
    with conn.transaction():
        conn.execute("DELETE FROM cv_chunks WHERE document_id = %s", (doc_id,))
        for c, v in zip(chunks, vectors):
            conn.execute("INSERT INTO cv_chunks (document_id, ord, section, page, char_start, char_end, text, "
                         "embedding, embedding_model) VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s)",
                         (doc_id, c.ord, c.section, c.page, c.char_start, c.char_end, c.text, _vector(v), model))
    return len(chunks)


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Chunk and embed ingested CVs.")
    p.add_argument("--model", default=None, help="embedding model (default: EMBED_MODEL from .env)")
    p.add_argument("--reprocess", action="store_true", help="rebuild chunks of every document")
    p.add_argument("--max-chars", type=int, default=MAX_CHARS, help=f"chunk size limit (default {MAX_CHARS})")
    args = p.parse_args(argv)
    model = args.model or llm.embed_model_name()
    sql = ("SELECT id, redacted_text, page_offsets FROM documents d WHERE status IN ('extracted', 'profiled')"
           + ("" if args.reprocess else " AND NOT EXISTS (SELECT 1 FROM cv_chunks c WHERE c.document_id = d.id)")
           + " ORDER BY id")
    try:
        with db.connect() as conn:
            docs = conn.execute(sql).fetchall()
            log.info("%d document(s) to index with %s", len(docs), model)
            total = 0
            for doc_id, text, offsets in docs:
                total += index_document(conn, doc_id, text, offsets, model, max_chars=args.max_chars)
            log.info("done: %d chunks", total)
    except llm.LLMError as e:
        log.error("❌ stopped: %s", e)
        return 1
    except psycopg.Error as e:
        log.error("❌ %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
