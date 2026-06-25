# DUX IQ — Current Status And Open Work

Last updated: 2026-06-25

## Verified Today

| Area | Result | Notes |
|------|--------|-------|
| Backend metric/tool registry | PASS | `smoke_test.py` loaded 60 metrics across 8 groups and 17 tools. |
| Backend import | PASS | `api_server` imports successfully when normal log writes are allowed. |
| API health routes | PASS | `/health` and `/api/health` returned 200. |
| Frontend lint | PASS WITH WARNINGS | 10 warnings, no errors. |
| Frontend production export | PASS | `npx expo export --platform web` produced `dist/`. |
| Frontend browser journeys | PASS | 12/12 Playwright tests passed. |

## Current Blockers / Gaps

| Priority | Gap | Notes |
|----------|-----|-------|
| P0 | Database-backed local routes need Postgres | Local `DATABASE_URL` points to `localhost:5432`, which was not running during the check. `/api/v1/merchants/options` returned an empty list and `/api/v1/ops/overview` returned `ok:false`. |
| P0 | Durable LangGraph checkpointing dependency | Server startup fell back to `MemorySaver` because `psycopg_pool` / `langgraph-checkpoint-postgres` were missing from installed deps. `requirements.txt` now includes them; reinstall before deploy. |
| P0 | Public tester review/activity capture | Frontend has a rating UI, but review/activity events are not yet persisted through dedicated API endpoints. |
| P1 | Chargeback/refund demo data | Endpoints are wired, but useful chargeback/refund scenarios require seeded data. |
| P1 | Ambient merchant signal context | `signal_snapshot` is computed in agent scaffolding but is not passed through the `/api/v1/ask` REST path. |
| P1 | Production readiness | Lock CORS to deployed frontend origin, rotate all exposed Groq keys, and keep `.env` out of Docker/Git contexts. |

## Completed Core Features

| Feature | Status |
|---------|--------|
| FastAPI bridge for Expo frontend | Done |
| Merchant snapshot, terminals, transactions, settlements | Done |
| Merchant chat and SSE stream endpoints | Done |
| Ops command-center agent and image diagnosis endpoint | Done |
| RAG knowledge base over `bank_kb/` | Done |
| Chat history persistence tables and endpoints | Done |
| Proactive cards | Done |
| Cashflow forecast | Done |
| Reconciliation assistant | Done |
| Credit pre-qualification nudge | Done |
| Dispute receipt OCR | Done |

## Future Scope

| Priority | Feature | Notes |
|----------|---------|-------|
| P1 | Tester feedback system | Persist rating, resolved/not-resolved, free-form comments, browser/session metadata, and chat/session IDs. |
| P1 | Activity analytics | Capture page views, API failures, prompt submissions, response latencies, and feature usage for review/improvement. |
| P2 | Peer benchmarking | Compare success rate, payment mix, and settlement lag against similar merchants. |
| P2 | Instant settlement nudge | Recommend instant settlement when pending amount and settlement-lag signals justify it. |
| P2 | Push digest | Daily/weekly merchant summary notification. |
| P2 | Voice / Hindi | STT input and Hindi response option. |
| P2 | Generative UI cards | Return structured chart/table JSON instead of markdown-only answers. |
| P3 | Agentic write-tools | Raise dispute, request settlement review, flag terminal, or create support ticket only after explicit authorization and audit logging. |
| P3 | Eval suite | Golden Q&A correctness tests that run against a seeded DB. |
| P3 | Model fallback | Groq primary with fallback provider when rate-limited. |
