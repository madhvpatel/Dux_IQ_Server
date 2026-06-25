# API Database Default Fix

## What was broken

The REST API server and the agent/chat layer were using different default database URLs when `DATABASE_URL` was not set.

- `api_server.py` was defaulting to a local database
- `agent_app.py` was defaulting to the remote merchant database

That caused confusing behavior:

- merchant dropdown could show the right merchant
- chat could return real answers
- dashboard snapshot and terminal APIs could still show zeros

## What changed

`api_server.py` now uses the same default database URL as the main agent layer.

This means:

- `/api/v1/merchant/snapshot`
- `/api/v1/merchant/transactions`
- `/api/v1/merchant/terminal-performance`
- `/api/v1/copilot/proactive`

all read from the same database by default as the chat/agent logic.

## How to verify

Restart the API server, then check:

```bash
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/snapshot?merchant_id=200123456789012&days=60'
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/terminal-performance?merchant_id=200123456789012&days=30&limit=20'
```

Expected after the fix:

- snapshot should no longer return all zeros for the seeded merchant
- terminal-performance should show terminal `91024001` with non-zero attempts and GMV

## Console noise vs real issues

- `embeddings.position_ids | UNEXPECTED` is usually model/runtime noise and is not the reason your dashboard numbers are zero.
- `200 OK` only means the route returned a response. It does **not** mean the payload is correct.
- A snapshot payload with all-zero business metrics for a seeded merchant was the real product issue here.
