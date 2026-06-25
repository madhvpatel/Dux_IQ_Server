# Semantic Layer Notes

## Current Source Of Truth

The production semantic layer is implemented in:

- `metrics_layer.py`
- `tool_layer.py`
- `ops_tool_layer.py`

The old `semantic-tool-layer.jsx` prototype has been removed. It was a reference UI/prototype and was not imported by the running backend or frontend.

## Current Coverage

As of the 2026-06-25 smoke check:

- 60 metrics registered across 8 groups
- 17 merchant tools registered
- Fleet/ops tools live separately in `ops_tool_layer.py`

## Verification

Run the static semantic/tool registry check:

```bash
python3 -B smoke_test.py
```

Expected static result:

- metric registry loads
- representative metrics resolve
- expected table coverage is reported
- tool registry loads

For live DB validation:

```bash
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/duxiq_local \
python3 -B smoke_test.py --live --merchant-id SP0000000005346
```

Live checks require Postgres to be running and seeded.

## Security Contract

- The merchant agent cannot choose `merchant_id`; it is injected through `ToolContext`.
- SQL is parameterized through SQLAlchemy `text()` binds.
- Merchant profile responses redact PAN, GST, and bank account fields before returning data to the LLM.
- `chat_sessions` and `chat_messages` are persistence/audit tables, not direct merchant-agent tools.
