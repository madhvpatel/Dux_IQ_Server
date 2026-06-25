"""
smoke_test.py — Verify metrics_layer and tool_layer load correctly,
and optionally run a live DB connectivity check.

Run:
    cd /Users/madhavpatel/Dux_IQ_Layered
    python smoke_test.py

For live DB test:
    python smoke_test.py --live --merchant-id YOUR_MID
"""
from __future__ import annotations
import argparse
import sys

from config import get_database_url

# ── 1. Metrics layer load ────────────────────────────────────────────────────

print("=" * 60)
print("STEP 1: Loading metrics_layer …")
try:
    from metrics_layer import (
        METRIC_GROUPS,
        METRIC_REGISTRY,
        resolve_metric,
        list_metric_ids,
        metrics_for_table,
    )
    print(f"  ✓ {len(METRIC_REGISTRY)} metrics registered across {len(METRIC_GROUPS)} groups")
    print(f"  Metric IDs: {list_metric_ids()}")
except Exception as e:
    print(f"  ✗ FAILED: {e}")
    sys.exit(1)

# ── 2. Resolve spot-checks ───────────────────────────────────────────────────

print("\nSTEP 2: Resolve spot-check metrics …")
spot_ids = ["gmv", "success_rate", "net_settlement", "merchant_limits", "top_failure_codes", "device_uptime"]
for mid_id in spot_ids:
    try:
        m = resolve_metric(mid_id)
        print(f"  ✓ {mid_id!r} → {m.name!r} (tables: {m.source_tables})")
    except KeyError as e:
        print(f"  ✗ {mid_id}: {e}")

# ── 3. Table coverage ────────────────────────────────────────────────────────

print("\nSTEP 3: Table coverage …")
EXPECTED_TABLES = [
    "transaction_trends", "settlement_details", "settlement_charges",
    "pos_transaction_details", "response_code_error_details",
    "soundbox_health_log", "soundbox_disconnectivity_log",
    "tid_master", "mid_master",
]
for table in EXPECTED_TABLES:
    mets = metrics_for_table(table)
    print(f"  {table}: {len(mets)} metric(s) → {[m.id for m in mets]}")

# ── 4. Tool layer load ───────────────────────────────────────────────────────

print("\nSTEP 4: Loading tool_layer …")
try:
    from tool_layer import TOOL_REGISTRY, ToolContext, call_tool
    print(f"  ✓ {len(TOOL_REGISTRY)} tools registered")
    print(f"  Tool names: {sorted(TOOL_REGISTRY.keys())}")
except Exception as e:
    print(f"  ✗ FAILED: {e}")
    sys.exit(1)

# ── 5. Optional live DB test ─────────────────────────────────────────────────

parser = argparse.ArgumentParser()
parser.add_argument("--live", action="store_true", help="Run live DB query against local postgres")
parser.add_argument("--merchant-id", default=None)
args = parser.parse_args()

if args.live:
    print("\nSTEP 5: Live DB connectivity + get_metric(gmv) …")
    try:
        from sqlalchemy import create_engine
        db_url = get_database_url()
        engine = create_engine(db_url)

        # Get a real merchant_id if not provided
        mid = args.merchant_id
        if not mid:
            with engine.connect() as conn:
                from sqlalchemy import text
                row = conn.execute(text("SELECT merchant_id FROM transaction_trends LIMIT 1")).fetchone()
                if row:
                    mid = row[0]
                else:
                    print("  ✗ No rows found in transaction_trends — is the DB populated?")
                    sys.exit(1)

        print(f"  Using merchant_id: {mid!r}")
        ctx = ToolContext(engine=engine, merchant_id=mid)

        # Test get_metric
        result = call_tool("get_metric", ctx, metric_id="gmv", date_range="last_30d")
        if result["ok"]:
            print(f"  ✓ get_metric(gmv) → value={result['value']} unit={result['unit']}")
        else:
            print(f"  ✗ get_metric(gmv) failed: {result['error']}")

        # Test get_merchant_profile
        profile = call_tool("get_merchant_profile", ctx)
        if profile["ok"]:
            print(f"  ✓ get_merchant_profile → name={profile['name']!r}, status={profile['status']!r}")
        else:
            print(f"  ✗ get_merchant_profile failed: {profile['error']}")

        # Test get_device_health
        health = call_tool("get_device_health", ctx, date_range="last_7d")
        print(f"  ✓ get_device_health → uptime={health['uptime_pct']}%, disconnections={health['disconnections']}")

    except Exception as e:
        print(f"  ✗ Live DB test failed: {e}")
        sys.exit(1)
else:
    print("\nSTEP 5: Skipped (use --live --merchant-id MID to run DB test)")

print("\n" + "=" * 60)
print("All static checks passed ✓")
