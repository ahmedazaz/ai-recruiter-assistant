# ADR 0013: An n8n upload form as the tested intake; Gmail deferred

- **Status:** Accepted
- **Date:** 2026-12-10
- **Phase:** 12d

## Context

Phase 12 was defined as "email in, Telegram report out". The Gmail workflow (ADR 0011) is built
and its Code node is tested, but running it end to end needs an App Password and an inbox with no
unread mail that is not a CV. The workflow marks every unread email as read, so it cannot safely
run against the owner's personal inbox. Testing Gmail end to end therefore needs a separate test
account.

## Decision

Phase 12 is closed with an **n8n Form** as the tested intake: `n8n/workflows/cv_form.json`.

- Form Trigger: one required file (`.pdf`, `.docx`) and checkboxes for J1–J3. No box ticked means
  every open job, which is what `POST /cvs` already does when `jobs` names no job.
- HTTP Request: `POST http://api:8000/cvs` with `source=manual`, using the same `X-API-Key`
  credential as the Gmail workflow.
- The page answers after the API: "CV received" with the submission id, or "The CV was not
  accepted" with the reason (the HTTP node's error output).
- The form has no login. n8n listens on 127.0.0.1 only, so only this machine can reach it.

The Gmail workflow stays in the repository, unchanged and not tested end to end. It can be
tested with a separate account before the demo (Phase 14).

*Alternatives:* test Gmail now with a separate test account (closer to how recruiters receive
CVs, but needs the account and App Password); close the phase without a tested intake.

## Consequences

- Phase 12's done criterion becomes: "CV in (form or API), Telegram report out". This was
  verified on 2026-12-09/10 (submissions 3–6).
- The job list in the form is fixed. A new job needs a new checkbox in the workflow. A free-text
  field would avoid that, but makes typing errors likely.
- n8n ignored the form's `path` on import and gave the form a random URL. The URL to use is the
  Form node's **Production URL**.
