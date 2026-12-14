# Kinnect v1

Text START, send your event link and one line about you, and Kinnect texts you the top 3 people to meet there. Built for the Merry Shipmas Linq challenge.

## Flow

1. Someone texts `START`. Kinnect replies: "Welcome to Kinnect. Send the event link and one line about you."
2. Their next message is saved to the Supabase `people` table (phone, event link, intro). Kinnect replies: "You're in. I'll text your top 3 matches once more people join."

If that second message has no link, Kinnect asks for it again. Anyone who texts before `START` is told to text START.

## Routes

| Route | What it does |
|---|---|
| `POST /incoming` | Linq webhook. Handles `message.received` (both webhook versions), checks the signature, and replies through Linq. |
| `POST /api/brain` | The shared logic. Body: `{"text": "...", "phone": "web-..."}`. Returns `{"reply": "..."}`. Never sends a text. |
| `GET /api/health` | Returns `{"status": "ok"}`. No auth. |
| `GET /api/turns` | Message log. Phone numbers become `user-xxxxxxxx` and names, numbers and emails in the text are masked. |
| `GET /` | One line about Kinnect, a START button that opens an SMS to the Linq number, a browser tester and a visit counter. |

## Environment variables

Secrets go in environment variables only. None of them are in the code.

| Variable | Purpose |
|---|---|
| `LINQ_API_TOKEN` | Linq partner API token, sent as `Authorization: Bearer`. |
| `LINQ_NUMBER` | Your Linq number in E.164 (e.g. `+15555550123`). Used for the START button. |
| `LINQ_WEBHOOK_SECRET` | The `whsec_...` signing secret of your Linq webhook subscription. If set, `/incoming` rejects unsigned requests. |
| `SUPABASE_URL` | `https://<project>.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Service role key. Server-side only. |

Without the Supabase variables, the app keeps data in memory. That's handy locally, but the data is lost on restart.

## Setup

1. **Supabase:** run `supabase/schema.sql` in the SQL editor. It creates `people`, `turns`, a visit counter, and turns on row level security so the public anon key can't read phone numbers.
2. **Render:** New → Blueprint, then pick this repo. `render.yaml` sets the build and start commands and the health check. Fill in the five variables when Render asks.
3. **Linq:** create a webhook subscription that points at `https://<your-render-app>.onrender.com/incoming?version=2026-02-03` with the `message.received` event. Copy its signing secret into `LINQ_WEBHOOK_SECRET`.

## Run locally

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
```

```bash
uvicorn app.main:app --reload
```

```bash
python -m pytest -q
```

## Notes

- Replies are sent with `POST https://api.linqapp.com/api/partner/v3/messages` and the body `{"to": [phone], "message": {"parts": [{"type": "text", "value": reply}]}}`. That endpoint has no `from` field: Linq reuses the existing chat, so the reply comes from the number the person texted.
- `/incoming` answers 200 right away and sends the reply in the background. Duplicate deliveries are skipped by event id.
- Rows created by the browser tester have `source = 'web'` and a `web-...` id instead of a phone number.
