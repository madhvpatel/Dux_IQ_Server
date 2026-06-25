# DUX IQ — Bank Knowledge Base (RAG) System

## What was added

A local, offline Retrieval-Augmented Generation (RAG) system that automatically injects relevant domain knowledge into the agent's context on every query.

## How it works

```
User question
     │
     ▼
kb_rag.KnowledgeBase.search()
     │  embeds the question with all-MiniLM-L6-v2 (local, 22MB)
     │  queries ChromaDB (local vector store, kb_index/)
     │  returns top-N chunks with cosine similarity scores
     ▼
_build_system_prompt()
     │  injects formatted KB context block into system prompt
     │  (only if score ≥ 0.50 — irrelevant queries get no injection)
     ▼
LLM (Groq / Qwen3-32b)
     │  sees: tools + date anchor + KB knowledge + user question
     ▼
Answer grounded in domain knowledge
```

## Files

| File | Purpose |
|------|---------|
| `bank_kb/` | Source markdown documents (32 files, ~130KB) |
| `kb_rag.py` | RAG engine — chunker, embedder, search, format |
| `kb_build.py` | One-time index builder script |
| `kb_index/` | Persisted ChromaDB vector store (auto-created) |

## Document coverage (32 files → 372 chunks)

| Category | Files |
|----------|-------|
| Response codes | ISO 8583, UPI codes |
| Settlements | Lifecycle, reconciliation, payout holds |
| Disputes | Chargeback, representment, UPI disputes |
| Compliance | MDR rules, RBI PA/PG guidelines, tokenization |
| Payments | Cards, UPI, wallets, NEFT/RTGS/IMPS |
| Terminals | Terminal types, ICICI in-store POS/QR/soundbox |
| Services | Settlement cycle, instant settlement, smart routing, lending |
| Merchants | KYC, category profiles, current accounts |
| Schemes | ICICI merchant programmes & playbook |

## Rebuilding the index

Run whenever documents in `bank_kb/` are added or updated:

```bash
cd /Users/madhavpatel/Dux_IQ_Layered
/Users/madhavpatel/DuxIQ/.venv/bin/python kb_build.py --force --verify
```

`--force` drops and rebuilds. `--verify` runs 5 sample queries to confirm quality.

## Tuning

In `kb_rag.py`:

| Parameter | Default | Effect |
|-----------|---------|--------|
| `CHUNK_SIZE` | 400 tokens | Larger = more context per chunk, less precision |
| `CHUNK_OVERLAP` | 80 tokens | Higher = better continuity across section boundaries |
| `min_score` | 0.50 | Lower = more chunks injected (risk: noise). Raise if LLM gets confused by irrelevant context |
| `n` | 4 | Max chunks per query |
| `max_chars` | 3000 | Max total KB context in system prompt |

## What the agent can now answer (examples)

- "What does response code 55 mean?" → ISO 8583 explanation + merchant advice
- "How does a chargeback work?" → Full lifecycle from the KB
- "What is MDR for UPI?" → MDR rules doc with RBI exemption thresholds
- "How long does settlement take?" → Settlement lifecycle + instant settlement options
- "What ICICI product helps with cashflow?" → Symptom-to-product playbook

## Log output

Each turn now logs KB retrieval in the `.log` file:
```
  🧠 KB  3 chunks retrieved: response_codes/iso8583_codes.md (0.71), ...
```
And in the `.jsonl`:
```json
{ "kb_chunks_retrieved": 3, "kb_sources": ["response_codes/iso8583_codes.md", ...] }
```
