# Sharma Merchant Seed Notes

## Why this seed exists

The earlier merchant seed created partial data, but some backend metrics still read as empty because the inserted rows did not match what the current metric layer expects.

This revised seed is designed for merchant `200123456789012` and terminal `91024001`.

## What is now populated correctly

- `mid_master`: merchant profile and bank metadata
- `tid_master`: active terminal with a recent heartbeat
- `tid_dsn_mapping` and `dsn_master`: soundbox/device linkage
- `tid_features_master`: core enabled features
- `pos_transaction_details`: 90 days of realistic success and failure traffic
- `transaction_trends`: daily aggregates including pending settlement and other charges
- `settlement_details`: real payout rows in the last 60 days
- `settlement_charges`: fee-line rows
- `soundbox_health_log`: dense recent health pings
- `soundbox_disconnectivity_log`: recent disconnect events
- `response_code_error_details`: failure-code explanations

## Important alignment fixes

### 1. Payouts

The dashboard and settlement APIs read payouts from `settlement_details`, not from `transaction_trends`.

So this seed now inserts:

- `payment_date`
- `statement_date`
- `settlement_time`
- `sale_amount`
- `merchant_net_amount`

inside the current UI windows.

### 2. Device health

The current metrics read:

- uptime from `soundbox_health_log.device_on_off`
- battery from latest `soundbox_health_log.battery_health`
- network from `soundbox_health_log.network_status`
- memory from latest `internal_memory` and `external_memory`
- disconnect counts from `soundbox_disconnectivity_log`

So this seed now inserts multiple health rows per day and several recent disconnect rows.

### 3. Failure analysis

The current failure views need failed rows in `pos_transaction_details` with matching lookup rows in `response_code_error_details`.

This seed includes failed transactions with:

- `05`
- `51`
- `91`

plus human-readable reference rows.

## How to verify

After running the seed and restarting the API server, check:

```bash
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/snapshot?merchant_id=200123456789012&days=60'
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/transactions?merchant_id=200123456789012&days=30&status=ALL&limit=5'
curl -sS 'http://127.0.0.1:8000/api/v1/merchant/terminal-performance?merchant_id=200123456789012&days=30&limit=20'
curl -sS 'http://127.0.0.1:8000/api/v1/copilot/proactive?merchant_id=200123456789012&lane=all'
```

Expected signs of success:

- snapshot no longer shows all-zero business metrics
- terminal performance shows non-zero attempts and GMV
- recent settlements exist
- device health is available for the last 7 days

## Console noise vs real issues

- `UNEXPECTED` model/runtime messages are usually unrelated to merchant data seeding.
- `200 OK` only means the API route responded.
- A payload with zero business values for a seeded merchant is the real issue to watch for.
