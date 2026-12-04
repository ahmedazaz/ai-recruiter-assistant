"""Job description analysis: splitting in code, verification of LLM output, storage."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest

from recruiter import jobs, llm

JD = """# Backend Engineer

## Responsibilities

- Build REST APIs.

## Requirements

- 3+ years of professional backend development experience.
- Experience building REST APIs with FastAPI or a similar framework
  (Django, Flask).

## Nice to have

* Experience with Kubernetes.
"""


def fake_chat(answers: dict[str, list[dict[str, Any] | str]]) -> Any:
    """Answers by a word in the requirement text; a list gives one answer per attempt."""
    seen: list[str] = []

    def chat(messages: list[dict[str, str]], schema: dict[str, Any], model: str | None = None) -> llm.ChatResult:
        text = messages[1]["content"]
        seen.append(text)
        key = next(k for k in answers if k in text)
        attempt = sum(key in s for s in seen) - 1
        out = answers[key][min(attempt, len(answers[key]) - 1)]
        return llm.ChatResult(out if isinstance(out, str) else json.dumps(out), 1.0, 50, 20)
    chat.seen = seen  # type: ignore[attr-defined]
    return chat


ANSWERS: dict[str, list[dict[str, Any] | str]] = {
    "3+ years": [{"category": "experience", "min_years": 3, "terms": ["backend development"]}],
    "FastAPI": [{"category": "skill", "min_years": None,
                 "terms": ["FastAPI", "Django", "Flask", "fastapi", "Express"]}],   # duplicate, invented
    "Kubernetes": [{"category": "skill", "min_years": 2, "terms": ["Kubernetes"]}],  # years not written
}


def test_split_uses_headings_and_keeps_bullets_verbatim() -> None:
    title, reqs = jobs.split_requirements(JD)
    assert title == "Backend Engineer"
    assert [(r.kind, r.text) for r in reqs] == [
        ("required", "3+ years of professional backend development experience."),
        ("required", "Experience building REST APIs with FastAPI or a similar framework (Django, Flask)."),
        ("preferred", "Experience with Kubernetes."),
    ]


def test_description_without_requirements_heading_needs_a_person() -> None:
    with pytest.raises(jobs.JobError, match="no requirement bullets"):
        jobs.split_requirements("# Role\n\n## What you'll do\n\n- Things.\n")


def test_years_and_terms_must_be_written_in_the_requirement() -> None:
    job = jobs.analyse(JD, chat=fake_chat(ANSWERS))
    r1, r2, r3 = job.requirements
    assert (r1.category, r1.min_years) == ("experience", 3)
    assert r2.terms == ["FastAPI", "Django", "Flask"], "duplicate merged, invented term dropped"
    assert r3.min_years is None
    assert job.dropped == {"terms": 1, "min_years": 1} and job.retries == 0


def test_invalid_output_gets_one_retry_then_fails() -> None:
    answers = {**ANSWERS, "Kubernetes": ['{"category": "tool"}', ANSWERS["Kubernetes"][0]]}
    chat = fake_chat(answers)
    assert jobs.analyse(JD, chat=chat).retries == 1
    with pytest.raises(jobs.JobError, match="after 2 attempts"):
        jobs.analyse(JD, chat=fake_chat({**ANSWERS, "Kubernetes": ["{bad"]}))


# --- storage (real database, throwaway schema) ------------------------------------------------

def test_store_and_reprocess(migrated: psycopg.Connection) -> None:
    job = jobs.analyse(JD, chat=fake_chat(ANSWERS))
    job_id = jobs.store(migrated, "J9", job, "fake-model")
    rows = migrated.execute("SELECT ord, kind, category, min_years, terms, prompt_version FROM job_requirements "
                            "WHERE job_id = %s ORDER BY ord", (job_id,)).fetchall()
    assert rows[0] == (0, "required", "experience", 3, ["backend development"], jobs.PROMPT_VERSION)
    assert len(rows) == 3

    with pytest.raises(jobs.JobError, match="already analysed"):
        jobs.store(migrated, "J9", job, "fake-model")
    assert jobs.store(migrated, "J9", job, "fake-model", reprocess=True) == job_id
    assert migrated.execute("SELECT count(*) FROM job_requirements WHERE job_id = %s", (job_id,)).fetchone() == (3,)


def test_requirements_with_match_results_are_not_replaced(migrated: psycopg.Connection) -> None:
    job = jobs.analyse(JD, chat=fake_chat(ANSWERS))
    job_id = jobs.store(migrated, "J9", job, "m")
    cand = migrated.execute("INSERT INTO candidates DEFAULT VALUES RETURNING id").fetchone()[0]
    run = migrated.execute("INSERT INTO match_runs (config, config_version) VALUES ('{}', 'v') RETURNING id").fetchone()[0]
    migrated.execute("INSERT INTO match_results (run_id, job_id, candidate_id, score, n_met, n_not_met, n_unknown) "
                     "VALUES (%s, %s, %s, 1, 1, 0, 0)", (run, job_id, cand))
    with pytest.raises(jobs.JobError, match="has match results"):
        jobs.store(migrated, "J9", job, "m", reprocess=True)


def test_unknown_category_is_rejected_by_the_schema(migrated: psycopg.Connection) -> None:
    job_id = migrated.execute("INSERT INTO jobs (title, description) VALUES ('t', 'd') RETURNING id").fetchone()[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        migrated.execute("INSERT INTO job_requirements (job_id, ord, kind, category, text) "
                         "VALUES (%s, 0, 'required', 'tool', 'x')", (job_id,))
