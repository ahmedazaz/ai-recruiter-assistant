"""Recruiter demo (Phase 14b): a shortlist per role and the reasons behind each match.

Written for hiring managers, not engineers: plain words, three numbered steps, and the evidence for
every requirement grouped as "confirmed by the CV", "not mentioned" and "not met". Technical
figures (system status) sit in a collapsed section.

The page only calls the HTTP API with the X-API-Key, never the database. Scores come from code,
and nothing is rejected automatically: the page orders candidates for a person to review.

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


def name(c: dict[str, Any]) -> str:
    return f"Candidate {c['source_ref']}" if c["source"] == "benchmark" else f"Candidate #{c['document_id']}"


st.set_page_config(page_title="Candidate Screening", page_icon="📄", layout="centered")
st.title("Candidate Screening")
st.write("See which candidates fit a role best, and **why**: every point is backed by a sentence from "
         "the candidate's CV.")

try:
    jobs: dict[str, str] = call("/jobs")
except (urllib.error.URLError, OSError, ValueError) as e:
    st.error(f"The service at {API_URL} is not reachable or refused the key: {e}. "
             "Start it with `docker compose up -d` and check API_KEY in .env.")
    st.stop()
if not jobs:
    st.warning("No role has been set up yet.")
    st.stop()

# ---- 1. Role ---------------------------------------------------------------------------------
st.header("1. Choose a role")
ref = st.selectbox("Role", list(jobs), format_func=lambda r: jobs[r], label_visibility="collapsed")
with_samples = st.toggle("Include the sample candidates", value=True,
                         help="50 made-up CVs that come with the project, for trying it out.")

board = [c for c in call(f"/jobs/{ref}/ranking", {"include_benchmark": str(with_samples).lower()})["candidates"]
         if "~" not in (c["source_ref"] or "")]  # copies made by the fairness test (ADR 0014)
for i, c in enumerate(board, 1):
    c["rank"] = i

# ---- 2. Shortlist ----------------------------------------------------------------------------
st.header("2. Shortlist")
if not board:
    st.info("No candidate has applied for this role yet.")
    st.stop()
st.write(f"**{len(board)} candidates**, best match first. The match is the share of the role's "
         "requirements that the CV clearly shows.")
st.dataframe(
    [{"#": c["rank"], "Candidate": name(c), "Match": c["score"],
      "Requirements shown in the CV": f"{c['n_met']} of {c['n_met'] + c['n_not_met'] + c['n_unknown']}",
      "Not mentioned": c["n_unknown"]}
     for c in board],
    hide_index=True, width="stretch",
    column_config={"Match": st.column_config.ProgressColumn("Match", min_value=0, max_value=1, format="percent")})

# ---- 3. Why ----------------------------------------------------------------------------------
st.header("3. Why this match?")
chosen = st.selectbox("Candidate", board, format_func=lambda c: f"{c['rank']}. {name(c)} ({pct(c['score'])})")
rep = call(f"/reports/{chosen['document_id']}", {"job": ref})
reqs = rep["requirements"]
groups = {v: [r for r in reqs if r["verdict"] == v] for v in ("met", "unknown", "not_met")}

a, b, c = st.columns(3)
a.metric("✅ Shown in the CV", f"{len(groups['met'])} of {len(reqs)}")
b.metric("❔ Not mentioned", len(groups["unknown"]))
c.metric("❌ Not met", len(groups["not_met"]))
if groups["unknown"] and rep["score_upper"] > rep["score"]:
    st.info(f"Match is **{pct(rep['score'])}**. If the points the CV does not mention are confirmed in an "
            f"interview, it would be **{pct(rep['score_upper'])}**.")


def requirement(r: dict[str, Any]) -> str:
    return r["requirement"] + ("" if r["kind"] == "required" else " *(nice to have)*")


st.subheader("✅ Shown in the CV")
if not groups["met"]:
    st.write("None.")
for r in groups["met"]:
    st.markdown(f"**{requirement(r)}**  \n> “{r['quote']}”")

st.subheader("❔ Not mentioned: ask in the interview")
st.caption("The CV says nothing about these points. That is not a reason to reject; it is a question to ask.")
if not groups["unknown"]:
    st.write("None.")
for r in groups["unknown"]:
    st.markdown(f"- {requirement(r)}")

st.subheader("❌ Not met")
if not groups["not_met"]:
    st.write("None.")
for r in groups["not_met"]:
    st.markdown(f"- **{requirement(r)}**  \n  {r['reason']}")

st.download_button("Open the candidate's CV", data=call(f"/cvs/{chosen['document_id']}/file", raw=True),
                   file_name=f"cv-{chosen['document_id']}")
st.divider()
st.caption("This tool orders candidates and shows the evidence. It never rejects anyone: people make "
           "the hiring decision. Names, age, gender and nationality are hidden from the AI.")

with st.expander("System status (for IT)"):
    s = call("/stats", {"days": 30})
    st.write(f"Last 30 days: {s['submissions']['done']} CVs processed, {s['submissions']['failed']} failed, "
             f"median time {s['seconds_to_finish']['median'] or 0:.0f} s, "
             f"{pct(s['unknown_share'])} of requirements not mentioned in the CVs.")
