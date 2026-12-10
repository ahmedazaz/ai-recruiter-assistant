"""Profile extraction with a fake LLM: validation, retry, quote checks, context, years, storage."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import psycopg
import pytest

from recruiter import extract_profiles, ingest, llm, profile

AS_OF = dt.date(2026, 11, 1)
CV = """[NAME]
Data Analyst
Summary
Analyst who presents findings to managers.
Experience
Data Analyst — Acme Health
[LOCATION] · Dec 2023 – Present
• Wrote SQL with window functions in Postgres.
Analytics Intern — Beta Ltd
Jun 2022 – Nov 2023
Education
BSc Mathematics, Some University (2019 – 2022)
Skills
Office: Excel, Postgres
"""


def facts() -> dict[str, Any]:
    return {
        "experience": [
            {"title": "Data Analyst", "employer": "Acme Health", "dates": "Dec 2023 – Present", "internship": False,
             "quote": "Data Analyst — Acme Health"},
            {"title": "Analytics Intern", "employer": "Beta Ltd", "dates": "Jun 2022 – Nov 2023", "internship": True,
             "quote": "Analytics Intern — Beta Ltd"},
            {"title": "Ghost Role", "employer": "Nowhere", "dates": "2010 – 2012", "internship": False,
             "quote": "Ghost Role — Nowhere"},                                        # not in the CV
        ],
        "education": [{"degree": "BSc Mathematics", "field": "Mathematics", "level": "bachelor", "end_year": 1998,
                       "quote": "BSc Mathematics, Some University (2019 – 2022)"}],   # wrong year
        "certifications": [],
        "languages": [],
    }


def skills() -> dict[str, Any]:
    return {"skills": [
        {"name": "window functions", "context": "skills_list", "quote": "SQL with window functions"},  # wrong context
        {"name": "Excel", "context": "work_experience", "quote": "Excel"},                          # wrong context
        {"name": "Kubernetes", "context": "work_experience", "quote": "Ran Kubernetes clusters"},   # not in the CV
    ]}


def fake_chat(facts_outputs: list[str], skills_output: str | None = None) -> Any:
    """Answers by schema: Facts outputs in order, the same Skills output for every section."""
    calls: list[tuple[str, list[dict[str, str]]]] = []

    def chat(messages: list[dict[str, str]], schema: dict[str, Any], model: str | None = None) -> llm.ChatResult:
        kind = schema["title"]
        calls.append((kind, list(messages)))
        n = sum(k == kind for k, _ in calls)
        content = facts_outputs[n - 1] if kind == "Facts" else (skills_output or json.dumps(skills()))
        return llm.ChatResult(content, 1.0, 100, 50)
    chat.calls = calls  # type: ignore[attr-defined]
    return chat


def run(facts_outputs: list[str] | None = None) -> profile.ProfileResult:
    return profile.extract_profile(CV, AS_OF, chat=fake_chat(facts_outputs or [json.dumps(facts())]))


def test_skills_are_asked_per_section() -> None:
    chat = fake_chat([json.dumps(facts())])
    profile.extract_profile(CV, AS_OF, chat=chat)
    skill_inputs = [m[-1]["content"] for k, m in chat.calls if k == "Skills"]
    assert len(skill_inputs) == 4  # header+summary, experience, education, skills
    assert any(t.startswith("Experience") for t in skill_inputs) and any(t.startswith("Skills") for t in skill_inputs)


def test_quotes_are_verified_and_context_comes_from_the_section() -> None:
    r = run()
    assert r.retries == 0 and r.dropped["skills"] == 4 and r.dropped["experience"] == 1  # 4 sections × Kubernetes
    assert {(s["name"], s["context"]) for s in r.profile["skills"]} == \
        {("window functions", "work_experience"), ("Excel", "skills_list")}
    assert "Kubernetes" not in json.dumps(r.profile) and "Ghost" not in json.dumps(r.profile)


def test_dates_and_years_are_computed_in_code() -> None:
    r = run()
    roles = {e["title"]: (e["start"], e["end"]) for e in r.profile["experience"]}
    assert roles == {"Data Analyst": ("2023-12", "present"), "Analytics Intern": ("2022-06", "2023-11")}
    # Dec 2023-Nov 2026 = 36 months full time; Jun 2022-Nov 2023 = 18 internship months at half = 9.
    assert r.profile["computed"]["total_experience_years"] == pytest.approx(45 / 12, abs=1e-4)
    assert r.profile["education"][0]["end_year"] == 2022, "a year not in the quote is replaced from the quote"


def test_date_text_not_in_the_cv_means_unknown_dates() -> None:
    f = facts()
    f["experience"][0]["dates"] = "Dec 2019 – Present"
    r = run([json.dumps(f)])
    assert r.profile["experience"][0]["start"] is None and r.dropped["experience_dates"] == 1


@pytest.mark.parametrize("text, expected", [
    ("Dec 2022 – Present", ("2022-12", "present")),
    ("Sept. 2019 to June 2021", ("2019-09", "2021-06")),
    ("03/2021 - current", ("2021-03", "present")),
    ("(2018 – 2020)", ("2018", "2020")),
    ("2019-02 – 2020-07", ("2019-02", "2020-07")),
    ("no dates here", (None, None)),
    (None, (None, None)),
])
def test_parse_dates(text: str | None, expected: tuple[str | None, str | None]) -> None:
    assert profile.parse_dates(text) == expected


@pytest.mark.parametrize("roles, years", [
    ([{"start": "2020-01", "end": "2020-12"}, {"start": "2020-07", "end": "2021-06"}], 1.5),   # overlap once
    ([{"start": "2020", "end": "2021"}], 2.0),                                                # years only
    ([{"start": "2020-01", "end": "2020-12", "internship": True},
      {"start": "2020-07", "end": "2020-12"}], 0.75),                                          # intern half, overlap full
    ([{"start": None, "end": "2020-01"}, {"start": "2022-05", "end": "2021-01"}], 0.0),        # undated / reversed
])
def test_experience_years(roles: list[dict[str, Any]], years: float) -> None:
    assert profile.experience_years(roles, AS_OF) == pytest.approx(years, abs=1e-4)


def test_cut_quote_is_accepted_only_at_the_length_limit() -> None:
    sm = profile.SectionMap("x " * 10 + "Wrote prompt templates with JSON output schemas to extract dates " * 12)
    long_cut = ("Wrote prompt templates with JSON output schemas to extract dates " * 12)[:profile.MAX_QUOTE - 2] + "schm"
    assert sm.has(long_cut)
    assert not sm.has("Wrote prompt templates with JSON output schm")


def test_invalid_output_gets_one_retry_with_the_errors() -> None:
    bad = json.dumps({**facts(), "education": [{"degree": "BSc", "level": "wizard"}]})
    chat = fake_chat([bad, json.dumps(facts())])
    r = profile.extract_profile(CV, AS_OF, chat=chat)
    assert r.retries == 1
    retry_msg = [m for k, m in chat.calls if k == "Facts"][1][-1]["content"]
    assert "education.0.level" in retry_msg and "wizard" not in retry_msg, "errors only, no echoed values"


def test_two_invalid_outputs_fail() -> None:
    with pytest.raises(profile.ProfileError, match="facts: no valid output after 2 attempts"):
        run(["{not json", '{"experience": []}'])


def test_schemas_require_every_section() -> None:
    assert set(profile.Facts.model_json_schema()["required"]) == set(profile.SECTIONS[:4])
    assert profile.Skills.model_json_schema()["required"] == ["skills"]


def test_docker_host_is_swapped_on_the_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434")
    monkeypatch.setattr(llm.Path, "exists", lambda self: False)  # not inside a container, wherever the test runs
    assert llm.base_url() == "http://127.0.0.1:11434"


# --- storage (real database, throwaway schema) ------------------------------------------------

def ingested(conn: psycopg.Connection, tmp_path: Path) -> tuple[int, int, str]:
    cv = Path(__file__).resolve().parents[1] / "data" / "cvs" / "C002.pdf"
    doc_id = ingest.ingest(conn, cv.read_bytes(), "C002.pdf", "benchmark", "C002", root=tmp_path).document_id
    return conn.execute("SELECT id, candidate_id, redacted_text FROM documents WHERE id = %s", (doc_id,)).fetchone()


def test_profile_is_stored_and_document_marked(migrated: psycopg.Connection, tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    doc_id, cand, text = ingested(migrated, tmp_path)
    fake = profile.ProfileResult({"skills": [], "computed": {}}, 0, 2.0)
    monkeypatch.setattr(extract_profiles, "extract_profile", lambda *a, **k: fake)
    assert extract_profiles.process(migrated, doc_id, cand, text, AS_OF, "fake-model") == "profiled"
    row = migrated.execute("SELECT model, prompt_version FROM candidate_profiles WHERE document_id = %s",
                           (doc_id,)).fetchone()
    assert row == ("fake-model", profile.PROMPT_VERSION)
    assert migrated.execute("SELECT status FROM documents WHERE id = %s", (doc_id,)).fetchone() == ("profiled",)


def test_failed_extraction_marks_document(migrated: psycopg.Connection, tmp_path: Path,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    doc_id, cand, text = ingested(migrated, tmp_path)

    def fail(*a: Any, **k: Any) -> None:
        raise profile.ProfileError("no valid profile after 2 attempts (x)")
    monkeypatch.setattr(extract_profiles, "extract_profile", fail)
    assert extract_profiles.process(migrated, doc_id, cand, text, AS_OF, "m") == "failed"
    status, error = migrated.execute("SELECT status, error FROM documents WHERE id = %s", (doc_id,)).fetchone()
    assert status == "failed" and error.startswith("profile extraction:")


def test_document_without_found_name_is_not_sent(migrated: psycopg.Connection, tmp_path: Path,
                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    doc_id, cand, _ = ingested(migrated, tmp_path)
    monkeypatch.setattr(extract_profiles, "extract_profile", lambda *a, **k: pytest.fail("LLM must not be called"))
    assert extract_profiles.process(migrated, doc_id, cand, "Some CV text without a name tag", AS_OF, "m") \
        == "needs_review"


def test_output_cut_at_the_token_limit_is_explained_in_the_retry() -> None:
    sent: list[str] = []

    def chat(messages: list[dict[str, str]], schema: dict[str, Any], model: str | None = None) -> llm.ChatResult:
        sent.append(messages[-1]["content"])
        if schema["title"] == "Facts" and len(sent) == 1:
            return llm.ChatResult('{"experience": [{"title": "Data', 1.0, 100, 2048, truncated=True)
        return llm.ChatResult(json.dumps(facts() if schema["title"] == "Facts" else skills()), 1.0, 100, 50)

    r = profile.extract_profile(CV, AS_OF, chat=chat)
    assert r.retries == 1 and f"output cut at {llm.MAX_OUTPUT_TOKENS} tokens" in sent[1]
