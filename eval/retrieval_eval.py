"""Measure evidence retrieval inside each CV (Phase 9). Dev split by default; no database writes.

Ground truth: eval/labels/claude/<CV>.yaml. For each (CV, job, requirement) labelled `met`, the label
quotes the CV text that shows it. A retrieval is a hit at k when one of the top-k chunks overlaps the
quote's position in the redacted text (any one quote, when the label lists several).

Reported for the dense, sparse and hybrid modes: Recall@1, Recall@3, MRR, by requirement category,
and the Recall@k a random pick of k chunks would get (k / chunks in the CV), as a floor.

Usage:
    uv run eval/retrieval_eval.py
    uv run eval/retrieval_eval.py --split test --final
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import re
import sys
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from recruiter import db, llm  # noqa: E402
from recruiter.profile import _DASHES, normalise  # noqa: E402
from recruiter.retrieve import query_vector, retrieve  # noqa: E402

LABELS = ROOT / "eval" / "labels" / "claude"
ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"
RESULTS = ROOT / "eval" / "results"
MODES = ("dense", "sparse", "hybrid")
KS = (1, 3, 5)

log = logging.getLogger("retrieval_eval")


def locate(text: str, quote: str) -> list[tuple[int, int]]:
    """Spans of quote in text, ignoring whitespace, dash and quote-mark differences."""
    words = normalise(quote).split()
    if not words:
        return []
    pattern = r"\s+".join(map(re.escape, words))
    return [m.span() for m in re.finditer(pattern, text.translate(_DASHES))]


def targets(cv: str) -> list[tuple[str, str, int, list[str]]]:
    """(job, kind, index within kind, quotes) for every requirement labelled met with a quote."""
    data = yaml.safe_load((LABELS / f"{cv}.yaml").read_text(encoding="utf-8"))
    out = []
    for job in ("J1", "J2", "J3"):
        for kind in ("required", "preferred"):
            for rid, v in (data.get(job, {}).get(kind) or {}).items():
                q = v.get("quote")
                if v.get("verdict") == "met" and q:
                    out.append((job, kind, int(rid[1:]) - 1, q if isinstance(q, list) else [q]))
    return out


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    p = argparse.ArgumentParser(description="Measure evidence retrieval inside each CV.")
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--final", action="store_true", help="required for the test split")
    args = p.parse_args(argv)
    if args.split == "test" and not args.final:
        log.error("the test split is scored once, at the end: add --final")
        return 1
    with ASSIGNMENT.open() as f:
        cvs = sorted(r["cv_id"] for r in csv.DictReader(f) if r["split"] == args.split)

    rows: list[dict[str, Any]] = []
    unlocated = 0
    with db.connect() as conn:
        reqs = {(ref, kind, i): (text, terms, cat) for ref, kind, i, text, terms, cat in conn.execute(
            "SELECT j.external_ref, r.kind, row_number() OVER (PARTITION BY r.job_id, r.kind ORDER BY r.ord) - 1, "
            "r.text, r.terms, r.category FROM job_requirements r JOIN jobs j ON j.id = r.job_id")}
        vectors = {key: query_vector(text) for key, (text, _, _) in reqs.items()}
        model = conn.execute("SELECT DISTINCT embedding_model FROM cv_chunks").fetchall()
        for cv in cvs:
            doc_id, text = conn.execute("SELECT id, redacted_text FROM documents WHERE source = 'benchmark' "
                                        "AND source_ref = %s", (cv,)).fetchone()
            n_chunks = conn.execute("SELECT count(*) FROM cv_chunks WHERE document_id = %s", (doc_id,)).fetchone()[0]
            for job, kind, i, quotes in targets(cv):
                spans = [s for q in quotes for s in locate(text, q)]
                if not spans:
                    unlocated += 1
                    continue
                rtext, terms, cat = reqs[(job, kind, i)]
                row = {"cv": cv, "req": f"{job}-{kind[0].upper()}{i + 1}", "category": cat, "chunks": n_chunks}
                for mode in MODES:
                    hits = retrieve(conn, doc_id, rtext, terms, vectors[(job, kind, i)], k=n_chunks, mode=mode)
                    ranks = [r for r, h in enumerate(hits, 1)
                             if any(h.char_start < e and s < h.char_end for s, e in spans)]
                    row[mode] = ranks[0] if ranks else None
                rows.append(row)

    def recall(mode: str, k: int, sub: list[dict[str, Any]]) -> float:
        return mean(r[mode] is not None and r[mode] <= k for r in sub)

    summary: dict[str, Any] = {"split": args.split, "targets": len(rows), "unlocated_quotes": unlocated,
                               "embedding_model": [m[0] for m in model],
                               "chunks_per_cv": mean(r["chunks"] for r in rows)}
    for mode in MODES:
        summary[mode] = {**{f"recall@{k}": round(recall(mode, k, rows), 3) for k in KS},
                         "mrr": round(mean(1 / r[mode] if r[mode] else 0 for r in rows), 3)}
    summary["random"] = {f"recall@{k}": round(mean(min(1, k / r["chunks"]) for r in rows), 3) for k in KS}
    by_cat: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r)
    summary["by_category_recall@3"] = {c: {"n": len(sub), **{m: round(recall(m, 3, sub), 3) for m in MODES}}
                                       for c, sub in sorted(by_cat.items())}

    misses = [r for r in rows if not (r["hybrid"] and r["hybrid"] <= 3)]
    for r in misses:
        log.info("  miss@3 %s %s (%s): dense %s, sparse %s, hybrid %s", r["cv"], r["req"], r["category"],
                 r["dense"], r["sparse"], r["hybrid"])
    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"{stamp}_retrieval_{args.split}.json"
    out.write_text(json.dumps({"summary": summary, "rows": rows}, indent=2), encoding="utf-8")
    log.info(json.dumps(summary, indent=2))
    log.info("saved %s", out.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
