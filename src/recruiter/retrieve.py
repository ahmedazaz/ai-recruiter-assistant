"""Hybrid evidence retrieval inside one CV (Phase 9).

For one requirement and one document, two rankings of the document's chunks are fused:
  * dense: cosine distance between the requirement embedding and the chunk embeddings (pgvector);
  * sparse: Postgres full text. The query is the requirement text plus its terms, with the words
    joined by OR, ranked with ts_rank_cd. Chunks with no matching word are not ranked.
Fusion is Reciprocal Rank Fusion: score = sum over rankings of 1 / (RRF_K + rank).

The result is evidence to read, never a verdict: a retrieved chunk is not proof of qualification
(brief §5). The matcher (Phase 10) decides.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import psycopg

from recruiter import llm

RRF_K = 60
Mode = Literal["dense", "sparse", "hybrid"]


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    section: str | None
    char_start: int
    char_end: int
    text: str
    score: float
    dense_rank: int | None
    sparse_rank: int | None


def query_vector(text: str, model: str | None = None) -> str:
    v = llm.embed([text], model=model)[0]
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


def _dense(conn: psycopg.Connection, doc_id: int, vector: str) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT id FROM cv_chunks WHERE document_id = %s AND embedding IS NOT NULL "
        "ORDER BY embedding <=> %s::vector, ord", (doc_id, vector))]


def _sparse(conn: psycopg.Connection, doc_id: int, query_text: str) -> list[int]:
    return [r[0] for r in conn.execute(
        "WITH q AS (SELECT nullif(replace(plainto_tsquery('english', %s)::text, ' & ', ' | '), '')::tsquery AS q) "
        "SELECT c.id FROM cv_chunks c, q WHERE c.document_id = %s AND c.tsv @@ q.q "
        "ORDER BY ts_rank_cd(c.tsv, q.q) DESC, c.ord", (query_text, doc_id))]


def retrieve(conn: psycopg.Connection, doc_id: int, text: str, terms: list[str], vector: str,
             k: int = 3, mode: Mode = "hybrid") -> list[Hit]:
    """Top-k chunks of one document for one requirement. `vector` comes from query_vector(text)."""
    dense = _dense(conn, doc_id, vector) if mode in ("dense", "hybrid") else []
    sparse = _sparse(conn, doc_id, " ".join([text, *terms])) if mode in ("sparse", "hybrid") else []
    d_rank = {cid: i for i, cid in enumerate(dense, 1)}
    s_rank = {cid: i for i, cid in enumerate(sparse, 1)}
    scores = {cid: sum(1 / (RRF_K + r[cid]) for r in (d_rank, s_rank) if cid in r)
              for cid in d_rank.keys() | s_rank.keys()}
    top = sorted(scores, key=lambda cid: (-scores[cid], cid))[:k]
    if not top:
        return []
    rows = {r[0]: r for r in conn.execute(
        "SELECT id, section, char_start, char_end, text FROM cv_chunks WHERE id = ANY(%s)", (top,))}
    return [Hit(cid, rows[cid][1], rows[cid][2], rows[cid][3], rows[cid][4], scores[cid],
                d_rank.get(cid), s_rank.get(cid)) for cid in top]
