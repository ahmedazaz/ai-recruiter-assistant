# ADR 0011: Gmail CV intake over IMAP

- **Status:** Accepted; end-to-end test deferred (ADR 0013)
- **Date:** 2026-12-09
- **Phase:** 12b

## Context

CVs arrive as Gmail attachments (brief Q3). The n8n workflow `n8n/workflows/gmail_intake.json`
reads new emails, keeps the PDF and DOCX attachments and posts each one to `POST /cvs`. The first
version used the n8n Gmail Trigger node, which needs a Google Cloud project with an OAuth client,
a consent screen and a redirect URL. That is a lot of setup for a local, single-user deployment.

## Decision

Read the inbox with the n8n **Email Trigger (IMAP)** node (`emailReadImap` v2.1) against
`imap.gmail.com`, using a Gmail App Password stored as an n8n IMAP credential.

- It fetches only `UNSEEN` emails from `INBOX` and marks them as read after fetching.
- The Code node keeps PDF and DOCX attachments only and emits one item per CV. Images and
  signatures are dropped. The API checks the file type again by its first bytes (ADR 0004).
- The email subject is sent as `jobs` (for example `[J1] application`). The IMAP node can return
  the subject as a string or an array, so the Code node normalises it.
- The HTTP node retries 3 times, 5 s apart. Ingestion is idempotent by SHA-256, so a repeated post
  does not create a duplicate.

*Alternatives:* the Gmail Trigger with OAuth (supports Gmail search queries such as
`has:attachment`, but needs the Google Cloud setup above); Google Drive as a drop folder (deferred
in the brief).

## Consequences

- Setup needs only 2-step verification and an App Password on the Gmail account.
- There is no server-side filter such as `has:attachment`. Every unread email is fetched and the
  Code node discards those without a CV.
- An email is marked as read when it is fetched, before the API accepts its CVs. If the API stays
  down through all 3 retries, the email is not fetched again and must be marked unread by hand.
  The n8n execution shows the failure.
- Any unread email already in the inbox when the workflow is activated is processed.
