"""Rankers without the LLM judge, for the Phase 11 comparison (ADR 0010).

  * dense: for each requirement of the job, the best cosine similarity between the requirement and
    any chunk of the CV (the stored bge-m3 chunk embeddings, ADR 0008). The candidate score is the
    weighted mean over requirements, with the weights of config/scoring.toml (required 3,
    preferred 1). The requirements come from the Phase 8 job analysis.
  * hybrid: Reciprocal Rank Fusion of the BM25 and dense candidate rankings,
    score = 1 / (RRF_K + bm25 rank) + 1 / (RRF_K + dense rank).

Both rank by similarity only. Similarity is never proof of qualification (brief §5): these rankers
exist to measure what the matcher's verdicts add on top of retrieval.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from recruiter import bm25, llm, match, retrieve  # noqa: E402

RRF_K = retrieve.RRF_K


def requirement_vectors(conn: Any, job_ref: str, model: str | None = None) -> list[tuple[str, str]]:
    """[(kind, vector literal)] for every requirement of a job."""
    _, reqs = match.load_requirements(conn, job_ref)
    return [(r.kind, retrieve.query_vector(r.text, model)) for r in reqs]


def dense_scores(conn: Any, vectors: list[tuple[str, str]], cv_ids: list[str],
                 weights: Mapping[str, float]) -> dict[str, float]:
    """Weighted mean over requirements of the best chunk similarity in each CV."""
    total = sum(weights[k] for k, _ in vectors)
    scores = dict.fromkeys(cv_ids, 0.0)
    for kind, vec in vectors:
        rows = conn.execute(
            "SELECT d.source_ref, max(1 - (c.embedding <=> %s::vector)) FROM cv_chunks c "
            "JOIN documents d ON d.id = c.document_id WHERE d.source = 'benchmark' AND d.source_ref = ANY(%s) "
            "AND c.embedding IS NOT NULL GROUP BY d.source_ref", (vec, cv_ids)).fetchall()
        for cv, sim in rows:
            scores[cv] += weights[kind] * float(sim) / total
    return scores


def order(scores: Mapping[str, float]) -> list[tuple[str, float]]:
    return sorted(scores.items(), key=lambda x: (-x[1], x[0]))


def rrf(*rankings: list[tuple[str, float]], k: int = RRF_K) -> list[tuple[str, float]]:
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, (cv, _) in enumerate(ranking, 1):
            fused[cv] = fused.get(cv, 0.0) + 1 / (k + rank)
    return order(fused)


def rank_all(conn: Any, kind: str, jobs: Mapping[str, str], cvs: Mapping[str, str],
             model: str | None = None) -> tuple[dict[str, Any], dict[str, list[tuple[str, float]]]]:
    """Rankings per job for kind 'dense' or 'hybrid'."""
    weights = match.load_config()["weights"]
    rankings = {}
    for job, text in jobs.items():
        dense = order(dense_scores(conn, requirement_vectors(conn, job, model), list(cvs), weights))
        rankings[job] = dense if kind == "dense" else rrf(bm25.BM25(cvs).rank(text), dense)
    config = {"weights": weights, "rrf_k": RRF_K, "embed_model": model or llm.embed_model_name(),
              "query": "each analysed requirement; best chunk cosine"}
    return config, rankings
