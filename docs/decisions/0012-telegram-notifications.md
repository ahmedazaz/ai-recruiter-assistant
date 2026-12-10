# ADR 0012: Telegram notifications through n8n

- **Status:** Accepted
- **Date:** 2026-12-09
- **Phase:** 12c

## Context

When the worker finishes a submission (`done`, `failed` or `needs_review`), it POSTs a summary to
`NOTIFY_WEBHOOK_URL` and retries every 60 s until it gets a 2xx, then sets `notified_at`
(Phase 12a). The summary carries ids, scores, rank and the job's requirement texts, but no CV text
and no quotes, because it leaves the machine (brief Q4: Telegram). Something has to turn it into a
message for the recruiter.

## Decisions

### 1. An n8n workflow: Webhook → Code → Telegram
`n8n/workflows/telegram_notify.json`. The Code node builds one HTML message and the Telegram node
sends it with the bot token stored as an n8n credential.
*Alternatives:* an HTTP Request node calling `api.telegram.org` (the token would sit in the URL
inside the workflow); sending from Python directly (skips n8n, which the brief makes the
integration layer).

### 2. A shared secret on the webhook
The worker sends `X-Webhook-Secret: <NOTIFY_WEBHOOK_SECRET>`. The Webhook node uses Header Auth
with the same value and answers 403 to anything else. The API refuses to start when
`NOTIFY_WEBHOOK_URL` is set but the secret is missing, `change-me` or shorter than 16 characters.
n8n's port is already bound to 127.0.0.1, so this guards against other local processes, not the
network. *Alternative:* trust the Docker network only.

### 3. The message
- Per job: title, score as a percentage, the upper bound when some requirements are `unknown`,
  rank ("2 of 7"), then the requirements grouped as Met, Not met and "No evidence in the CV (not a
  rejection)". `unknown` is never shown as a lack of qualification.
- `failed` and `needs_review` give a short message with the reason.
- Every message ends with "A recruiter makes the decision. Nothing is rejected automatically."
- All payload text is HTML-escaped. At most 8 requirements are listed per group ("+N more in the
  report"), so every job fits. Whole lines are then cut to stay under Telegram's 4096 characters.

### 4. Commands instead of links
`report_url` and `file_url` point to the local API and need `X-API-Key`, so a tap in Telegram would
not open them. The message shows a ready `curl` command for each instead, until the demo UI
(Phase 14). *Alternative:* plain links, which look clickable but fail.

### 5. The webhook answers after Telegram has the message
`responseMode: lastNode`. If Telegram fails, n8n answers with an error, `notified_at` stays empty
and the worker sends again later. The cost: in rare cases (Telegram accepted the message but the
answer to the worker was lost) the recruiter gets the same message twice.

## Testing

- `node n8n/tests/check_code_nodes.js` runs the Code nodes of both workflows on sample input:
  escaping, the three verdict groups, failed and needs_review messages, the length limit and a
  payload that is not a summary.
- `tests/test_pipeline.py`: `notify()` sends the secret header, a wrong secret raises, and a
  webhook without a strong secret is refused.
- End to end (needs a bot token and chat id): see `n8n/README.md`.
