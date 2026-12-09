"""Recruiter demo (Phase 14b): rankings and explained reports, read from the API.

The page only calls the HTTP API with the X-API-Key, never the database, so it shows exactly what a
recruiter's tools would get. Scores come from verdicts and config weights computed in code, and
nothing is rejected automatically: the page orders candidates for a person to review.

Run (API on http://localhost:8000, API_KEY in .env):
    uv run --group demo streamlit run demo/app.py
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import streamlit as st

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
VERDICT = {
    "met": ("✅", "Met", "green"),
    "not_met": ("❌", "Not met", "red"),
    "unknown": ("❔", "No evidence in the CV", "gray"),
}


def setting(name: str, default: str = "") -> str:
    """From the environment, else from the project's .env (KEY=VALUE lines)."""
    if name in os.environ:
        return os.environ[name]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == name:
                return value.strip().strip("'\"")
    return default


API_URL = setting("DEMO_API_URL", "http://localhost:8000").rstrip("/")


def call(path: str, params: dict[str, Any] | None = None, raw: bool = False) -> Any:
    url = f"{API_URL}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    req = urllib.request.Request(url, headers={"X-API-Key": setting("API_KEY")})
    with urllib.request.urlopen(req, timeout=15) as r:
        body = r.read()
    return body if raw else json.loads(body)


def pct(x: float | None) -> str:
    return "–" if x is None else f"{x * 100:.0f}%"


def label(c: dict[str, Any]) -> str:
    who = c["source_ref"] if c["source"] == "benchmark" else f"Document #{c['document_id']}"
    return f"#{c['rank']} · {who} · {pct(c['score'])}"


st.set_page_config(page_title="AI Recruiter Assistant", page_icon="📄", layout="wide")
st.title("AI Recruiter Assistant")
st.caption("Explainable CV screening. Every verdict quotes the CV, and the quote is checked against it. "
           "Scores are computed in code. Nothing is rejected automatically: a recruiter decides.")

try:
    jobs: dict[str, str] = call("/jobs")
    stats = call("/stats", {"days": 30})
except (urllib.error.URLError, OSError, ValueError) as e:
    st.error(f"The API at {API_URL} is not reachable or refused the key: {e}. "
             "Start it with `docker compose up -d` and check API_KEY in .env.")
    st.stop()

with st.sidebar:
    st.header("Job")
    if not jobs:
        st.warning("No open, analysed job.")
        st.stop()
    ref = st.selectbox("Job", list(jobs), format_func=lambda r: f"{r} · {jobs[r]}", label_visibility="collapsed")
    with_benchmark = st.toggle("Include the synthetic benchmark CVs", value=True)
    st.header("Last 30 days")
    sub = stats["submissions"]
    c1, c2 = st.columns(2)
    c1.metric("Processed", sub["done"])
    c2.metric("Failed", sub["failed"])
    c1.metric("Median time", f"{stats['seconds_to_finish']['median'] or 0:.0f} s")
    c2.metric("Unknown share", pct(stats["unknown_share"]))
    st.caption("Unknown share: the part of all verdicts with no evidence found. "
               "A sudden rise usually means extraction broke, not weaker candidates.")

board = [c for c in call(f"/jobs/{ref}/ranking", {"include_benchmark": str(with_benchmark).lower()})["candidates"]
         if "~" not in (c["source_ref"] or "")]  # counterfactual test copies (ADR 0014)
for i, c in enumerate(board, 1):
    c["rank"] = i

st.subheader(f"{jobs[ref]}: {len(board)} candidates")
if not board:
    st.info("No candidate has been matched against this job yet. Submit a CV through the n8n form or POST /cvs.")
    st.stop()

st.dataframe(
    [{"Rank": c["rank"], "Candidate": label(c).split(" · ")[1], "Score": c["score"],
      "Upper bound": c["score_upper"], "Met": c["n_met"], "Not met": c["n_not_met"], "No evidence": c["n_unknown"]}
     for c in board],
    hide_index=True, width="stretch",
    column_config={
        "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=1, format="percent"),
        "Upper bound": st.column_config.NumberColumn(
            "Upper bound", format="percent", help="The score if every requirement with no evidence were met"),
    })

chosen = st.selectbox("Candidate report", board, format_func=label)
rep = call(f"/reports/{chosen['document_id']}", {"job": ref})

left, mid, right = st.columns(3)
left.metric("Score", pct(rep["score"]))
mid.metric("Upper bound", pct(rep["score_upper"]))
right.metric("Rank", f"{chosen['rank']} of {len(board)}")

for item in rep["requirements"]:
    icon, word, colour = VERDICT[item["verdict"]]
    with st.container(border=True):
        kind = "Required" if item["kind"] == "required" else "Preferred"
        st.markdown(f"{icon} :{colour}[**{word}**] · {kind} · {item['category']}  \n**{item['requirement']}**")
        if item["quote"]:
            where = f" (from {item['section']})" if item["section"] else ""
            check = "quote found in the CV" if item["verified"] else "quote not verified"
            st.markdown(f"> {item['quote']}")
            st.caption(f"{'✔' if item['verified'] else '✖'} {check}{where}")
        if item["reason"]:
            st.caption(f"Reason: {item['reason']}")

st.download_button("Download the original CV", data=call(f"/cvs/{chosen['document_id']}/file", raw=True),
                   file_name=f"cv-{chosen['document_id']}")
