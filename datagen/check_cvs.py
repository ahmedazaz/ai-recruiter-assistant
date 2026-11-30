"""Validate CV sources against their hidden specs (Phase 3).

For every spec in eval/gold/cv_specs/, checks the matching datagen/cv_src/ file:
  * the spec agrees with eval/gold/assignment.csv and the persona matches the CV;
  * contacts are fictional (@example.com, +44 7700 900xxx reserved range);
  * every evidence quote appears verbatim at the path it points to;
  * experience years recomputed from dates match the spec;
  * forbidden terms (`must_not_contain`) never appear in the CV;
  * hard-case invariants hold (synonym, missing_info, contradiction, keyword_stuffing);
  * verdict keys match the gold requirements of the target job;
  * the intended label is consistent with the rubric applied to the verdicts.

Usage:
    uv run datagen/check_cvs.py            # all specs
    uv run datagen/check_cvs.py C043 C011  # selected CVs
"""

from __future__ import annotations

import csv
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC_DIR = ROOT / "eval" / "gold" / "cv_specs"
SRC_DIR = ROOT / "datagen" / "cv_src"
GOLD_JOBS = ROOT / "eval" / "gold" / "job_requirements"
ASSIGNMENT = ROOT / "eval" / "gold" / "assignment.csv"

VERDICTS = {"met", "not_met", "unknown"}
# explicit: used and named in experience/projects; paraphrased: used but described in other words;
# listed_only: only in the skills list; coursework: only in education details.
STRENGTHS = {"explicit", "paraphrased", "listed_only", "coursework"}
LEVEL_LABEL = {"strong": 3, "good": 2, "weak": 1, "none": 0}
EMPLOYMENT_WEIGHT = {"full_time": 1.0, "academic": 1.0, "internship": 0.5, "part_time": 0.5, "freelance": 0.5}
# Core requirement IDs per job, mirroring eval/labels/RUBRIC.md.
CORE = {"J1": {"J1-R2", "J1-R3", "J1-R4"}, "J2": {"J2-R2", "J2-R3", "J2-R4"}, "J3": {"J3-R2", "J3-R3", "J3-R5"}}
META_KEYS = {"cv_id", "employment_type"}
EVIDENCE_SECTIONS = ("summary", "experience", "projects", "education", "certifications")

log = logging.getLogger("check_cvs")
PATH_TOKEN = re.compile(r"([^.\[\]]+)|\[(\d+)\]")


def resolve(cv: dict[str, Any], path: str) -> str:
    """Resolve a path such as 'experience[0].bullets[2]' or 'skills.Data & Messaging' to text."""
    node: Any = cv
    for key, index in PATH_TOKEN.findall(path):
        node = node[int(index)] if index else node[key]
    return text_of(node)


def text_of(node: Any) -> str:
    """Flatten any YAML node into one string, skipping metadata keys."""
    if isinstance(node, dict):
        return "\n".join(text_of(v) for k, v in node.items() if k not in META_KEYS)
    if isinstance(node, list):
        return "\n".join(text_of(v) for v in node)
    return "" if node is None else str(node)


def contains_term(text: str, term: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None


def months(start: str, end: str, as_of: str) -> int:
    """Inclusive month count between 'YYYY-MM' dates; 'present' means as_of."""
    end = as_of if end == "present" else end
    (sy, sm), (ey, em) = (map(int, start.split("-")), map(int, end.split("-")))
    return (ey * 12 + em) - (sy * 12 + sm) + 1


def experience_years(cv: dict[str, Any], roles: list[int] | None, as_of: str) -> float:
    jobs = cv.get("experience", [])
    picked = range(len(jobs)) if roles is None else roles
    total = sum(months(jobs[i]["start"], jobs[i]["end"], as_of) * EMPLOYMENT_WEIGHT[jobs[i]["employment_type"]]
                for i in picked)
    return total / 12


def rubric_label(job_id: str, verdicts: dict[str, dict[str, Any]]) -> int | None:
    """Apply the rubric's mechanical part. Returns 3 or 2, or None for 'at most 1'."""
    required = [k for k in verdicts if "-R" in k]
    preferred_met = sum(1 for k, v in verdicts.items() if "-P" in k and v["verdict"] == "met")
    req_missing = [k for k in required if verdicts[k]["verdict"] != "met"]
    if any(k in CORE[job_id] for k in req_missing):
        return None
    if not req_missing and preferred_met >= 2:
        return 3
    if len(req_missing) <= 1:
        return 2
    return None


def check(spec: dict[str, Any], cv: dict[str, Any], assignment: dict[str, dict[str, str]]) -> list[str]:
    err: list[str] = []
    cid = spec["cv_id"]
    a = spec["assignment"]
    as_of = spec["as_of"]
    full = text_of(cv)
    evidence = "\n".join(text_of(cv.get(s)) for s in EVIDENCE_SECTIONS)

    # Assignment and persona
    row = assignment.get(cid)
    if row is None or any(str(a[k]) != row[k] for k in row if k != "cv_id"):
        err.append("spec.assignment differs from assignment.csv")
    if spec["persona"]["name"] != cv["name"]:
        err.append("persona name differs from CV name")
    if spec["persona"]["gender"] != a["gender"]:
        err.append("persona gender differs from assignment")
    if not cv["contact"]["email"].endswith("@example.com"):
        err.append("email is not @example.com")
    if not cv["contact"]["phone"].startswith("+44 7700 900"):
        err.append("phone is not in the fictional +44 7700 900xxx range")

    def verify(where: str, quote: str, label: str) -> None:
        try:
            text = resolve(cv, where)
        except (KeyError, IndexError, TypeError):
            err.append(f"{label}: path not found: {where}")
            return
        if quote not in text:
            err.append(f"{label}: quote not at {where}: {quote!r}")

    # Evidence quotes
    truth = spec["truth"]
    for s in truth["skills"]:
        verify(s["where"], s["quote"], f"skill {s['name']}")
        if s["strength"] not in STRENGTHS:
            err.append(f"skill {s['name']}: unknown strength {s['strength']!r}")
        if s["strength"] == "listed_only" and not s["where"].startswith("skills."):
            err.append(f"skill {s['name']}: listed_only evidence must point into skills")
        if s["strength"] == "coursework" and not s["where"].startswith("education"):
            err.append(f"skill {s['name']}: coursework evidence must point into education")

    # Experience years
    total = experience_years(cv, None, as_of)
    if abs(total - truth["total_experience_years"]) > 0.01:
        err.append(f"total years: dates give {total:.4f}, spec says {truth['total_experience_years']}")
    rel = truth["relevant_experience"]
    rel_years = experience_years(cv, rel["roles"], as_of)
    if abs(rel_years - rel["years"]) > 0.01:
        err.append(f"relevant years: dates give {rel_years:.4f}, spec says {rel['years']}")

    # Forbidden terms
    for term in spec.get("must_not_contain", []):
        if contains_term(full, term):
            err.append(f"forbidden term present: {term!r}")

    # Verdicts vs gold requirements of the target job
    job = a["target_job"]
    verdicts: dict[str, dict[str, Any]] = spec.get("verdicts") or {}
    if job != "-":
        gold = json.loads((GOLD_JOBS / f"{job}.json").read_text())
        cats = {r["id"]: r["category"] for r in gold["requirements"]}
        if set(verdicts) != set(cats):
            err.append(f"verdict keys differ from {job} gold: missing {sorted(set(cats) - set(verdicts))}, "
                       f"extra {sorted(set(verdicts) - set(cats))}")
        for rid, v in verdicts.items():
            if v.get("verdict") not in VERDICTS:
                err.append(f"{rid}: bad verdict {v.get('verdict')!r}")
            if v.get("verdict") == "met" and cats.get(rid) != "experience" and not v.get("quote"):
                err.append(f"{rid}: met without a quote")
            if v.get("quote"):
                verify(v.get("where", ""), v["quote"], rid)
        if set(verdicts) == set(cats):
            mech = rubric_label(job, verdicts)
            intended = spec["intended_labels"][job]
            if mech is not None and mech != intended:
                err.append(f"rubric gives {mech} from the verdicts, intended label is {intended}")
            if mech is None and intended > 1:
                err.append(f"rubric caps at 1 (core missing or 2+ required missing), intended is {intended}")

    # Intended labels
    if set(spec["intended_labels"]) != {"J1", "J2", "J3"}:
        err.append("intended_labels must cover J1, J2, J3")
    if job != "-" and spec["intended_labels"][job] != LEVEL_LABEL[a["level"]]:
        err.append(f"intended label for {job} does not match level {a['level']}")
    if job == "-" and any(spec["intended_labels"].values()):
        err.append("irrelevant CV must have intended label 0 for every job")

    # Hard-case invariants
    hc = a["hard_case"]
    if hc in ("synonym", "missing_info") and not spec.get("must_not_contain"):
        err.append(f"{hc}: must_not_contain must list the avoided terms")
    if hc == "missing_info":
        for rid in spec.get("missing", {}).get("requirement_ids", []) or ["<none>"]:
            if verdicts.get(rid, {}).get("verdict") != "unknown":
                err.append(f"missing_info: {rid} must be 'unknown'")
    if hc == "contradiction":
        claims = truth.get("claims") or []
        if not claims:
            err.append("contradiction: no claims listed")
        for c in claims:
            verify(c["where"], c["quote"], f"claim {c['field']}")
            if c["field"] == "experience_years" and c["claimed"] - c["actual"] < 1:
                err.append("contradiction: claimed years must exceed actual by at least 1")
    if hc == "keyword_stuffing":
        st = spec.get("stuffing", {})
        n_skills = sum(len(v) for v in cv.get("skills", {}).values())
        if n_skills < st.get("min_skills_listed", 30):
            err.append(f"keyword_stuffing: only {n_skills} skills listed")
        for term in st.get("listed_only_required_terms", []):
            if contains_term(evidence, term):
                err.append(f"keyword_stuffing: {term!r} has evidence outside the skills list")

    return err


PARAPHRASE_MIN_SHARE = 0.40


def paraphrased_requirements(spec: dict[str, Any]) -> list[str]:
    """Met target-job SKILL requirements whose evidence quote contains none of the gold `any_of` terms.

    Only `skill` items count: a degree written as "BSc Computer Science" or a retailer's company
    name is ordinary wording, not a paraphrase that tests semantic matching.
    """
    job = spec["assignment"]["target_job"]
    if job == "-":
        return []
    gold = json.loads((GOLD_JOBS / f"{job}.json").read_text())
    any_of = {r["id"]: r.get("any_of", []) for r in gold["requirements"] if r["category"] == "skill"}
    return [rid for rid, v in (spec.get("verdicts") or {}).items()
            if v.get("verdict") == "met" and v.get("quote") and any_of.get(rid)
            and not any(contains_term(v["quote"], t) for t in any_of[rid])]


def dataset_checks(specs: dict[str, dict[str, Any]], cvs: dict[str, dict[str, Any]],
                   assignment: dict[str, dict[str, str]]) -> list[str]:
    """Checks that only make sense over the whole benchmark."""
    err: list[str] = []
    expected = set(assignment)
    for name, have in (("spec", set(specs)), ("CV source", set(cvs))):
        if have != expected:
            err.append(f"{name} files: missing {sorted(expected - have)}, extra {sorted(have - expected)}")

    for field in ("name", "email", "phone"):
        values = [cv["name"] if field == "name" else cv["contact"][field] for cv in cvs.values()]
        dupes = sorted({v for v in values if values.count(v) > 1})
        if dupes:
            err.append(f"duplicate {field}s: {dupes}")

    para = {cid: paraphrased_requirements(s) for cid, s in specs.items()}
    share = sum(bool(v) for v in para.values()) / max(len(specs), 1)
    log.info("paraphrase share: %d/%d CVs (%.0f%%) evidence at least one requirement without JD terms",
             sum(bool(v) for v in para.values()), len(specs), 100 * share)
    if share < PARAPHRASE_MIN_SHARE:
        err.append(f"paraphrase share {share:.0%} is below the {PARAPHRASE_MIN_SHARE:.0%} target (brief Q10)")

    dist: dict[str, dict[int, int]] = {j: {} for j in ("J1", "J2", "J3")}
    for s in specs.values():
        for j, lab in s["intended_labels"].items():
            dist[j][lab] = dist[j].get(lab, 0) + 1
    for j, d in dist.items():
        log.info("intended label distribution %s: %s", j, dict(sorted(d.items())))
    return err


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with ASSIGNMENT.open() as f:
        assignment = {r["cv_id"]: r for r in csv.DictReader(f)}

    wanted = set(argv)
    specs = [p for p in sorted(SPEC_DIR.glob("C*.yaml")) if not wanted or p.stem in wanted]
    if not specs:
        log.error("no specs found")
        return 1

    failed = 0
    loaded_specs: dict[str, dict[str, Any]] = {}
    loaded_cvs: dict[str, dict[str, Any]] = {}
    for path in specs:
        spec = yaml.safe_load(path.read_text())
        loaded_specs[path.stem] = spec
        src = SRC_DIR / f"{path.stem}.yaml"
        if not src.exists():
            log.error("❌ %s: missing CV source %s", path.stem, src.relative_to(ROOT))
            failed += 1
            continue
        cv = yaml.safe_load(src.read_text())
        loaded_cvs[path.stem] = cv
        errors = check(spec, cv, assignment)
        failed += bool(errors)
        log.info("%s %s: %s", "✅" if not errors else "❌", path.stem,
                 "ok" if not errors else f"{len(errors)} error(s)")
        for e in errors:
            log.error("     - %s", e)

    log.info("\n%d/%d CVs valid", len(specs) - failed, len(specs))

    if not wanted:  # whole-dataset checks only on a full run
        log.info("\n== Dataset checks ==")
        ds_errors = dataset_checks(loaded_specs, loaded_cvs, assignment)
        for e in ds_errors:
            log.error("❌ %s", e)
        log.info("%s dataset checks", "✅ passed" if not ds_errors else "❌ failed")
        failed += bool(ds_errors)

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
