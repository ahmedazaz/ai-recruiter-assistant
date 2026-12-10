"""Recruiter demo (Phase 14b): who fits a role best, and why.

Written for any recruiter, not for engineers: candidate cards instead of tables, colours instead of
terms, and the evidence for each requirement in coloured boxes (green: the CV shows it, yellow: not
mentioned, so ask in the interview, red: not met). The colour of a match is only a visual aid; the
page never rejects anyone. Technical figures sit in a collapsed section.

The page only calls the HTTP API with the X-API-Key, never the database.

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
SHOWN = 5  # candidate cards shown before "Show all"
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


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


def colour(score: float) -> str:
    """Only a visual aid for reading the list quickly; nobody is rejected by colour."""
    return "green" if score >= 0.75 else "orange" if score >= 0.5 else "gray"


def name(c: dict[str, Any]) -> str:
    return f"Candidate {c['source_ref']}" if c["source"] == "benchmark" else f"Candidate #{c['document_id']}"


def nice(r: dict[str, Any]) -> str:
    return r["requirement"] + ("" if r["kind"] == "required" else " *(nice to have)*")


st.set_page_config(page_title="Candidate Screening", page_icon="🧑‍💼", layout="centered")
st.title("🧑‍💼 Who fits the role best?")
st.write("Pick a role. You get the best-matching candidates, and for each one the **proof from their CV**.")

try:
    jobs: dict[str, str] = call("/jobs")
except (urllib.error.URLError, OSError, ValueError) as e:
    st.error(f"The service at {API_URL} is not reachable or refused the key: {e}. "
             "Start it with `docker compose up -d` and check API_KEY in .env.")
    st.stop()
if not jobs:
    st.warning("No role has been set up yet.")
    st.stop()

ref = st.radio("Role", list(jobs), format_func=lambda r: jobs[r], horizontal=True)
with_samples = st.toggle("Include the 50 sample CVs", value=True)

board = [c for c in call(f"/jobs/{ref}/ranking", {"include_benchmark": str(with_samples).lower()})["candidates"]
         if "~" not in (c["source_ref"] or "")]  # copies made by the fairness test (ADR 0014)
for i, c in enumerate(board, 1):
    c["rank"] = i
if not board:
    st.info("Nobody has applied for this role yet. 📭")
    st.stop()

# ---- the shortlist ---------------------------------------------------------------------------
st.subheader(f"Top candidates ({len(board)} applied)")
key = f"chosen_{ref}"
if key not in st.session_state:
    st.session_state[key] = board[0]["document_id"]
show_all = st.session_state.get("show_all", False)

for c in board if show_all else board[:SHOWN]:
    total = c["n_met"] + c["n_not_met"] + c["n_unknown"]
    with st.container(border=True):
        left, mid, right = st.columns([3, 2, 2], vertical_alignment="center")
        left.markdown(f"#### {MEDALS.get(c['rank'], f'{c['rank']}.')} {name(c)}")
        left.caption(f"Shows {c['n_met']} of {total} requirements in the CV")
        mid.markdown(f"## :{colour(c['score'])}[{pct(c['score'])}]")
        mid.progress(min(max(c["score"], 0.0), 1.0))
        if right.button("See why →", key=f"why_{ref}_{c['document_id']}", width="stretch"):
            st.session_state[key] = c["document_id"]
if len(board) > SHOWN:
    st.toggle(f"Show all {len(board)} candidates", key="show_all")

# ---- why -------------------------------------------------------------------------------------
chosen = next((c for c in board if c["document_id"] == st.session_state[key]), board[0])
rep = call(f"/reports/{chosen['document_id']}", {"job": ref})
reqs = rep["requirements"]
met = [r for r in reqs if r["verdict"] == "met"]
ask = [r for r in reqs if r["verdict"] == "unknown"]
miss = [r for r in reqs if r["verdict"] == "not_met"]

st.divider()
st.subheader(f"Why {name(chosen)}? · :{colour(rep['score'])}[{pct(rep['score'])} match]")
a, b, c = st.columns(3)
a.metric("✅ In the CV", f"{len(met)} of {len(reqs)}")
b.metric("💬 Ask in interview", len(ask))
c.metric("❌ Missing", len(miss))
if ask and rep["score_upper"] > rep["score"]:
    st.info(f"💡 If the interview confirms the {len(ask)} open point(s), the match goes up to "
            f"**{pct(rep['score_upper'])}**.")

for r in met:
    st.success(f"**{nice(r)}**  \n“{r['quote']}”", icon="✅")
for r in ask:
    st.warning(f"**{nice(r)}**  \nThe CV does not mention this. Ask about it in the interview.", icon="💬")
for r in miss:
    st.error(f"**{nice(r)}**  \n{r['reason']}", icon="❌")

st.download_button("📄 Open the CV", data=call(f"/cvs/{chosen['document_id']}/file", raw=True),
                   file_name=f"cv-{chosen['document_id']}")

st.divider()
st.caption("🤝 This tool sorts candidates and shows the evidence. It never rejects anyone: you decide. "
           "Names, age, gender and nationality are hidden from the AI.")
with st.expander("System status (for IT)"):
    s = call("/stats", {"days": 30})
    st.write(f"Last 30 days: {s['submissions']['done']} CVs processed, {s['submissions']['failed']} failed, "
             f"median time {s['seconds_to_finish']['median'] or 0:.0f} s, "
             f"{pct(s['unknown_share'])} of requirements not mentioned in the CVs.")
