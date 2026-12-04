"""Matcher: verdict rules applied in code after the LLM, scoring, and storage."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest

from recruiter import llm, match, retrieve

CV = """[NAME]
Backend Developer | Python | FastAPI
Experience
Backend Developer — Acme Pay
Jan 2022 – Present
• Built REST APIs with FastAPI for card payments.
Sales Associate — Shop
Jan 2015 – Dec 2015
Skills
Docker, pytest
"""
SECTIONS = [("header", "[NAME]"), ("experience", "Backend Developer — Acme Pay"),
            ("experience", "• Built REST APIs"), ("skills", "Docker, pytest")]
CHUNKS = [match.Chunk(i + 1, sec, CV.index(start), CV.index(start) + len(start) + 40)
          for i, (sec, start) in enumerate(SECTIONS)]
HITS = [retrieve.Hit(c.id, c.section, c.start, c.end, CV[c.start:c.end], 1.0, 1, 1) for c in CHUNKS]
PROFILE = {"experience": [
    {"title": "Backend Developer", "employer": "Acme Pay", "dates": "Jan 2022 – Present", "start": "2022-01",
     "end": "present", "internship": False, "quote": "Backend Developer — Acme Pay"},
    {"title": "Sales Associate", "employer": "Shop", "dates": "Jan 2015 – Dec 2015", "start": "2015-01",
     "end": "2015-12", "internship": False, "quote": "Sales Associate — Shop"}],
    "computed": {"as_of": "2026-11"}}  # the profile stores YYYY-MM


def req(kind: str = "required", category: str = "skill", text: str = "x", min_years: int | None = None,
        rid: int = 1) -> match.Requirement:
    return match.Requirement(rid, kind, category, text, min_years, [])


def answer(**out: Any) -> Any:
    def chat(messages: list[dict[str, str]], schema: dict[str, Any], model: str | None = None) -> llm.ChatResult:
        return llm.ChatResult(json.dumps(out), 1.0, 10, 10)
    return chat


def judged(r: match.Requirement, **out: Any) -> match.Result:
    return match.judge(r, CV, CHUNKS, HITS, None, answer(**out))


def test_met_with_a_quote_from_work_is_verified() -> None:
    r = judged(req(), verdict="met", quote="Built REST  APIs with FastAPI", reason="r")
    assert (r.verdict, r.verified, r.section, r.chunk_id) == ("met", True, "experience", 3)
    assert CV[r.start:r.end] == r.quote == "Built REST APIs with FastAPI"


def test_quote_not_in_the_cv_becomes_unknown() -> None:
    r = judged(req(), verdict="met", quote="Built GraphQL APIs", reason="r")
    assert r.verdict == "unknown" and not r.verified and "not found" in r.rationale


@pytest.mark.parametrize("quote", ["pytest", "FastAPI"])  # skills list, header headline
def test_listed_only_is_unknown_for_required_and_met_for_preferred(quote: str) -> None:
    assert judged(req("required"), verdict="met", quote=quote, reason="r").verdict == "unknown"
    assert judged(req("preferred"), verdict="met", quote=quote, reason="r").verdict == "met"


def test_not_met_needs_a_quote() -> None:
    assert judged(req(), verdict="not_met", quote=None, reason="r").verdict == "unknown"


def test_experience_years_are_computed_from_the_chosen_roles() -> None:
    def run(min_years: int, relevant: list[int]) -> match.Result:
        return match.judge_experience(req(category="experience", min_years=min_years), CV, PROFILE, HITS, None,
                                      answer(relevant=relevant, reason="r"))
    met = run(3, [1, 1, 9])                          # duplicate and out-of-range numbers are ignored
    assert met.verdict == "met" and met.quote == "Backend Developer — Acme Pay" and "4.9 years" in met.rationale  # Jan 2022-Nov 2026 = 59 months
    assert run(5, [1]).verdict == "not_met", "dated relevant roles that fall short contradict the requirement"
    assert run(3, []).verdict == "unknown"


def test_equivalent_experience_satisfies_education() -> None:
    exp = match.Result(req(category="experience", rid=1), "met", quote="Backend Developer — Acme Pay",
                       start=0, end=5, verified=True, section="experience")
    edu = match.Result(req(category="education", text="BSc in CS, or equivalent practical experience", rid=2),
                       "unknown")
    strict = match.Result(req(category="education", text="Bachelor's degree in Statistics", rid=3), "unknown")
    match.apply_equivalence([exp, edu, strict])
    assert edu.verdict == "met" and edu.quote == exp.quote and "§3.8" in edu.rationale
    assert strict.verdict == "unknown"


def test_score_counts_unknown_only_in_the_upper_bound() -> None:
    w = {"required": 3.0, "preferred": 1.0}
    assert match.score([("required", "met"), ("required", "unknown"), ("preferred", "not_met"),
                        ("preferred", "met")], w) == (0.5, 0.875)
    assert match.score([], w) == (0.0, 0.0)


def test_config_is_loaded_from_toml() -> None:
    cfg = match.load_config()
    assert cfg["weights"]["required"] > cfg["weights"]["preferred"] and cfg["retrieval"]["k"] == 5


def test_store_writes_scores_and_verdicts(migrated: psycopg.Connection) -> None:
    job = migrated.execute("INSERT INTO jobs (title, description) VALUES ('t', 'd') RETURNING id").fetchone()[0]
    rids = [migrated.execute("INSERT INTO job_requirements (job_id, ord, kind, text) VALUES (%s, %s, %s, 'x') "
                             "RETURNING id", (job, i, k)).fetchone()[0] for i, k in enumerate(["required", "preferred"])]
    cand = migrated.execute("INSERT INTO candidates DEFAULT VALUES RETURNING id").fetchone()[0]
    run = migrated.execute("INSERT INTO match_runs (config, config_version) VALUES ('{}', 'v') RETURNING id").fetchone()[0]
    results = [match.Result(req(rid=rids[0]), "met", quote="q", start=0, end=1, verified=True, section="experience"),
               match.Result(req("preferred", rid=rids[1]), "unknown", rationale="none")]
    assert match.store(migrated, run, job, cand, results, {"required": 3.0, "preferred": 1.0}) == 0.75
    row = migrated.execute("SELECT score, score_upper, n_met, n_unknown FROM match_results").fetchone()
    assert row == (0.75, 1.0, 1, 1)
    assert migrated.execute("SELECT count(*) FROM requirement_verdicts WHERE verified").fetchone() == (1,)
