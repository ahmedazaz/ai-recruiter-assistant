"""Strip protected and identifying attributes from CV text before any LLM sees it (brief §5).

Rule-based, no model involved (an LLM must never see the raw text):
  * labelled personal lines are removed entirely: date of birth, age, gender, nationality,
    marital status, religion, place of birth, name, address, location;
  * a native-language marker becomes "(fluent)": "German (native)" hints at nationality, but the
    language itself can be a job requirement, so the skill is kept and only the hint is removed;
  * emails, URLs and phone numbers become [EMAIL], [URL], [PHONE];
  * the candidate's name, taken from the header, becomes [NAME] everywhere;
  * the candidate's location, taken from the header, becomes [LOCATION] everywhere
    (employer locations in other places are kept: they are work history).

The header is the top of the first page, before the first section heading. Photos never reach
this point because only text is extracted. Results are measured on the benchmark by
eval/redaction_check.py (leaks and broken evidence).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

HEADINGS = {
    "summary", "profile", "professional summary", "about", "about me", "objective", "experience",
    "work experience", "professional experience", "employment", "employment history", "education",
    "skills", "technical skills", "certifications", "projects", "languages", "publications",
    "personal details", "personal information", "interests", "awards",
}
TITLE_LINES = {"curriculum vitae", "resume", "résumé", "cv", "contact", "contact details"}
MAX_HEADER_LINES = 15

PERSONAL_LINE = re.compile(
    r"^[ \t•\-]*(?:date of birth|d\.?o\.?b\.?|born|age|gender|sex|nationality|citizenship|"
    r"marital status|religion|place of birth|full name|name|address|location)[ \t]*[:–-].*$",
    re.IGNORECASE | re.MULTILINE,
)
NATIVE = re.compile(r"\((?:native(?: speaker)?|mother tongue|first language)\)", re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Scheme or www, or a bare domain with a path (a bare "Booking.com" is a company, not a link).
URL = re.compile(
    r"\b(?:https?://|www\.)[^\s,;)]*[^\s.,;)]"
    r"|\b[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|io|dev|me|co|ai|app|info|eu|uk)/[^\s,;)]*[^\s.,;)]"
)
PHONE = re.compile(r"(?<![\w/])\+?\(?\d[\d \t().-]{7,}\d(?![\w/])")
MIN_PHONE_DIGITS = 9  # keeps year ranges such as 2019-2021 (8 digits) out

WORD = r"[^\W\d_](?:[^\W\d_]|['’.-])*"  # a letter, then letters or ' ’ . - (O'Connor, Al-Farsi)
NAME_LINE = re.compile(rf"^{WORD}(?: {WORD}){{1,3}}$")
PLACE = re.compile(rf"^{WORD}(?: {WORD})*(?:, ?{WORD}(?: {WORD})*)*$")
SEPARATORS = re.compile(r"\s+[·|•]\s+|\s{3,}")


@dataclass(frozen=True)
class Redacted:
    pages: list[str]
    counts: Counter[str] = field(default_factory=Counter)  # what was removed, never the values

    @property
    def text(self) -> str:
        return "\n".join(self.pages)


def _header_lines(first_page: str) -> list[str]:
    lines = []
    for line in first_page.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.lower().rstrip(":") in HEADINGS or len(lines) >= MAX_HEADER_LINES:
            break
        lines.append(line)
    return lines


def find_name(header: list[str], text: str) -> str | None:
    labelled = re.search(r"^[ \t]*(?:full name|name)[ \t]*:[ \t]*(.+)$", text, re.IGNORECASE | re.MULTILINE)
    if labelled:
        return labelled.group(1).strip()
    for line in header:
        if line.lower().rstrip(":") in TITLE_LINES:
            continue
        words = line.split()
        if NAME_LINE.match(line) and all(w[0].isupper() for w in words):
            return line
        return None  # the first real header line is not a name: do not guess further down
    return None


def find_locations(header: list[str], text: str, name: str | None) -> list[str]:
    """Labelled locations, plus plain place-like segments of the header's contact lines.

    A contact line is one with an email or a phone number; on it, a segment made only of words
    ("Singapore", "Kraków, Poland") is the location. Elsewhere in the header, only the
    "City, Country" shape counts, so a headline such as "Data Analyst" is never taken.
    """
    found = [m.group(1).strip() for m in re.finditer(
        r"^[ \t]*(?:location|address)[ \t]*:[ \t]*(.+)$", text, re.IGNORECASE | re.MULTILINE)]
    for line in header:
        contact = bool(EMAIL.search(line) or _has_phone(line))
        for seg in SEPARATORS.split(line):
            seg = seg.strip()
            if seg == name or not PLACE.match(seg) or seg.lower() in TITLE_LINES:
                continue
            if contact or "," in seg:
                found.append(seg)
    return found


def _has_phone(text: str) -> bool:
    return any(sum(c.isdigit() for c in m.group()) >= MIN_PHONE_DIGITS for m in PHONE.finditer(text))


def _whole(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)")


def redact(pages: list[str]) -> Redacted:
    """Redact every page with rules learned from the header of the first page."""
    full = "\n".join(pages)
    header = _header_lines(pages[0] if pages else "")
    name = find_name(header, full)
    locations = find_locations(header, full, name)

    # (label, pattern) pairs applied in order: emails and URLs first, because they often contain the name.
    rules: list[tuple[str, re.Pattern[str]]] = [("email", EMAIL), ("url", URL)]
    terms: list[tuple[str, str]] = []
    for loc in locations:
        terms.append(("location", loc))
        city = loc.split(",")[0].strip()
        if city != loc:
            terms.append(("location", city))
    if name:
        terms.append(("name", name))
        terms += [("name", part) for part in name.split() if len(part) >= 3]
    terms.sort(key=lambda t: -len(t[1]))  # longest first, so "Kraków, Poland" goes before "Kraków"

    counts: Counter[str] = Counter()
    if not name:
        counts["name_not_found"] = 1  # the caller must not treat this text as fully redacted
    out = []
    for page in pages:
        page, n = PERSONAL_LINE.subn("", page)
        counts["personal_line"] += n
        page, n = NATIVE.subn("(fluent)", page)
        counts["native_marker"] += n
        for label, rx in rules:
            page, n = rx.subn(f"[{label.upper()}]", page)
            counts[label] += n

        def phone(m: re.Match[str]) -> str:
            if sum(c.isdigit() for c in m.group()) < MIN_PHONE_DIGITS:
                return m.group()
            counts["phone"] += 1
            return "[PHONE]"
        page = PHONE.sub(phone, page)

        for label, term in terms:
            page, n = _whole(term).subn(f"[{label.upper()}]", page)
            counts[label] += n
        out.append(page)
    return Redacted(out, +counts)
