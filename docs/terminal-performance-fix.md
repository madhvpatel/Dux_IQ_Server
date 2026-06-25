# Terminal Performance API Fix

## What was broken

The endpoint `/api/v1/merchant/terminal-performance` always returned placeholder values:

- `attempts = 0`
- `success_rate_pct = 100.0`
- `success_gmv = 0`

So the API looked healthy in logs, but the numbers were not real.

## What changed

The endpoint now computes real per-terminal metrics from `pos_transaction_details` for the requested date window:

- `attempts`: total transaction attempts
- `success_rate_pct`: percentage of transactions with `response_code = '00'`
- `success_gmv`: sum of successful transaction amounts

It also keeps terminals from `tid_master` even if they had zero activity, and it still shows active transaction terminals if master data is missing.

## How to verify

Call:

```bash
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/terminal-performance?merchant_id=200123456789012&days=30&limit=20'
```

Expected result after the fix:

- non-zero `attempts` for active terminals with seeded data
- realistic `success_rate_pct` instead of hardcoded `100.0`
- non-zero `success_gmv` for terminals with successful transactions

## Console noise vs real issues

- `INFO: ... 200 OK` is normal request logging.
- `UNEXPECTED:` messages during model or binary loading can usually be ignored if they come from mixed local environments and the server still starts correctly.
- A terminal-performance response with all zeros was a real product issue before this fix.
