# n8n workflows

| File | What it does | ADR |
|---|---|---|
| `workflows/gmail_intake.json` | Reads unread Gmail emails over IMAP and posts each PDF/DOCX attachment to `POST /cvs` | 0011 |
| `workflows/cv_form.json` | Upload form: a CV and the jobs to screen it for, posted to `POST /cvs` | 0013 |
| `workflows/telegram_notify.json` | Receives the worker's summary and sends it to the recruiter on Telegram | 0012 |

n8n runs at http://localhost:5679. Import each file with **Workflows → Import from File**, then set
the credentials below. The credential ids in the files are placeholders; pick or create the real
credential in each node.

## Credentials

| Credential (type) | Used by | Value |
|---|---|---|
| Recruiter API key (Header Auth) | intake and form: HTTP node | name `X-API-Key`, value `API_KEY` from `.env` |
| Gmail IMAP (IMAP) | intake: trigger | host `imap.gmail.com`, port 993, SSL on, user = the Gmail address, password = a Gmail [App Password](https://myaccount.google.com/apppasswords) (needs 2-step verification) |
| Recruiter notify secret (Header Auth) | notify: Webhook | name `X-Webhook-Secret`, value `NOTIFY_WEBHOOK_SECRET` from `.env` |
| Recruiter Telegram bot (Telegram API) | notify: Telegram | the bot token from @BotFather |

## Telegram setup

1. Create a bot with @BotFather and copy its token.
2. Send any message to the bot, then open
   `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `message.chat.id`.
3. In the "Telegram: send to the recruiter" node, replace `SET_YOUR_CHAT_ID` with that id.
4. In `.env`:
   ```
   NOTIFY_WEBHOOK_URL=http://n8n:5678/webhook/recruiter-notify
   NOTIFY_WEBHOOK_SECRET=<openssl rand -hex 24>
   ```
5. Activate the workflow, then `docker compose up -d --build api`.

## Upload form

Import `workflows/cv_form.json`, pick the "Recruiter API key" credential in the HTTP node, save and
publish. n8n ignores the form path on import, so open the Form node and use its **Production URL**
(`http://localhost:5679/form/<id>`). Tick no job to screen the CV against every open job.

## Tests

```bash
node n8n/tests/check_code_nodes.js        # Code nodes of both workflows, without n8n

# Webhook from the host (workflow active). Expect 403, then 200 and a Telegram message.
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://localhost:5679/webhook/recruiter-notify \
  -H 'Content-Type: application/json' -d '{}'
curl -s -o /dev/null -w '%{http_code}\n' -X POST http://localhost:5679/webhook/recruiter-notify \
  -H "X-Webhook-Secret: $NOTIFY_WEBHOOK_SECRET" -H 'Content-Type: application/json' \
  -d '{"submission_id":1,"status":"failed","document_id":1,"error":"test message","file_url":"http://localhost:8000/cvs/1/file","jobs":[]}'
```

End to end with the form: submit a CV from `data/cvs` and tick one job; the page shows the
submission id and the Telegram message follows in a few minutes.

End to end with Gmail (not tested yet, ADR 0013): email yourself a PDF CV with the subject
`[J1] test`. Within a few minutes the intake workflow posts it, the worker processes it and the
Telegram message arrives.
