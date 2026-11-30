# ADR 0004: Ingestion, text extraction and redaction

- **Status:** Accepted
- **Date:** 2026-11-30
- **Phase:** 5

## Context

Before any LLM reads a CV, protected and identifying attributes must be removed (brief §5). Files
arrive from Gmail later (Phase 12), so ingestion must be idempotent and record a status per file.
The 50 benchmark CVs all contain a name, email and phone; 37 contain links and 12 contain a
"Personal details" block (date of birth, nationality, marital status).

## Decisions

### 1. Pipeline and status
`src/recruiter/ingest.py`: size check (10 MB) → SHA-256 → already ingested? return it → store the
original under `storage/cvs/<hash>` (never named after the candidate) → extract → redact → one
`documents` row with status `extracted`, or `failed` with a reason. A failed file can be
re-ingested and its row is updated. Each successful document creates a candidate (one CV, one
candidate in v1). For now there is a CLI only; the API endpoint comes with n8n in Phase 12.

### 2. Extraction with pypdf + python-docx
The file type is decided by its first bytes, not its name. Encrypted PDFs, corrupt files, zip
bombs and files without a text layer are refused with a storable reason. No OCR in v1.
*Alternatives:* PyMuPDF (faster and more accurate, but AGPL); docling or unstructured (good layout
handling, but heavy).

### 3. Rule-based redaction, no model
`src/recruiter/redact.py`:
- Labelled personal lines are removed: date of birth, age, gender, nationality, marital status,
  religion, place of birth, name, address and location.
- Emails, URLs and phone numbers become `[EMAIL]`, `[URL]` and `[PHONE]`.
- The name and the location are read from the header (the top of the first page, before the first
  section heading). They are replaced everywhere by `[NAME]` and `[LOCATION]`. Each part of the
  name, and the city on its own, are also replaced.
- A native-language marker becomes "(fluent)". "German (native)" hints at nationality, but the
  language can be a job requirement, so the skill is kept (owner's decision).
- If no name is found, the result is flagged `name_not_found` and a warning is logged; the code
  does not guess.

*Alternatives:* Presidio or spaCy NER (better on free text, but a model of hundreds of MB, and it
often mistakes company and university names for people); an LLM (rejected: it would see the raw
personal data, which the rule forbids).

### 4. Only redacted text is stored
As decided in ADR 0003. The original file stays on disk in `storage/` (git-ignored).

## Verification

`eval/redaction_check.py` compares the redacted text of the 50 CVs with ground truth taken from
the CV sources (`datagen/cv_src`), not from the redactor's own patterns:

| Measure | First run | Final |
|---|---|---|
| Leaked values (name, name parts, email, phone, links, location, city, personal details) | 19 | **0** |
| Evidence quotes broken by redaction | 0 / 694 | **0 / 694** |

The first run found two bugs: hyphenated or apostrophe names (Al-Mutairi, O'Connor) were not
matched, and a one-word location ("Singapore") was missed. Five native-language markers were also
reported, which led to the "(fluent)" rule.

The full ingestion of the benchmark into the real database gave 50 extracted documents, 0 failures,
and 50 duplicates on a second run. A check of the stored text found no leaked names, emails or
phones. Unit tests (`tests/test_redact.py`, `test_extract.py`, `test_ingest.py`) cover shapes the
benchmark does not contain: labelled names, other phone formats, `DOB:` and `Sex:` lines, extra
pages, bad and encrypted files, duplicates and retries.

## Limitations

- **The rules were tuned on the same 50 CVs they were measured on**, so the 0 is optimistic. Real
  CVs will have shapes these rules do not cover.
- Employer locations in other places are kept as work history. A university named after the
  candidate's city is redacted ("National University of [LOCATION]").
- Replacing each part of the name everywhere can remove an ordinary word that happens to be a
  name, such as "Park" or "Will". No evidence quote was broken on the benchmark.
- Not handled: gendered pronouns, and schools or organisations that imply gender, religion or
  ethnicity.
- Re-sent CVs with different bytes (for example a re-export) are not detected as duplicates.
- `documents.filename` may contain the candidate's name. It is never sent to an LLM.
- The retention policy (deleting originals after N days) is not implemented yet (Phase 13).

## Consequences

- Phase 7 must not send a document flagged `name_not_found` to the LLM without a human check.
- The redaction rules are code, so any change is measured again with `eval/redaction_check.py`.
