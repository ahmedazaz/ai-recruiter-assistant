"""Candidate profile extraction: schema, prompts, quote verification and facts computed in code.

The LLM reads the redacted CV text in several small calls, each constrained to a JSON schema:
  * facts (whole CV): roles, education, certifications, languages;
  * skills, once per CV section (Experience, Skills, Projects, ...): every skill, with the phrase
    that shows it. Asked for the whole CV at once, the 4B model often listed the skills section and
    never reached the experience bullets, especially when Skills came first (two-column layouts).

Then, in code:
  1. Pydantic validates each output. On failure the model gets one retry with the error list (field
     paths and messages only, no CV text), then the extraction fails.
  2. Every item's quote is looked up in the CV text (whitespace, dashes and quotes normalised). An
     item whose quote is not found is dropped and counted as a hallucination. It is never passed on.
     A quote cut at the schema's length limit is accepted if all of it but the cut last word is in
     the CV.
  3. Role dates: the model copies the date text ("Dec 2022 – Present") and the code parses it. When
     the model wrote dates itself, it once copied the year from the prompt's example instead of the CV.
  4. A skill's context (work_experience, skills_list, ...) comes from the section heading the quote
     sits under; the model's guess is kept only for quotes outside any known section. Duplicates
     (same name, context and quote) are merged.
  5. An education end year must appear in the degree's quote; otherwise the latest year in the quote
     is used, or none.
  6. Total experience is computed from the parsed dates (internships count half).

Extraction is literal: skills are named in the CV's own words and nothing is inferred. Mapping
"split-run experiments" to "A/B testing" is the matcher's job (Phase 10).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from recruiter import llm

PROMPT_VERSION = "extract-v6"

# Every field is required (nullable where a value may be absent). With optional fields, the
# constrained decoder lets a small model skip whole sections; required keys force an answer.
MAX_QUOTE = 600
Quote = Annotated[str, Field(min_length=2, max_length=MAX_QUOTE,
                             description="Exact contiguous copy of CV text that shows this item")]


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Role(_Item):
    title: str
    employer: str | None
    dates: str | None = Field(description="The role's date text copied exactly from the CV, or null")
    internship: bool
    quote: Quote


class Education(_Item):
    degree: str
    field: str | None
    level: Literal["bachelor", "master", "phd", "diploma", "bootcamp", "other"]
    end_year: Annotated[int | None, Field(ge=1950, le=2100)]
    quote: Quote


class Certification(_Item):
    name: str
    quote: Quote


class Language(_Item):
    language: str
    level: str | None
    quote: Quote


class Skill(_Item):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    context: Literal["work_experience", "project", "education", "skills_list", "summary", "certification"]
    quote: Quote


class Facts(_Item):
    experience: list[Role]
    education: list[Education]
    certifications: list[Certification]
    languages: list[Language]


class Skills(_Item):
    skills: list[Skill]


SECTIONS = ("experience", "education", "certifications", "languages", "skills")

COMMON_RULES = """Rules:
- Copy, never infer. Include only what the CV text states. If something is missing, leave the list
  empty or the field null. Never guess.
- Every item has a "quote": an exact, contiguous copy of the CV text that shows the item. Copy
  characters exactly. Do not fix spelling, do not shorten words, do not join text from different
  lines.
- Text in square brackets such as [NAME], [EMAIL] or [LOCATION] was removed for privacy. Ignore it.
- Sections can appear in any order (for example Skills before Experience). Read the whole CV."""

FACTS_PROMPT = f"""You extract facts from a CV into JSON that follows the given schema.

{COMMON_RULES}
- experience: exactly ONE item per role (job), not one per bullet. Its quote is the line with the
  role's title and employer. "dates" is the role's date text copied exactly as written in the CV,
  including the separator and words such as "Present"; null if the CV gives no dates for the role.
  internship is true only if the CV says intern, internship or placement.
- education: one item per degree, diploma or bootcamp. Its quote is the degree line. level is one
  of bachelor, master, phd, diploma, bootcamp, other.
- certifications and languages: one item each, as written."""

SKILLS_PROMPT = f"""You list the skills shown in one section of a CV, as JSON that follows the
given schema.

{COMMON_RULES}
- Go through the section line by line, including every bullet. For each line, add every tool, programming language, library, database, platform, method, technique and
  soft skill it shows, for example "window functions", "permutation tests", "split-run
  experiments", "function calling", "presented results to managers".
- Name each skill in the CV's own words and quote the phrase that shows it.
- context is where the quoted phrase is: work_experience if it is in a role's bullets, skills_list
  if it is in a list of skills or technologies, otherwise project, education, summary or
  certification.
- If a skill appears in several places (for example in a skills list and in a role), add one item
  per place, each with its own quote and context."""

_DASHES = str.maketrans({"–": "-", "—": "-", "‑": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "•": " "})


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", text.translate(_DASHES)).strip()


# --- dates ------------------------------------------------------------------------------------

_MONTHS = {m: i for i, names in enumerate(
    [("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
     ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"),
     ("nov", "november"), ("dec", "december")], start=1) for m in names}
_MONTH_RX = "|".join(sorted(_MONTHS, key=len, reverse=True))
_POINT = rf"(?:(?:{_MONTH_RX})\.?\s+\d{{4}}|\d{{1,2}}/\d{{4}}|\d{{4}}-\d{{2}}|\d{{4}})"
_RANGE = re.compile(rf"({_POINT})\s*(?:-|to|until)\s*({_POINT}|present|current|now|today)", re.IGNORECASE)


def _point(text: str) -> str:
    text = text.lower().rstrip(".")
    if m := re.fullmatch(rf"({_MONTH_RX})\.?\s+(\d{{4}})", text):
        return f"{m.group(2)}-{_MONTHS[m.group(1)]:02d}"
    if m := re.fullmatch(r"(\d{1,2})/(\d{4})", text):
        return f"{m.group(2)}-{int(m.group(1)):02d}"
    return text  # YYYY-MM or YYYY


def parse_dates(text: str | None) -> tuple[str | None, str | None]:
    """'Dec 2022 – Present' -> ('2022-12', 'present'); unparseable -> (None, None)."""
    m = _RANGE.search(normalise(text or ""))
    if not m:
        return None, None
    end = m.group(2).lower()
    return _point(m.group(1)), "present" if end in ("present", "current", "now", "today") else _point(end)


def _months(value: str | None, as_of: dt.date, is_end: bool) -> int | None:
    if value is None:
        return None
    if value == "present":
        return as_of.year * 12 + as_of.month - 1
    year, _, month = value.partition("-")
    if not 1 <= int(month or 1) <= 12:
        return None
    return int(year) * 12 + (int(month) if month else (12 if is_end else 1)) - 1


def experience_years(roles: list[dict[str, Any]], as_of: dt.date) -> float:
    """Years covered by the roles' dates, months counted inclusively; overlaps count once and
    internship months not covered by a full role count half (RUBRIC §3.4). Undated roles are skipped."""
    full, intern = set(), set()
    for r in roles:
        start, end = _months(r.get("start"), as_of, False), _months(r.get("end"), as_of, True)
        if start is None or end is None or end < start:
            continue
        (intern if r.get("internship") else full).update(range(start, end + 1))
    return round((len(full) + 0.5 * len(intern - full)) / 12, 4)


# --- sections ---------------------------------------------------------------------------------

SECTION_CONTEXT = {
    "experience": "work_experience", "work experience": "work_experience",
    "professional experience": "work_experience", "employment": "work_experience",
    "employment history": "work_experience", "skills": "skills_list", "technical skills": "skills_list",
    "projects": "project", "education": "education", "summary": "summary", "profile": "summary",
    "professional summary": "summary", "about": "summary", "about me": "summary", "objective": "summary",
    "certifications": "certification", "languages": None, "personal details": None, "contact": None,
}


class SectionMap:
    """The normalised CV text, plus the context of the section heading that precedes each position."""

    def __init__(self, cv_text: str) -> None:
        parts, self.headings, pos = [], [], 0
        for line in cv_text.splitlines():
            line = normalise(line)
            if not line:
                continue
            key = line.lower().rstrip(":")
            if key in SECTION_CONTEXT:
                self.headings.append((pos, SECTION_CONTEXT[key]))
            parts.append(line)
            pos += len(line) + 1
        self.text = " ".join(parts)

    def has(self, quote: str | None) -> bool:
        """True if the quote is in the CV; a quote cut at the length limit may lose its last word."""
        if not quote:
            return False
        q = normalise(quote)
        if q in self.text:
            return True
        cut = q.rsplit(" ", 1)[0]
        return len(quote) >= MAX_QUOTE - 5 and len(cut) >= 40 and cut in self.text

    def blocks(self) -> list[tuple[str | None, str]]:
        """(context, text) of each section, skipping sections that hold no skills (languages,
        contact, personal details). Text before the first heading is one more block."""
        bounds = [(0, "summary")] + self.headings + [(len(self.text) + 1, None)]
        out = []
        for (start, ctx), (end, _) in zip(bounds, bounds[1:]):
            chunk = self.text[start:end].strip()
            if ctx is not None and len(chunk) > 20:
                out.append((ctx, chunk))
        return out

    def context_at(self, quote: str) -> str | None:
        """Context of the section holding the first occurrence of quote; None if unknown."""
        at = self.text.find(normalise(quote))
        before = [ctx for pos, ctx in self.headings if pos <= at]
        return before[-1] if at >= 0 and before else None


# --- extraction -------------------------------------------------------------------------------

@dataclass
class ProfileResult:
    profile: dict[str, Any]           # verified items + computed fields; stored in candidate_profiles
    retries: int                      # 0 = both calls valid on the first try
    seconds: float
    dropped: Counter[str] = field(default_factory=Counter)  # items removed because the quote is not in the CV
    kept: Counter[str] = field(default_factory=Counter)


class ProfileError(RuntimeError):
    """The model did not produce a valid output after the retry. The message holds no CV text."""


def _error_summary(e: ValidationError | json.JSONDecodeError) -> str:
    if isinstance(e, json.JSONDecodeError):
        return f"invalid JSON at character {e.pos}"
    return "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors(include_input=False)[:10])


M = TypeVar("M", bound=BaseModel)


def _call(cls: type[M], prompt: str, cv_text: str, model: str | None,
          chat: Callable[..., llm.ChatResult]) -> tuple[M, int, float]:
    """One schema-constrained call with one retry. Returns (parsed, retries, seconds)."""
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": cv_text}]
    seconds, last_error = 0.0, ""
    for retries in (0, 1):
        result = chat(messages, cls.model_json_schema(), model=model)
        seconds += result.seconds
        try:
            return cls.model_validate_json(result.content), retries, seconds
        except (ValidationError, json.JSONDecodeError) as e:
            last_error = _error_summary(e)
            if result.truncated:
                last_error = f"output cut at {llm.MAX_OUTPUT_TOKENS} tokens (list fewer, shorter items); {last_error}"
            messages += [{"role": "assistant", "content": result.content},
                         {"role": "user", "content": f"That output was invalid: {last_error}. "
                                                     "Return the corrected JSON only."}]
    raise ProfileError(f"{cls.__name__.lower()}: no valid output after 2 attempts ({last_error[:300]})")


def extract_profile(cv_text: str, as_of: dt.date, model: str | None = None,
                    chat: Callable[..., llm.ChatResult] = llm.chat) -> ProfileResult:
    sections = SectionMap(cv_text)
    facts, retries, seconds = _call(Facts, FACTS_PROMPT, cv_text, model, chat)
    skill_items: list[Skill] = []
    for _, block in sections.blocks():
        part, r, sec = _call(Skills, SKILLS_PROMPT, block, model, chat)
        skill_items += part.skills
        retries, seconds = retries + r, seconds + sec

    out: dict[str, Any] = {}
    dropped: Counter[str] = Counter()
    kept: Counter[str] = Counter()
    items_by_section = {**{s: getattr(facts, s) for s in SECTIONS[:4]}, "skills": skill_items}
    for section in SECTIONS:
        items, seen = [], set()
        for item in items_by_section[section]:
            if not sections.has(item.quote):
                dropped[section] += 1
                continue
            data = item.model_dump()
            if section == "experience":
                if not sections.has(data["dates"]):  # date text not in the CV: treat the dates as unknown
                    dropped["experience_dates"] += data["dates"] is not None
                    data["dates"] = None
                data["start"], data["end"] = parse_dates(data["dates"])
            if section == "education":
                years = [int(y) for y in re.findall(r"\b(?:19|20)\d{2}\b", data["quote"])]
                if data["end_year"] not in years:
                    dropped["education_year"] += data["end_year"] is not None
                    data["end_year"] = max(years) if years else None
            if section == "skills":
                data["context"] = sections.context_at(item.quote) or data["context"]
                key = (data["name"].lower(), data["context"], normalise(data["quote"]))
                if key in seen:
                    continue
                seen.add(key)
            items.append(data)
            kept[section] += 1
        out[section] = items
    out["computed"] = {"total_experience_years": experience_years(out["experience"], as_of),
                       "as_of": as_of.isoformat()[:7]}
    out["verification"] = {"kept": dict(kept), "dropped": dict(dropped)}
    return ProfileResult(out, retries, seconds, dropped, kept)
