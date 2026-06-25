"""
medium_low_priority_seed.py — Seed the medium and low priority data layers.

Creates and populates 7 new tables that complete the ICICI acquiring architecture:

  ops_isg_pg_metrics   — ISG Payment Gateway routing metrics per bank/scheme
  ops_emi_dcc_events   — HPY EMI installment and DCC currency conversion events
  ops_db_health        — Database/cache health: Redis, MongoDB, Postgres pool stats
  ops_crm_tickets      — ISG CRM customer complaint tickets (ISG MMS)
  ops_sms_delivery     — SMS/Email OTP and notification delivery status
  ops_nac_events       — NAC terminal network authorization events
  ops_tms_events       — DUX Connect TMS terminal config push/firmware events

Five correlated scenarios across the dataset:

  Scenario A (Apr 25)  — UPI ghost payment: +CRM debit-no-credit spike, MongoDB saturation
  Scenario B (May 15)  — HPY DCC rate cache stale → DCC txn failures → EMI batch partial
  Scenario C (Apr 18)  — ISG MMS SMS gateway saturation → OTP delivery fails → looks like code-05
  Scenario D (Apr 20)  — NAC bulk session expiry → 15 terminals offline → TMS re-auth resolves
  Scenario E (Jun 01)  — ISG PG VISA routing latency spike → code-91 without switch failure

Run from project root:
    python Seed_scripts/medium_low_priority_seed.py
"""
from __future__ import annotations

import datetime as dt
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from sqlalchemy import create_engine, text

DB = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/duxiq_local")
engine = create_engine(DB, echo=False)
random.seed(99)

# ── Scenario anchors ──────────────────────────────────────────────────────────
UPI_INC     = dt.datetime(2026, 4, 25, 10, 2, 0)    # Scenario A
DCC_INC     = dt.datetime(2026, 5, 15, 14, 0, 0)    # Scenario B
SMS_INC     = dt.datetime(2026, 4, 18, 9, 30, 0)    # Scenario C
NAC_INC     = dt.datetime(2026, 4, 20, 14, 0, 0)    # Scenario D
PG_INC      = dt.datetime(2026, 6, 1, 16, 0, 0)     # Scenario E

ANCHOR      = dt.date(2026, 6, 9)   # data anchor


def _off(base: dt.datetime, **kwargs) -> dt.datetime:
    return base + dt.timedelta(**kwargs)


# =============================================================================
# TABLE 1 — ops_isg_pg_metrics  (ISG Payment Gateway per-bank routing metrics)
# =============================================================================

def create_isg_pg_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_isg_pg_metrics (
            id              SERIAL PRIMARY KEY,
            ts              TIMESTAMPTZ NOT NULL,
            bank_id         VARCHAR(60) NOT NULL,
            scheme          VARCHAR(30) NOT NULL,
            endpoint        VARCHAR(120),
            requests_count  INTEGER NOT NULL DEFAULT 0,
            success_count   INTEGER NOT NULL DEFAULT 0,
            error_count     INTEGER NOT NULL DEFAULT 0,
            timeout_count   INTEGER NOT NULL DEFAULT 0,
            avg_latency_ms  INTEGER,
            p99_latency_ms  INTEGER,
            error_rate_pct  NUMERIC(5,2),
            status          VARCHAR(20) NOT NULL DEFAULT 'OK',
            environment     VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_isg_pg_ts ON ops_isg_pg_metrics (ts DESC)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_isg_pg_bank ON ops_isg_pg_metrics (bank_id, scheme, ts DESC)"))


PG_BANKS = [
    # (bank_id, scheme, endpoint, base_latency_ms)
    ("ICICI-VISA-PRIMARY",    "VISA",       "https://pg.icici.in/visa/authorize",    120),
    ("ICICI-VISA-SECONDARY",  "VISA",       "https://pg.icici.in/visa/auth-backup",  140),
    ("ICICI-MC-PRIMARY",      "MASTERCARD", "https://pg.icici.in/mc/authorize",      130),
    ("ICICI-RUPAY-PRIMARY",   "RUPAY",      "https://pg.icici.in/rupay/authorize",   95),
    ("ICICI-UPI-PRIMARY",     "UPI",        "https://pg.icici.in/upi/authorize",     85),
    ("ICICI-AMEX-PRIMARY",    "AMEX",       "https://pg.icici.in/amex/authorize",    160),
]


def seed_isg_pg_metrics(conn):
    conn.execute(text("DELETE FROM ops_isg_pg_metrics"))
    rows = []

    # 60-day hourly snapshots (data_anchor - 60d to data_anchor)
    base_start = dt.datetime(2026, 4, 10, 0, 0, 0)
    total_hours = int((dt.datetime(2026, 6, 9, 23, 0) - base_start).total_seconds() / 3600)

    for h in range(total_hours):
        ts = base_start + dt.timedelta(hours=h)

        # Scenario E: Jun 1 16:00–18:00 — VISA latency spike on PRIMARY
        pg_incident = dt.datetime(2026, 6, 1, 16, 0) <= ts <= dt.datetime(2026, 6, 1, 18, 0)
        pg_recover  = dt.datetime(2026, 6, 1, 18, 0) < ts <= dt.datetime(2026, 6, 1, 20, 0)

        # Scenario A: Apr 25 10:00–10:44 — UPI PG elevated errors (callback side)
        upi_incident = dt.datetime(2026, 4, 25, 10, 0) <= ts <= dt.datetime(2026, 4, 25, 10, 44)

        for bank_id, scheme, endpoint, base_lat in PG_BANKS:
            reqs = random.randint(800, 1400)
            if pg_incident and scheme == "VISA" and "PRIMARY" in bank_id:
                # p99 latency spikes from 180ms to 4200ms, error rate 22%
                ramp = min(1.0, (ts - PG_INC).total_seconds() / 3600)
                p99  = int(180 + 4020 * ramp) + random.randint(-50, 50)
                avg  = int(base_lat + 1200 * ramp) + random.randint(-20, 20)
                err_rate = round(2.0 + 20.0 * ramp + random.uniform(-1, 2), 2)
                errors   = int(reqs * err_rate / 100)
                timeouts = int(errors * 0.7)
                status   = "DEGRADED" if err_rate > 5 else "SLOW"
            elif pg_recover and scheme == "VISA" and "PRIMARY" in bank_id:
                drain = min(1.0, (ts - dt.datetime(2026, 6, 1, 18, 0)).total_seconds() / 7200)
                p99   = int(4200 - 4020 * drain) + random.randint(-30, 30)
                avg   = int(base_lat + 1200 * (1 - drain))
                err_rate = round(max(1.5, 22 * (1 - drain)), 2)
                errors   = int(reqs * err_rate / 100)
                timeouts = int(errors * 0.4)
                status   = "RECOVERING" if drain < 0.8 else "OK"
            elif upi_incident and scheme == "UPI":
                # UPI PG slightly elevated errors during ghost payment window
                p99  = base_lat + random.randint(20, 80)
                avg  = base_lat + random.randint(5, 30)
                err_rate = round(random.uniform(3.5, 7.0), 2)
                errors   = int(reqs * err_rate / 100)
                timeouts = int(errors * 0.2)
                status   = "ELEVATED"
            else:
                p99  = base_lat + random.randint(10, 60)
                avg  = base_lat + random.randint(0, 20)
                err_rate = round(random.uniform(0.3, 1.8), 2)
                errors   = int(reqs * err_rate / 100)
                timeouts = int(errors * 0.1)
                status   = "OK"

            success = reqs - errors
            rows.append({
                "ts": ts, "bank_id": bank_id, "scheme": scheme, "endpoint": endpoint,
                "requests_count": reqs, "success_count": max(0, success),
                "error_count": errors, "timeout_count": timeouts,
                "avg_latency_ms": max(50, avg), "p99_latency_ms": max(100, p99),
                "error_rate_pct": err_rate, "status": status, "environment": "prod",
            })

    conn.execute(text("""
        INSERT INTO ops_isg_pg_metrics
            (ts, bank_id, scheme, endpoint, requests_count, success_count,
             error_count, timeout_count, avg_latency_ms, p99_latency_ms,
             error_rate_pct, status, environment)
        VALUES
            (:ts, :bank_id, :scheme, :endpoint, :requests_count, :success_count,
             :error_count, :timeout_count, :avg_latency_ms, :p99_latency_ms,
             :error_rate_pct, :status, :environment)
    """), rows)
    peak = max((r for r in rows if r["scheme"] == "VISA"), key=lambda r: r["p99_latency_ms"])
    print(f"  ✓ ops_isg_pg_metrics: {len(rows):,} rows | VISA peak p99={peak['p99_latency_ms']}ms at {peak['ts']}")


# =============================================================================
# TABLE 2 — ops_emi_dcc_events  (HPY EMI + DCC events)
# =============================================================================

def create_emi_dcc_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_emi_dcc_events (
            id              SERIAL PRIMARY KEY,
            ts              TIMESTAMPTZ NOT NULL,
            event_type      VARCHAR(60) NOT NULL,
            product         VARCHAR(20) NOT NULL,  -- EMI | DCC
            scheme          VARCHAR(30),
            bank_id         VARCHAR(60),
            records_count   INTEGER,
            amount          NUMERIC(14,2),
            currency        VARCHAR(10),
            status          VARCHAR(20) NOT NULL,
            error_code      VARCHAR(60),
            error_msg       TEXT,
            resolved_at     TIMESTAMPTZ,
            incident_id     VARCHAR(30),
            environment     VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_emi_dcc_ts ON ops_emi_dcc_events (ts DESC)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_emi_dcc_product ON ops_emi_dcc_events (product, status, ts)"))


def seed_emi_dcc_events(conn):
    conn.execute(text("DELETE FROM ops_emi_dcc_events"))
    rows = []

    # Normal EMI batch runs (daily, 03:00)
    for day_offset in range(60):
        d = dt.datetime(2026, 4, 10, 3, 0) + dt.timedelta(days=day_offset)
        if d.date() == dt.date(2026, 5, 15):
            continue  # incident day handled separately
        rows.append({
            "ts": d, "event_type": "EMI_BATCH_COMPLETE", "product": "EMI",
            "scheme": random.choice(["VISA", "MASTERCARD", "RUPAY"]),
            "bank_id": "ICICI-EMI-PROCESSOR",
            "records_count": random.randint(420, 680),
            "amount": round(random.uniform(18_00_000, 32_00_000), 2),
            "currency": "INR", "status": "SUCCESS",
            "error_code": None, "error_msg": None, "resolved_at": None,
            "incident_id": None, "environment": "prod",
        })

    # Normal DCC rate refreshes (every 4 hours)
    for h in range(0, 24 * 60, 4):
        ts = dt.datetime(2026, 4, 10, 0, 0) + dt.timedelta(hours=h)
        if dt.datetime(2026, 5, 15, 12, 0) <= ts <= dt.datetime(2026, 5, 15, 18, 0):
            continue  # incident window
        rows.append({
            "ts": ts, "event_type": "DCC_RATE_REFRESH", "product": "DCC",
            "scheme": "MULTI", "bank_id": "HPY-DCC-ENGINE",
            "records_count": random.randint(140, 180),
            "amount": None, "currency": "MULTI",
            "status": "SUCCESS", "error_code": None, "error_msg": None,
            "resolved_at": None, "incident_id": None, "environment": "prod",
        })

    # ── Scenario B: May 15 DCC rate cache stale ──────────────────────────────
    inc_b = "INC-2026-0521"

    # Last successful DCC rate refresh before stale
    rows.append({
        "ts": dt.datetime(2026, 5, 15, 12, 0), "event_type": "DCC_RATE_REFRESH",
        "product": "DCC", "scheme": "MULTI", "bank_id": "HPY-DCC-ENGINE",
        "records_count": 164, "amount": None, "currency": "MULTI", "status": "SUCCESS",
        "error_code": None, "error_msg": None, "resolved_at": None,
        "incident_id": None, "environment": "prod",
    })
    # Rates go stale at 16:00 (4-hour TTL)
    rows.append({
        "ts": DCC_INC, "event_type": "DCC_RATE_STALE",
        "product": "DCC", "scheme": "MULTI", "bank_id": "HPY-DCC-ENGINE",
        "records_count": 164, "amount": None, "currency": "MULTI",
        "status": "STALE",
        "error_code": "ERR_RATE_CACHE_EXPIRED",
        "error_msg": "DCC exchange rates TTL expired (4h). Last refresh: 2026-05-15T12:00:00. "
                     "All DCC transactions will be declined until rates are refreshed.",
        "resolved_at": None, "incident_id": inc_b, "environment": "prod",
    })
    # Next refresh attempt at 16:00 fails (upstream forex feed down)
    rows.append({
        "ts": _off(DCC_INC, minutes=2), "event_type": "DCC_RATE_REFRESH",
        "product": "DCC", "scheme": "MULTI", "bank_id": "HPY-DCC-ENGINE",
        "records_count": 0, "amount": None, "currency": "MULTI",
        "status": "FAILED",
        "error_code": "ERR_FOREX_FEED_TIMEOUT",
        "error_msg": "Upstream forex rate provider (Reuters FX) timed out after 30s. "
                     "DCC rate cache remains stale. Transactions will use fallback 'no-DCC' routing.",
        "resolved_at": None, "incident_id": inc_b, "environment": "prod",
    })
    # Same failure at 16:04, 16:08, 16:12
    for retry_min in [4, 8, 12, 20]:
        rows.append({
            "ts": _off(DCC_INC, minutes=retry_min), "event_type": "DCC_RATE_REFRESH",
            "product": "DCC", "scheme": "MULTI", "bank_id": "HPY-DCC-ENGINE",
            "records_count": 0, "amount": None, "currency": "MULTI",
            "status": "FAILED",
            "error_code": "ERR_FOREX_FEED_TIMEOUT",
            "error_msg": f"Retry {retry_min//4}: Forex feed still unavailable. Using no-DCC fallback.",
            "resolved_at": None, "incident_id": inc_b, "environment": "prod",
        })
    # EMI batch that day ran partially (some EMI-DCC combos failed)
    rows.append({
        "ts": dt.datetime(2026, 5, 15, 3, 0), "event_type": "EMI_BATCH_PARTIAL",
        "product": "EMI", "scheme": "VISA",
        "bank_id": "ICICI-EMI-PROCESSOR",
        "records_count": 312, "amount": round(1_42_18_450.80, 2), "currency": "INR",
        "status": "PARTIAL",
        "error_code": "ERR_DCC_RATE_UNAVAILABLE",
        "error_msg": "EMI batch processed 312/518 records. 206 records with DCC flag "
                     "skipped — DCC rates unavailable at batch run time. "
                     "Re-run required after rate refresh.",
        "resolved_at": None, "incident_id": inc_b, "environment": "prod",
    })
    # Resolution at 16:45 — forex feed restored, rates refreshed
    rows.append({
        "ts": _off(DCC_INC, minutes=45), "event_type": "DCC_RATE_REFRESH",
        "product": "DCC", "scheme": "MULTI", "bank_id": "HPY-DCC-ENGINE",
        "records_count": 164, "amount": None, "currency": "MULTI",
        "status": "SUCCESS",
        "error_code": None,
        "error_msg": "Forex feed restored. Rates refreshed. 164 currency pairs updated. DCC transactions enabled.",
        "resolved_at": _off(DCC_INC, minutes=45),
        "incident_id": inc_b, "environment": "prod",
    })

    conn.execute(text("""
        INSERT INTO ops_emi_dcc_events
            (ts, event_type, product, scheme, bank_id, records_count, amount, currency,
             status, error_code, error_msg, resolved_at, incident_id, environment)
        VALUES
            (:ts, :event_type, :product, :scheme, :bank_id, :records_count, :amount, :currency,
             :status, :error_code, :error_msg, :resolved_at, :incident_id, :environment)
    """), rows)
    failed = sum(1 for r in rows if r["status"] in ("FAILED", "STALE", "PARTIAL"))
    print(f"  ✓ ops_emi_dcc_events: {len(rows):,} rows | {failed} failed/stale/partial events seeded")


# =============================================================================
# TABLE 3 — ops_db_health  (Redis / MongoDB / Postgres health snapshots)
# =============================================================================

def create_db_health_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_db_health (
            id                   SERIAL PRIMARY KEY,
            ts                   TIMESTAMPTZ NOT NULL,
            db_type              VARCHAR(20) NOT NULL,   -- REDIS | MONGODB | POSTGRES
            instance_id          VARCHAR(60) NOT NULL,
            role                 VARCHAR(20),            -- PRIMARY | REPLICA | SHARD
            status               VARCHAR(20) NOT NULL DEFAULT 'OK',
            conn_pool_used       INTEGER,
            conn_pool_max        INTEGER,
            utilization_pct      NUMERIC(5,2),
            latency_ms           INTEGER,
            replication_lag_ms   INTEGER,
            memory_used_mb       INTEGER,
            memory_max_mb        INTEGER,
            ops_per_sec          INTEGER,
            error_msg            TEXT,
            environment          VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_db_health_ts ON ops_db_health (ts DESC)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_db_health_type ON ops_db_health (db_type, instance_id, ts DESC)"))


DB_INSTANCES = [
    # (db_type, instance_id, role, pool_max, base_util_pct, base_lat_ms, mem_max_mb)
    ("REDIS",    "redis-cache-01",         "PRIMARY",   100,  18, 1,   8192),
    ("REDIS",    "redis-cache-02",         "REPLICA",   100,  12, 1,   8192),
    ("MONGODB",  "mongo-config-primary",   "PRIMARY",   200,  22, 4,  32768),
    ("MONGODB",  "mongo-config-replica1",  "REPLICA",   200,  18, 5,  32768),
    ("MONGODB",  "mongo-config-replica2",  "REPLICA",   200,  16, 6,  32768),
    ("POSTGRES", "pg-txn-primary",         "PRIMARY",   300,  35, 6,  65536),
    ("POSTGRES", "pg-txn-replica1",        "REPLICA",   300,  28, 7,  65536),
    ("POSTGRES", "pg-ops-primary",         "PRIMARY",   150,  20, 5,  32768),
]


def seed_db_health(conn):
    conn.execute(text("DELETE FROM ops_db_health"))
    rows = []

    # 60-day 15-min snapshots
    snap_start = dt.datetime(2026, 4, 10, 0, 0)
    total_snaps = int((dt.datetime(2026, 6, 9, 23, 45) - snap_start).total_seconds() / 900)

    for s in range(total_snaps):
        ts = snap_start + dt.timedelta(minutes=15 * s)

        # Scenario A: Redis pool saturation during UPI ghost payment incident
        redis_incident   = dt.datetime(2026, 4, 25, 10, 2)  <= ts <= dt.datetime(2026, 4, 25, 11, 30)
        # Scenario B: MongoDB replication lag during DCC incident (config reads stale)
        mongo_incident_start = dt.datetime(2026, 5, 15, 14, 0)
        mongo_incident   = mongo_incident_start <= ts <= dt.datetime(2026, 5, 15, 17, 0)
        # Scenario E: Postgres pg-txn-primary connection pool spike during PG latency incident
        pg_incident      = dt.datetime(2026, 6, 1, 16, 0)   <= ts <= dt.datetime(2026, 6, 1, 19, 0)

        for db_type, instance_id, role, pool_max, base_util, base_lat, mem_max in DB_INSTANCES:
            util = base_util + random.uniform(-3, 5)
            lat  = base_lat  + random.randint(0, 3)
            mem  = int(mem_max * (util / 100) * random.uniform(2, 4))
            mem  = min(mem, mem_max - 100)
            repl_lag = random.randint(0, 10) if role == "REPLICA" else None
            status = "OK"
            err_msg = None
            ops_ps = random.randint(800, 2400)

            if redis_incident and db_type == "REDIS" and instance_id == "redis-cache-01":
                ramp = min(1.0, (ts - dt.datetime(2026, 4, 25, 10, 2)).total_seconds() / 780)
                util = min(99.5, base_util + 80 * ramp + random.uniform(-2, 2))
                pool_used = int(pool_max * util / 100)
                lat  = base_lat + int(30 * ramp)
                ops_ps = random.randint(3500, 5200)
                if util > 95:
                    status  = "CRITICAL"
                    err_msg = f"Connection pool near saturation ({pool_used}/{pool_max}). " \
                               "Notification retry flood: CALLBACK_REDELIVERY_JOB threads queuing."
                elif util > 80:
                    status  = "DEGRADED"
                    err_msg = f"Pool utilization elevated ({util:.0f}%) — retry threads competing for connections."
                else:
                    status = "ELEVATED"
            elif mongo_incident and db_type == "MONGODB" and "replica" in instance_id:
                ramp = min(1.0, (ts - mongo_incident_start).total_seconds() / 5400)
                repl_lag = int(500 + 8500 * ramp + random.randint(-50, 200))
                lat  = base_lat + int(40 * ramp)
                if repl_lag > 5000:
                    status  = "DEGRADED"
                    err_msg = (f"Replication lag {repl_lag}ms — stale merchant config reads possible. "
                               "DCC fallback routing may read outdated VPA mappings.")
                elif repl_lag > 2000:
                    status = "SLOW"
            elif pg_incident and db_type == "POSTGRES" and instance_id == "pg-txn-primary":
                ramp = min(1.0, (ts - PG_INC).total_seconds() / 7200)
                util = min(94, base_util + 55 * ramp + random.uniform(-3, 3))
                lat  = base_lat + int(80 * ramp)
                pool_used = int(pool_max * util / 100)
                if util > 85:
                    status  = "ELEVATED"
                    err_msg = (f"Connection pool elevated ({pool_used}/{pool_max}): "
                               "ISG PG VISA timeout retries overwhelming connection slots.")
            else:
                pool_used = int(pool_max * util / 100)

            rows.append({
                "ts": ts, "db_type": db_type, "instance_id": instance_id, "role": role,
                "status": status,
                "conn_pool_used": int(pool_max * util / 100),
                "conn_pool_max": pool_max,
                "utilization_pct": round(util, 2),
                "latency_ms": max(1, lat),
                "replication_lag_ms": repl_lag,
                "memory_used_mb": mem,
                "memory_max_mb": mem_max,
                "ops_per_sec": ops_ps,
                "error_msg": err_msg,
                "environment": "prod",
            })

    # Batch insert in chunks
    chunk = 2000
    for i in range(0, len(rows), chunk):
        conn.execute(text("""
            INSERT INTO ops_db_health
                (ts, db_type, instance_id, role, status, conn_pool_used, conn_pool_max,
                 utilization_pct, latency_ms, replication_lag_ms, memory_used_mb,
                 memory_max_mb, ops_per_sec, error_msg, environment)
            VALUES
                (:ts, :db_type, :instance_id, :role, :status, :conn_pool_used, :conn_pool_max,
                 :utilization_pct, :latency_ms, :replication_lag_ms, :memory_used_mb,
                 :memory_max_mb, :ops_per_sec, :error_msg, :environment)
        """), rows[i:i+chunk])

    degraded = sum(1 for r in rows if r["status"] in ("CRITICAL", "DEGRADED"))
    print(f"  ✓ ops_db_health: {len(rows):,} rows | {degraded} CRITICAL/DEGRADED snapshots")


# =============================================================================
# TABLE 4 — ops_crm_tickets  (ISG CRM customer complaints)
# =============================================================================

def create_crm_tickets_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_crm_tickets (
            id               SERIAL PRIMARY KEY,
            ticket_id        VARCHAR(30) UNIQUE NOT NULL,
            ts               TIMESTAMPTZ NOT NULL,
            category         VARCHAR(60) NOT NULL,
            sub_category     VARCHAR(60),
            channel          VARCHAR(20) NOT NULL,  -- APP | CALL_CENTER | EMAIL | CHAT
            customer_phone   VARCHAR(15),
            merchant_id      VARCHAR(50),
            terminal_id      VARCHAR(50),
            transaction_id   VARCHAR(50),
            amount           NUMERIC(12,2),
            complaint_text   TEXT,
            status           VARCHAR(20) NOT NULL DEFAULT 'OPEN',
            resolution       TEXT,
            resolved_at      TIMESTAMPTZ,
            incident_id      VARCHAR(30),
            environment      VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_crm_ts ON ops_crm_tickets (ts DESC)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_crm_category ON ops_crm_tickets (category, ts)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_crm_incident ON ops_crm_tickets (incident_id)"))


COMPLAINT_TEMPLATES = {
    "DEBIT_NO_CREDIT": [
        "Paid via Google Pay, money was deducted but merchant said payment failed",
        "UPI payment done, ₹{amt} debited from account, but merchant's machine shows failed",
        "PhonePe transaction success on my phone but shopkeeper is asking to pay again",
        "Money gone from account, no credit to merchant, no receipt",
    ],
    "PAYMENT_FAILED": [
        "Card declined at POS terminal, shows error code {rc}",
        "Transaction declined, tried 3 times, all failed",
        "POS machine showing 'Do Not Honour' for my SBI card",
        "Card not working at terminal {tid}, working fine elsewhere",
    ],
    "DOUBLE_DEBIT": [
        "Charged twice for same transaction at {mid}",
        "Two debits for one purchase, ₹{amt} each",
        "Bank statement shows duplicate charge from merchant",
    ],
    "OTP_NOT_RECEIVED": [
        "OTP not received on mobile, transaction timed out",
        "Waiting for OTP for last 10 minutes, never came",
        "Card OTP delayed, shop had to cancel transaction",
        "No OTP on Airtel number, Jio SIM worked fine",
    ],
    "DCC_CONFUSION": [
        "Was charged in USD instead of INR without my consent",
        "DCC option appeared but I did not select it, still charged in foreign currency",
        "Exchange rate applied seems incorrect, charged higher than expected",
    ],
    "EMI_ISSUE": [
        "EMI option not showing on terminal even though card is eligible",
        "EMI conversion failed, charged full amount",
        "No confirmation SMS for EMI booking",
    ],
}


def _random_ticket_id(idx: int) -> str:
    return f"CRM-{2026}-{idx+1:05d}"


def seed_crm_tickets(conn):
    conn.execute(text("DELETE FROM ops_crm_tickets"))
    rows = []
    ticket_idx = 0

    # Pull some real merchant/terminal IDs
    try:
        ids = conn.execute(text("SELECT DISTINCT merchant_id, terminal_id FROM pos_transaction_details LIMIT 80")).fetchall()
        id_pairs = [(r[0], r[1]) for r in ids if r[0] and r[1]]
    except Exception:
        id_pairs = [(f"SP{i:015d}", f"EP{60000+i:06d}") for i in range(40)]

    # ── Scenario A: Apr 25 UPI ghost payment — DEBIT_NO_CREDIT spike ─────────
    for i in range(47):
        ts = _off(UPI_INC, minutes=random.randint(5, 160))
        mid, tid = random.choice(id_pairs)
        amt = round(random.uniform(200, 3500), 2)
        text_tpl = random.choice(COMPLAINT_TEMPLATES["DEBIT_NO_CREDIT"])
        rows.append({
            "ticket_id": _random_ticket_id(ticket_idx), "ts": ts,
            "category": "DEBIT_NO_CREDIT", "sub_category": "UPI_CALLBACK_FAILURE",
            "channel": random.choice(["APP", "APP", "CALL_CENTER", "CHAT"]),
            "customer_phone": f"+919{random.randint(100000000,999999999):09d}",
            "merchant_id": mid, "terminal_id": tid,
            "transaction_id": f"UPI{ts.strftime('%Y%m%d')}{random.randint(100000,999999)}",
            "amount": amt,
            "complaint_text": text_tpl.format(amt=f"₹{amt:.0f}", rc="00", tid=tid, mid=mid),
            "status": "IN_PROGRESS" if i < 40 else "RESOLVED",
            "resolution": None if i < 40 else "Callback re-delivered via RBK-007. Merchant app updated.",
            "resolved_at": None if i < 40 else _off(UPI_INC, hours=4),
            "incident_id": "INC-2026-0410", "environment": "prod",
        })
        ticket_idx += 1

    # ── Scenario C: Apr 18 SMS OTP failure — OTP_NOT_RECEIVED spike ──────────
    for i in range(63):
        ts = _off(SMS_INC, minutes=random.randint(0, 180))
        mid, tid = random.choice(id_pairs)
        amt = round(random.uniform(500, 8000), 2)
        text_tpl = random.choice(COMPLAINT_TEMPLATES["OTP_NOT_RECEIVED"])
        rows.append({
            "ticket_id": _random_ticket_id(ticket_idx), "ts": ts,
            "category": "OTP_NOT_RECEIVED", "sub_category": "SMS_GATEWAY_DEGRADED",
            "channel": random.choice(["CALL_CENTER", "CALL_CENTER", "APP"]),
            "customer_phone": f"+919{random.randint(100000000,999999999):09d}",
            "merchant_id": mid, "terminal_id": tid, "transaction_id": None,
            "amount": amt,
            "complaint_text": text_tpl.format(amt=f"₹{amt:.0f}", rc="05", tid=tid, mid=mid),
            "status": "RESOLVED",
            "resolution": "ISG MMS gateway congestion cleared. OTP delivery restored at 12:15.",
            "resolved_at": _off(SMS_INC, hours=2, minutes=45),
            "incident_id": "INC-2026-0403", "environment": "prod",
        })
        ticket_idx += 1

    # ── Scenario B: May 15 DCC — DCC_CONFUSION complaints ───────────────────
    for i in range(18):
        ts = _off(DCC_INC, minutes=random.randint(10, 200))
        mid, tid = random.choice(id_pairs)
        amt = round(random.uniform(2000, 25000), 2)
        text_tpl = random.choice(COMPLAINT_TEMPLATES["DCC_CONFUSION"])
        rows.append({
            "ticket_id": _random_ticket_id(ticket_idx), "ts": ts,
            "category": "DCC_CONFUSION", "sub_category": "STALE_RATE",
            "channel": random.choice(["CALL_CENTER", "EMAIL", "APP"]),
            "customer_phone": f"+919{random.randint(100000000,999999999):09d}",
            "merchant_id": mid, "terminal_id": tid, "transaction_id": None,
            "amount": amt,
            "complaint_text": text_tpl,
            "status": "RESOLVED" if i < 15 else "OPEN",
            "resolution": "DCC rates refreshed, transaction voided and re-run at correct INR rate." if i < 15 else None,
            "resolved_at": _off(DCC_INC, hours=3) if i < 15 else None,
            "incident_id": "INC-2026-0521", "environment": "prod",
        })
        ticket_idx += 1

    # ── Background normal complaints (last 60 days) ──────────────────────────
    bg_cats = ["PAYMENT_FAILED", "PAYMENT_FAILED", "DOUBLE_DEBIT", "EMI_ISSUE", "DEBIT_NO_CREDIT"]
    for i in range(280):
        ts = dt.datetime(2026, 4, 10) + dt.timedelta(
            hours=random.uniform(0, 60 * 24))
        mid, tid = random.choice(id_pairs)
        amt = round(random.uniform(100, 15000), 2)
        cat = random.choice(bg_cats)
        text_tpl = random.choice(COMPLAINT_TEMPLATES.get(cat, COMPLAINT_TEMPLATES["PAYMENT_FAILED"]))
        rows.append({
            "ticket_id": _random_ticket_id(ticket_idx), "ts": ts,
            "category": cat, "sub_category": None,
            "channel": random.choice(["APP", "CALL_CENTER", "EMAIL", "CHAT"]),
            "customer_phone": f"+919{random.randint(100000000,999999999):09d}",
            "merchant_id": mid, "terminal_id": tid, "transaction_id": None,
            "amount": amt,
            "complaint_text": text_tpl.format(amt=f"₹{amt:.0f}", rc="05", tid=tid, mid=mid),
            "status": random.choice(["RESOLVED", "RESOLVED", "CLOSED", "IN_PROGRESS"]),
            "resolution": "Issue resolved." if random.random() > 0.2 else None,
            "resolved_at": ts + dt.timedelta(hours=random.randint(1, 48)) if random.random() > 0.2 else None,
            "incident_id": None, "environment": "prod",
        })
        ticket_idx += 1

    conn.execute(text("""
        INSERT INTO ops_crm_tickets
            (ticket_id, ts, category, sub_category, channel, customer_phone,
             merchant_id, terminal_id, transaction_id, amount, complaint_text,
             status, resolution, resolved_at, incident_id, environment)
        VALUES
            (:ticket_id, :ts, :category, :sub_category, :channel, :customer_phone,
             :merchant_id, :terminal_id, :transaction_id, :amount, :complaint_text,
             :status, :resolution, :resolved_at, :incident_id, :environment)
    """), rows)

    open_c = sum(1 for r in rows if r["status"] in ("OPEN", "IN_PROGRESS"))
    print(f"  ✓ ops_crm_tickets: {len(rows):,} rows | {open_c} open/in-progress tickets")


# =============================================================================
# TABLE 5 — ops_sms_delivery  (ISG MMS SMS/Email delivery)
# =============================================================================

def create_sms_delivery_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_sms_delivery (
            id              SERIAL PRIMARY KEY,
            ts              TIMESTAMPTZ NOT NULL,
            msg_type        VARCHAR(30) NOT NULL,  -- OTP | PAYMENT_ALERT | MERCHANT_NOTIFICATION | MARKETING
            channel         VARCHAR(10) NOT NULL,  -- SMS | EMAIL
            operator        VARCHAR(30),           -- AIRTEL | JIO | BSNL | VODAFONE | OTHER
            status          VARCHAR(20) NOT NULL,  -- DELIVERED | FAILED | PENDING | EXPIRED | THROTTLED
            retry_count     INTEGER DEFAULT 0,
            delivery_ms     INTEGER,               -- delivery latency
            error_code      VARCHAR(60),
            error_msg       TEXT,
            merchant_id     VARCHAR(50),
            terminal_id     VARCHAR(50),
            incident_id     VARCHAR(30),
            environment     VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_sms_ts ON ops_sms_delivery (ts DESC)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_sms_type_status ON ops_sms_delivery (msg_type, status, ts)"))


OPERATORS = ["JIO", "AIRTEL", "VODAFONE", "BSNL", "AIRTEL", "JIO", "JIO"]  # weighted


def seed_sms_delivery(conn):
    conn.execute(text("DELETE FROM ops_sms_delivery"))
    rows = []

    # ── Background normal SMS (30 days, ~500/day) ─────────────────────────────
    bg_start = dt.datetime(2026, 4, 10, 0, 0)
    for i in range(8000):
        ts = bg_start + dt.timedelta(minutes=random.randint(0, 60 * 24 * 60))
        # Skip incident windows for now
        if dt.datetime(2026, 4, 18, 9, 30) <= ts <= dt.datetime(2026, 4, 18, 12, 30):
            continue
        if dt.datetime(2026, 4, 25, 10, 0) <= ts <= dt.datetime(2026, 4, 25, 11, 30):
            continue
        op = random.choice(OPERATORS)
        mtype = random.choice(["OTP", "OTP", "PAYMENT_ALERT", "MERCHANT_NOTIFICATION"])
        rows.append({
            "ts": ts, "msg_type": mtype, "channel": "SMS", "operator": op,
            "status": "DELIVERED" if random.random() > 0.02 else "FAILED",
            "retry_count": 0,
            "delivery_ms": random.randint(800, 3500),
            "error_code": None, "error_msg": None,
            "merchant_id": None, "terminal_id": None,
            "incident_id": None, "environment": "prod",
        })

    # ── Scenario C: Apr 18 09:30–12:15 — ISG MMS SMS gateway congestion ──────
    inc_c = "INC-2026-0403"
    sms_error_codes = [
        ("ERR_GATEWAY_CONGESTED",    "ISG MMS gateway queue depth exceeded: 45,000 messages pending"),
        ("ERR_OPERATOR_THROTTLE",    "Operator DLT filter throttling OTP messages: Jio rate limit hit"),
        ("ERR_SMSC_TIMEOUT",         "SMSC connection timeout after 30s — JIO SMSC not responding"),
        ("ERR_DLT_TEMPLATE_REJECT",  "DLT template ID mismatch — OTP message rejected by TRAI filter"),
    ]
    for i in range(380):
        ts = _off(SMS_INC, seconds=random.randint(0, 9900))
        op = random.choice(["JIO", "JIO", "AIRTEL", "VODAFONE"])
        ec_idx = random.randint(0, len(sms_error_codes) - 1)
        ec, em = sms_error_codes[ec_idx]
        # ~75% OTP failure rate during this window (gateway congested)
        fail = random.random() < 0.75
        rows.append({
            "ts": ts, "msg_type": "OTP", "channel": "SMS", "operator": op,
            "status": "FAILED" if fail else "DELIVERED",
            "retry_count": random.randint(1, 3) if fail else 0,
            "delivery_ms": random.randint(25000, 90000) if fail else random.randint(800, 2000),
            "error_code": ec if fail else None,
            "error_msg": em if fail else None,
            "merchant_id": None, "terminal_id": None,
            "incident_id": inc_c, "environment": "prod",
        })

    # Some successful OTPs during incident (non-JIO operators mostly fine)
    for i in range(120):
        ts = _off(SMS_INC, seconds=random.randint(0, 9900))
        op = random.choice(["AIRTEL", "BSNL", "VODAFONE"])
        rows.append({
            "ts": ts, "msg_type": "OTP", "channel": "SMS", "operator": op,
            "status": "DELIVERED" if random.random() > 0.15 else "FAILED",
            "retry_count": 0,
            "delivery_ms": random.randint(1200, 4500),
            "error_code": None, "error_msg": None,
            "merchant_id": None, "terminal_id": None,
            "incident_id": inc_c, "environment": "prod",
        })

    # ── Scenario A: Apr 25 — MQTT handles merchant notif; SMS sends payment alerts ─
    for i in range(60):
        ts = _off(UPI_INC, seconds=random.randint(0, 5000))
        rows.append({
            "ts": ts, "msg_type": "PAYMENT_ALERT", "channel": "SMS", "operator": random.choice(OPERATORS),
            "status": "DELIVERED" if random.random() > 0.05 else "FAILED",
            "retry_count": 0,
            "delivery_ms": random.randint(900, 3200),
            "error_code": None, "error_msg": None,
            "merchant_id": None, "terminal_id": None,
            "incident_id": "INC-2026-0410", "environment": "prod",
        })

    conn.execute(text("""
        INSERT INTO ops_sms_delivery
            (ts, msg_type, channel, operator, status, retry_count, delivery_ms,
             error_code, error_msg, merchant_id, terminal_id, incident_id, environment)
        VALUES
            (:ts, :msg_type, :channel, :operator, :status, :retry_count, :delivery_ms,
             :error_code, :error_msg, :merchant_id, :terminal_id, :incident_id, :environment)
    """), rows)

    failed = sum(1 for r in rows if r["status"] in ("FAILED", "THROTTLED", "EXPIRED"))
    print(f"  ✓ ops_sms_delivery: {len(rows):,} rows | {failed} failed SMS/OTP records")


# =============================================================================
# TABLE 6 — ops_nac_events  (NAC terminal network authorization)
# =============================================================================

def create_nac_events_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_nac_events (
            id              SERIAL PRIMARY KEY,
            ts              TIMESTAMPTZ NOT NULL,
            terminal_id     VARCHAR(50),
            merchant_id     VARCHAR(50),
            event_type      VARCHAR(40) NOT NULL,  -- AUTH_SUCCESS | AUTH_FAILURE | SESSION_EXPIRED | RE_AUTH | IP_BLOCKED | SESSION_RENEWED
            ip_address      VARCHAR(45),
            network_type    VARCHAR(20),           -- WIFI | SIM_4G | SIM_2G | ETHERNET
            reason          TEXT,
            session_duration_mins INTEGER,
            resolved_by     VARCHAR(60),
            incident_id     VARCHAR(30),
            environment     VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_nac_ts ON ops_nac_events (ts DESC)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_nac_terminal ON ops_nac_events (terminal_id, ts)"))


def seed_nac_events(conn):
    conn.execute(text("DELETE FROM ops_nac_events"))
    rows = []

    # Pull real terminal IDs
    try:
        tids = conn.execute(text(
            "SELECT terminal_id, merchant_id FROM tid_master ORDER BY RANDOM() LIMIT 200"
        )).fetchall()
        tid_list = [(r[0], r[1]) for r in tids if r[0]]
    except Exception:
        tid_list = [(f"EP{60000+i:06d}", f"SP{53000+i:015d}") for i in range(40)]

    # ── Background: normal NAC auth/renewal events ────────────────────────────
    bg_start = dt.datetime(2026, 4, 10, 0, 0)
    for i in range(600):
        ts = bg_start + dt.timedelta(hours=random.uniform(0, 60 * 24))
        tid, mid = random.choice(tid_list)
        etype = random.choice(["AUTH_SUCCESS", "AUTH_SUCCESS", "AUTH_SUCCESS",
                                "SESSION_RENEWED", "SESSION_RENEWED", "AUTH_FAILURE"])
        rows.append({
            "ts": ts, "terminal_id": tid, "merchant_id": mid,
            "event_type": etype,
            "ip_address": f"10.{random.randint(0,10)}.{random.randint(0,254)}.{random.randint(1,254)}",
            "network_type": random.choice(["SIM_4G", "SIM_4G", "WIFI", "SIM_2G"]),
            "reason": None if etype in ("AUTH_SUCCESS", "SESSION_RENEWED") else "Credentials mismatch",
            "session_duration_mins": random.randint(120, 720),
            "resolved_by": None,
            "incident_id": None, "environment": "prod",
        })

    # ── Scenario D: Apr 20 14:00 — 15 terminals NAC session bulk expiry ───────
    inc_d = "INC-2026-0396"
    affected_terminals = tid_list[:15]  # first 15 terminals

    for i, (tid, mid) in enumerate(affected_terminals):
        # Session expiry at 14:00 (bulk — same TMS config window caused all to expire together)
        rows.append({
            "ts": NAC_INC + dt.timedelta(minutes=i % 3),
            "terminal_id": tid, "merchant_id": mid,
            "event_type": "SESSION_EXPIRED",
            "ip_address": f"10.{random.randint(0,5)}.{random.randint(0,254)}.{random.randint(1,254)}",
            "network_type": random.choice(["SIM_4G", "WIFI"]),
            "reason": "NAC session TTL expired simultaneously: bulk expiry caused by TMS config push "
                      "that reset session_lifetime_hours to 0 (config bug in DEP-2026-0089). "
                      "Terminals lost network authorization and went offline.",
            "session_duration_mins": None,
            "resolved_by": None,
            "incident_id": inc_d, "environment": "prod",
        })
        # Re-auth attempts — some fail first
        if i < 8:
            rows.append({
                "ts": NAC_INC + dt.timedelta(minutes=5 + i),
                "terminal_id": tid, "merchant_id": mid,
                "event_type": "AUTH_FAILURE",
                "ip_address": f"10.{random.randint(0,5)}.{random.randint(0,254)}.{random.randint(1,254)}",
                "network_type": random.choice(["SIM_4G", "WIFI"]),
                "reason": "Re-auth blocked: NAC policy requires TMS-signed certificate; "
                          "certificate regeneration pending TMS config fix.",
                "session_duration_mins": None,
                "resolved_by": None,
                "incident_id": inc_d, "environment": "prod",
            })
        # TMS pushes corrected config at 15:30, terminals re-authenticate
        rows.append({
            "ts": NAC_INC + dt.timedelta(hours=1, minutes=30 + i % 10),
            "terminal_id": tid, "merchant_id": mid,
            "event_type": "RE_AUTH",
            "ip_address": f"10.{random.randint(0,5)}.{random.randint(0,254)}.{random.randint(1,254)}",
            "network_type": random.choice(["SIM_4G", "WIFI"]),
            "reason": "TMS config corrected (session_lifetime_hours=12). Re-authentication successful.",
            "session_duration_mins": 720,
            "resolved_by": "TMS-AUTO-RECOVERY",
            "incident_id": inc_d, "environment": "prod",
        })

    conn.execute(text("""
        INSERT INTO ops_nac_events
            (ts, terminal_id, merchant_id, event_type, ip_address, network_type,
             reason, session_duration_mins, resolved_by, incident_id, environment)
        VALUES
            (:ts, :terminal_id, :merchant_id, :event_type, :ip_address, :network_type,
             :reason, :session_duration_mins, :resolved_by, :incident_id, :environment)
    """), rows)

    expired = sum(1 for r in rows if r["event_type"] == "SESSION_EXPIRED")
    print(f"  ✓ ops_nac_events: {len(rows):,} rows | {expired} session-expiry events (Scenario D: {len(affected_terminals)} terminals)")


# =============================================================================
# TABLE 7 — ops_tms_events  (DUX Connect TMS terminal config push events)
# =============================================================================

def create_tms_events_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_tms_events (
            id              SERIAL PRIMARY KEY,
            ts              TIMESTAMPTZ NOT NULL,
            event_type      VARCHAR(50) NOT NULL,  -- CONFIG_PUSH | FIRMWARE_PUSH | PARAM_UPDATE | KEY_INJECTION | CERT_RENEWAL | REBOOT_CMD
            deploy_id       VARCHAR(40),
            terminal_id     VARCHAR(50),
            merchant_id     VARCHAR(50),
            terminals_targeted INTEGER,
            terminals_success  INTEGER,
            terminals_failed   INTEGER,
            version_before  VARCHAR(40),
            version_after   VARCHAR(40),
            status          VARCHAR(20) NOT NULL,
            error_code      VARCHAR(60),
            error_msg       TEXT,
            triggered_by    VARCHAR(60),
            incident_id     VARCHAR(30),
            environment     VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tms_ts ON ops_tms_events (ts DESC)"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_tms_deploy ON ops_tms_events (deploy_id)"))


def seed_tms_events(conn):
    conn.execute(text("DELETE FROM ops_tms_events"))
    rows = []

    # ── Background: normal TMS pushes (weekly firmware + daily config) ────────
    for week in range(8):
        fw_ts = dt.datetime(2026, 4, 14) + dt.timedelta(weeks=week)
        rows.append({
            "ts": fw_ts, "event_type": "FIRMWARE_PUSH",
            "deploy_id": f"DEP-TMS-FW-{2026}-{week+1:03d}",
            "terminal_id": None, "merchant_id": None,
            "terminals_targeted": 803, "terminals_success": 803 - random.randint(0, 3),
            "terminals_failed": random.randint(0, 3),
            "version_before": f"v4.{6+week}.0", "version_after": f"v4.{7+week}.0",
            "status": "SUCCESS",
            "error_code": None, "error_msg": None,
            "triggered_by": "automated-weekly-release",
            "incident_id": None, "environment": "prod",
        })
    for day in range(60):
        cfg_ts = dt.datetime(2026, 4, 10, 2, 0) + dt.timedelta(days=day)
        rows.append({
            "ts": cfg_ts, "event_type": "CONFIG_PUSH",
            "deploy_id": f"DEP-TMS-CFG-{2026}-{day+1:04d}",
            "terminal_id": None, "merchant_id": None,
            "terminals_targeted": 803, "terminals_success": 803,
            "terminals_failed": 0,
            "version_before": None, "version_after": None,
            "status": "SUCCESS",
            "error_code": None, "error_msg": None,
            "triggered_by": "automated-nightly-sync",
            "incident_id": None, "environment": "prod",
        })

    # ── Scenario D: Apr 20 buggy config push that reset session_lifetime ─────
    inc_d = "INC-2026-0396"
    rows.append({
        "ts": dt.datetime(2026, 4, 20, 13, 45), "event_type": "CONFIG_PUSH",
        "deploy_id": "DEP-TMS-CFG-2026-0011-HOTFIX",
        "terminal_id": None, "merchant_id": None,
        "terminals_targeted": 803, "terminals_success": 803,
        "terminals_failed": 0,
        "version_before": "config-v2.14", "version_after": "config-v2.15",
        "status": "SUCCESS",  # reported success — the bug was silent
        "error_code": None,
        "error_msg": "Config v2.15 pushed. NOTE: field 'nac_session_lifetime_hours' "
                     "incorrectly set to 0 (should be 12) in config template. "
                     "All terminal NAC sessions will expire at next TTL check (14:00).",
        "triggered_by": "ops-engineer: Arun Kumar",
        "incident_id": inc_d, "environment": "prod",
    })
    # TMS rollback push at 15:20
    rows.append({
        "ts": dt.datetime(2026, 4, 20, 15, 20), "event_type": "CONFIG_PUSH",
        "deploy_id": "DEP-TMS-CFG-2026-0011-ROLLBACK",
        "terminal_id": None, "merchant_id": None,
        "terminals_targeted": 15, "terminals_success": 15,
        "terminals_failed": 0,
        "version_before": "config-v2.15", "version_after": "config-v2.14",
        "status": "SUCCESS",
        "error_code": None,
        "error_msg": "Emergency rollback to config-v2.14. nac_session_lifetime_hours restored to 12. "
                     "Affected terminals re-authenticating via NAC.",
        "triggered_by": "incident-bridge: Arun Kumar",
        "incident_id": inc_d, "environment": "prod",
    })

    # ── Scenario E: Jun 1 — routing table push correlates with PG latency ────
    rows.append({
        "ts": dt.datetime(2026, 6, 1, 15, 45), "event_type": "PARAM_UPDATE",
        "deploy_id": "DEP-TMS-ROUTING-2026-0041",
        "terminal_id": None, "merchant_id": None,
        "terminals_targeted": 803, "terminals_success": 803,
        "terminals_failed": 0,
        "version_before": "routing-table-v8.3", "version_after": "routing-table-v8.4",
        "status": "SUCCESS",
        "error_code": None,
        "error_msg": "VISA BIN routing table updated: new ICICI-VISA-PRIMARY endpoint URL. "
                     "NOTE: Endpoint change may cause transient connection timeouts while ISG PG "
                     "establishes new persistent connections (estimated 10-15 min warm-up).",
        "triggered_by": "automated-bin-table-update",
        "incident_id": "INC-2026-0548", "environment": "prod",
    })

    # Per-terminal events (key injection, cert renewal)
    try:
        tids = conn.execute(text(
            "SELECT terminal_id, merchant_id FROM tid_master ORDER BY RANDOM() LIMIT 50"
        )).fetchall()
        tid_list = [(r[0], r[1]) for r in tids if r[0]]
    except Exception:
        tid_list = [(f"EP{60000+i:06d}", f"SP{53000+i:015d}") for i in range(20)]

    for tid, mid in random.sample(tid_list, min(30, len(tid_list))):
        ts = dt.datetime(2026, 4, 10) + dt.timedelta(days=random.randint(0, 60), hours=random.randint(0, 23))
        rows.append({
            "ts": ts, "event_type": random.choice(["KEY_INJECTION", "CERT_RENEWAL"]),
            "deploy_id": f"DEP-TMS-KEY-{ts.strftime('%Y%m%d')}-{random.randint(100,999)}",
            "terminal_id": tid, "merchant_id": mid,
            "terminals_targeted": 1, "terminals_success": 1,
            "terminals_failed": 0,
            "version_before": None, "version_after": None,
            "status": "SUCCESS",
            "error_code": None, "error_msg": None,
            "triggered_by": "automated-key-rotation",
            "incident_id": None, "environment": "prod",
        })

    conn.execute(text("""
        INSERT INTO ops_tms_events
            (ts, event_type, deploy_id, terminal_id, merchant_id,
             terminals_targeted, terminals_success, terminals_failed,
             version_before, version_after, status, error_code, error_msg,
             triggered_by, incident_id, environment)
        VALUES
            (:ts, :event_type, :deploy_id, :terminal_id, :merchant_id,
             :terminals_targeted, :terminals_success, :terminals_failed,
             :version_before, :version_after, :status, :error_code, :error_msg,
             :triggered_by, :incident_id, :environment)
    """), rows)

    incident_rows = sum(1 for r in rows if r["incident_id"])
    print(f"  ✓ ops_tms_events: {len(rows):,} rows | {incident_rows} incident-linked events")


# =============================================================================
# Seed ops_incidents and ops_alerts for new scenarios
# =============================================================================

def seed_new_incidents_alerts(conn):
    """Add incident + alert records for Scenarios B, C, D, E."""
    new_incidents = [
        {
            "ticket_id": "INC-2026-0521", "title": "DCC rate cache stale — HPY forex feed timeout",
            "priority": "P2", "status": "RESOLVED",
            "category": "PAYMENT_PROCESSING", "affected_component": "HPY-DCC-ENGINE",
            "terminal_id": None, "merchant_id": None, "response_code": None,
            "created_at": DCC_INC,
            "updated_at": _off(DCC_INC, hours=3),
            "resolved_at": _off(DCC_INC, minutes=45),
            "assigned_to": "Vikram Nair", "team": "Payments Platform",
            "resolution_notes": "Reuters FX feed timed out. DCC engine switched to stale cache. "
                                 "Refreshed manually at 16:45 after upstream restored. "
                                 "EMI batch re-run scheduled for 03:00 next day.",
        },
        {
            "ticket_id": "INC-2026-0403", "title": "ISG MMS SMS gateway congestion — OTP failure rate 75%",
            "priority": "P2", "status": "RESOLVED",
            "category": "NOTIFICATION", "affected_component": "ISG-MMS-GATEWAY",
            "terminal_id": None, "merchant_id": None, "response_code": "05",
            "created_at": SMS_INC,
            "updated_at": _off(SMS_INC, hours=2, minutes=45),
            "resolved_at": _off(SMS_INC, hours=2, minutes=45),
            "assigned_to": "Sunita Rao", "team": "Notifications Platform",
            "resolution_notes": "JIO DLT filter throttled OTP messages due to spike in volume. "
                                 "ISG MMS queue drained after JIO rate limit window reset. "
                                 "Added dynamic throttle detection to MMS gateway.",
        },
        {
            "ticket_id": "INC-2026-0396", "title": "15 terminals offline — NAC session bulk expiry from TMS config bug",
            "priority": "P3", "status": "RESOLVED",
            "category": "TERMINAL_CONNECTIVITY", "affected_component": "DUX-CONNECT-TMS",
            "terminal_id": None, "merchant_id": None, "response_code": None,
            "created_at": NAC_INC,
            "updated_at": _off(NAC_INC, hours=1, minutes=40),
            "resolved_at": _off(NAC_INC, hours=1, minutes=40),
            "assigned_to": "Arun Kumar", "team": "Terminal Operations",
            "resolution_notes": "TMS config v2.15 incorrectly set nac_session_lifetime_hours=0. "
                                 "All terminal NAC sessions expired at 14:00. "
                                 "Rolled back to v2.14 at 15:20. All 15 terminals re-authenticated by 15:45.",
        },
        {
            "ticket_id": "INC-2026-0548", "title": "VISA code-91 spike — ISG PG VISA routing warm-up after BIN table update",
            "priority": "P2", "status": "IN_PROGRESS",
            "category": "PAYMENT_PROCESSING", "affected_component": "ISG-PG-VISA-PRIMARY",
            "terminal_id": None, "merchant_id": None, "response_code": "91",
            "created_at": PG_INC,
            "updated_at": _off(PG_INC, hours=1),
            "resolved_at": None,
            "assigned_to": "Deepak Sharma", "team": "Payments Platform",
            "resolution_notes": "BIN routing table v8.4 pushed at 15:45. New ICICI-VISA-PRIMARY "
                                 "endpoint requires persistent connection warm-up. ISG PG p99 latency "
                                 "spiked from 180ms to 4200ms. Lyra Switch healthy — this is PG-layer, "
                                 "not switch-layer. Auto-resolving as connections warm up.",
        },
    ]

    for inc in new_incidents:
        # Check if exists first
        exists = conn.execute(
            text("SELECT 1 FROM ops_incidents WHERE ticket_id = :tid"),
            {"tid": inc["ticket_id"]}
        ).fetchone()
        if not exists:
            conn.execute(text("""
                INSERT INTO ops_incidents
                    (ticket_id, title, priority, status, category, affected_component,
                     terminal_id, merchant_id, response_code,
                     created_at, updated_at, resolved_at, assigned_to, team, resolution_notes)
                VALUES
                    (:ticket_id, :title, :priority, :status, :category, :affected_component,
                     :terminal_id, :merchant_id, :response_code,
                     :created_at, :updated_at, :resolved_at, :assigned_to, :team, :resolution_notes)
            """), inc)

    new_alerts = [
        {
            "alert_name": "ISG PG VISA Latency Critical",
            "alert_type": "LATENCY", "severity": "HIGH",
            "is_active": True,
            "fired_at": PG_INC,
            "resolved_at": None,
            "component": "ISG-PG-VISA-PRIMARY", "terminal_id": None, "merchant_id": None,
            "metric_name": "p99_latency_ms", "metric_value": "4180",
            "threshold_value": "500",
            "sla_target": "p99 < 500ms", "sla_status": "BREACHED",
            "linked_incident": "INC-2026-0548", "acknowledged_by": "Deepak Sharma",
        },
        {
            "alert_name": "DCC Rate Cache Expired",
            "alert_type": "DATA_QUALITY", "severity": "HIGH",
            "is_active": False,
            "fired_at": DCC_INC,
            "resolved_at": _off(DCC_INC, minutes=45),
            "component": "HPY-DCC-ENGINE", "terminal_id": None, "merchant_id": None,
            "metric_name": "dcc_rate_age_minutes", "metric_value": "240",
            "threshold_value": "240",
            "sla_target": "Rate refresh < 4h", "sla_status": "BREACHED",
            "linked_incident": "INC-2026-0521", "acknowledged_by": "Vikram Nair",
        },
        {
            "alert_name": "SMS OTP Delivery Rate < 50%",
            "alert_type": "DELIVERY", "severity": "HIGH",
            "is_active": False,
            "fired_at": SMS_INC,
            "resolved_at": _off(SMS_INC, hours=2, minutes=45),
            "component": "ISG-MMS-GATEWAY", "terminal_id": None, "merchant_id": None,
            "metric_name": "otp_delivery_rate_pct", "metric_value": "25.3",
            "threshold_value": "95",
            "sla_target": "OTP delivery >= 95%", "sla_status": "BREACHED",
            "linked_incident": "INC-2026-0403", "acknowledged_by": "Sunita Rao",
        },
        {
            "alert_name": "15 Terminals Offline — NAC Expiry",
            "alert_type": "CONNECTIVITY", "severity": "MEDIUM",
            "is_active": False,
            "fired_at": NAC_INC,
            "resolved_at": _off(NAC_INC, hours=1, minutes=45),
            "component": "DUX-CONNECT-TMS", "terminal_id": None, "merchant_id": None,
            "metric_name": "offline_terminals", "metric_value": "15",
            "threshold_value": "5",
            "sla_target": "Offline terminals < 5", "sla_status": "BREACHED",
            "linked_incident": "INC-2026-0396", "acknowledged_by": "Arun Kumar",
        },
    ]

    for al in new_alerts:
        # Don't duplicate
        exists = conn.execute(
            text("SELECT 1 FROM ops_alerts WHERE alert_name = :n AND fired_at = :t"),
            {"n": al["alert_name"], "t": al["fired_at"]}
        ).fetchone()
        if not exists:
            conn.execute(text("""
                INSERT INTO ops_alerts
                    (alert_name, alert_type, severity, is_active, fired_at, resolved_at,
                     component, terminal_id, merchant_id, metric_name, metric_value,
                     threshold_value, sla_target, sla_status, linked_incident, acknowledged_by)
                VALUES
                    (:alert_name, :alert_type, :severity, :is_active, :fired_at, :resolved_at,
                     :component, :terminal_id, :merchant_id, :metric_name, :metric_value,
                     :threshold_value, :sla_target, :sla_status, :linked_incident, :acknowledged_by)
            """), al)

    # Seed ownership + runbooks for new components
    new_ownership = [
        {
            "component_id": "ISG-PG-VISA-PRIMARY", "component_type": "SERVICE",
            "team_name": "Payments Platform", "team_email": "payments-platform@icici.in",
            "primary_contact": "Deepak Sharma",
            "oncall_contact": "Deepak Sharma +91-98765-22334",
            "escalation_l1": "Karthik Subramaniam", "escalation_l2": "CTO",
            "sla_tier": "P1/P2/P3",
            "runbook_ids": "RBK-008",
            "notes": "Owns ISG PG routing. BIN table changes require ops approval.",
        },
        {
            "component_id": "HPY-DCC-ENGINE", "component_type": "SERVICE",
            "team_name": "Payments Platform", "team_email": "payments-platform@icici.in",
            "primary_contact": "Vikram Nair",
            "oncall_contact": "Vikram Nair +91-98765-33445",
            "escalation_l1": "Karthik Subramaniam", "escalation_l2": "CTO",
            "sla_tier": "P1/P2/P3",
            "runbook_ids": "RBK-009",
            "notes": "HPY EMI processor + DCC engine. Forex feed from Reuters.",
        },
        {
            "component_id": "ISG-MMS-GATEWAY", "component_type": "SERVICE",
            "team_name": "Notifications Platform", "team_email": "notifications@icici.in",
            "primary_contact": "Sunita Rao",
            "oncall_contact": "Sunita Rao +91-98765-44556",
            "escalation_l1": "Rahul Mehta", "escalation_l2": "CTO",
            "sla_tier": "P1/P2/P3",
            "runbook_ids": "RBK-010",
            "notes": "SMS/Email delivery via ISG MMS. OTP SLA: delivery < 30s.",
        },
        {
            "component_id": "DUX-CONNECT-TMS", "component_type": "SERVICE",
            "team_name": "Terminal Operations", "team_email": "terminal-ops@icici.in",
            "primary_contact": "Arun Kumar",
            "oncall_contact": "Arun Kumar +91-98765-55667",
            "escalation_l1": "Priya Nair", "escalation_l2": "CTO",
            "sla_tier": "P1/P2/P3",
            "runbook_ids": "RBK-011",
            "notes": "DUX Connect TMS. All config/firmware changes need change review.",
        },
    ]

    for ow in new_ownership:
        exists = conn.execute(
            text("SELECT 1 FROM ops_ownership_map WHERE component_id = :cid"),
            {"cid": ow["component_id"]}
        ).fetchone()
        if not exists:
            conn.execute(text("""
                INSERT INTO ops_ownership_map
                    (component_id, component_type, team_name, team_email,
                     primary_contact, oncall_contact, escalation_l1, escalation_l2,
                     sla_tier, runbook_ids, notes)
                VALUES
                    (:component_id, :component_type, :team_name, :team_email,
                     :primary_contact, :oncall_contact, :escalation_l1, :escalation_l2,
                     :sla_tier, :runbook_ids, :notes)
            """), ow)

    new_runbooks = [
        {
            "runbook_id": "RBK-008",
            "title": "ISG PG Latency Spike — VISA Routing Recovery",
            "trigger": "p99 latency > 500ms on ISG PG VISA endpoint",
            "response_code": "91",
            "component": "ISG-PG-VISA-PRIMARY",
            "steps": json.dumps([
                "1. Confirm PG layer issue: get_isg_pg_metrics(bank_id='ICICI-VISA-PRIMARY') — check p99 latency vs Lyra Switch status",
                "2. If switch healthy but PG degraded → PG-layer issue, NOT switch-layer",
                "3. Check ops_tms_events for recent BIN routing table updates (last 2h)",
                "4. If BIN table recently updated → connection warm-up expected (10-15 min), monitor",
                "5. If no recent update → escalate to Deepak Sharma (Payments Platform)",
                "6. Check ops_db_health for pg-txn-primary pool saturation (retry flood can exhaust it)",
                "7. If persistent (>20 min): request ISG PG failover to ICICI-VISA-SECONDARY",
                "8. After failover: run regression test batch of 50 VISA txns to confirm",
            ]),
            "severity": "P2",
            "owner_team": "Payments Platform",
        },
        {
            "runbook_id": "RBK-009",
            "title": "DCC Rate Cache Stale — Emergency Forex Feed Recovery",
            "trigger": "DCC_RATE_STALE alert OR DCC failure rate > 5%",
            "response_code": None,
            "component": "HPY-DCC-ENGINE",
            "steps": json.dumps([
                "1. Confirm: get_emi_dcc_status() — check DCC_RATE_STALE or DCC_RATE_REFRESH FAILED events",
                "2. Check ops_logs for HPY DCC engine errors: search_logs(source='dux_core', keyword='DCC')",
                "3. Verify forex feed connectivity: curl https://forex.reuters.com/health (internal proxy)",
                "4. If feed down → enable fallback: POST /api/hpy/dcc/enable-fallback (switches to no-DCC routing)",
                "5. Contact Reuters FX support (oncall: HPY helpdesk +91-11-2345-6789)",
                "6. Once feed restored: POST /api/hpy/dcc/force-refresh to pull new rates",
                "7. Re-run any PARTIAL EMI batches: trigger via get_batch_jobs job_name='EMI_DCC_REPROCESS'",
                "8. Communicate to affected merchants: DCC unavailable during window, transactions processed in INR",
            ]),
            "severity": "P2",
            "owner_team": "Payments Platform",
        },
        {
            "runbook_id": "RBK-010",
            "title": "SMS OTP Gateway Congestion",
            "trigger": "OTP delivery rate < 95% OR ISG MMS queue depth alert",
            "response_code": "05",
            "component": "ISG-MMS-GATEWAY",
            "steps": json.dumps([
                "1. Confirm: get_sms_delivery_stats(msg_type='OTP', status='FAILED') — check failure rate by operator",
                "2. Identify affected operators: if JIO only → DLT throttle issue; if all → gateway issue",
                "3. Check ISG MMS queue depth: search_logs(source='api_gateway', keyword='MMS gateway')",
                "4. JIO DLT throttle: wait for rate window reset (typically 1h) OR switch OTP template",
                "5. Gateway congestion: increase ISG MMS thread pool via ops portal → Settings → MMS → Concurrency",
                "6. Check if code-05 spike is correlated: this IS the root cause if OTP failure matches timing",
                "7. Communicate to merchants: OTP delays may cause apparent card declines — NOT issuer fraud issue",
                "8. Alert Sunita Rao (Notifications Platform) for sustained outage > 30 min",
            ]),
            "severity": "P2",
            "owner_team": "Notifications Platform",
        },
        {
            "runbook_id": "RBK-011",
            "title": "NAC Bulk Session Expiry — TMS Config Recovery",
            "trigger": "Bulk terminal offline alert (>5 terminals simultaneously)",
            "response_code": None,
            "component": "DUX-CONNECT-TMS",
            "steps": json.dumps([
                "1. Confirm: get_nac_events(event_type='SESSION_EXPIRED') — check if bulk expiry (same timestamp)",
                "2. If bulk expiry → TMS config change likely. Check get_tms_events(event_type='CONFIG_PUSH') last 6h",
                "3. Review TMS config diff: look for nac_session_lifetime_hours, cert_validity, network_policy fields",
                "4. If config bug confirmed → immediate rollback: DEP-TMS-CFG-ROLLBACK via DUX Connect portal",
                "5. Push corrected config to affected terminals (ops_nac_events gives terminal list)",
                "6. Monitor re-authentication: get_nac_events(event_type='RE_AUTH') — should see within 5 min",
                "7. Verify connectivity restored: find_offline_terminals(hours=1) should return 0",
                "8. File post-incident: TMS config changes require peer review before push",
            ]),
            "severity": "P3",
            "owner_team": "Terminal Operations",
        },
    ]

    for rb in new_runbooks:
        exists = conn.execute(
            text("SELECT 1 FROM ops_runbooks WHERE runbook_id = :rid"),
            {"rid": rb["runbook_id"]}
        ).fetchone()
        if not exists:
            conn.execute(text("""
                INSERT INTO ops_runbooks
                    (runbook_id, title, applies_to, trigger, owner_team, steps)
                VALUES
                    (:runbook_id, :title, :applies_to, :trigger, :owner_team, :steps)
            """), {
                "runbook_id": rb["runbook_id"],
                "title": rb["title"],
                "applies_to": rb.get("component") or rb.get("response_code") or "OPS",
                "trigger": rb["trigger"],
                "owner_team": rb["owner_team"],
                "steps": rb["steps"],
            })

    print(f"  ✓ ops_incidents: +4 new | ops_alerts: +4 new | ops_ownership_map: +4 new | ops_runbooks: +4 new")


# =============================================================================
# Main
# =============================================================================

def main():
    print("=== medium_low_priority_seed.py ===")
    print(f"Target DB: {DB}")
    print()

    with engine.begin() as conn:
        print("Creating tables…")
        create_isg_pg_table(conn)
        create_emi_dcc_table(conn)
        create_db_health_table(conn)
        create_crm_tickets_table(conn)
        create_sms_delivery_table(conn)
        create_nac_events_table(conn)
        create_tms_events_table(conn)
        print("  ✓ 7 tables created/verified")
        print()

        print("Seeding data…")
        seed_isg_pg_metrics(conn)
        seed_emi_dcc_events(conn)
        seed_db_health(conn)
        seed_crm_tickets(conn)
        seed_sms_delivery(conn)
        seed_nac_events(conn)
        seed_tms_events(conn)
        seed_new_incidents_alerts(conn)

    print()
    print("✅ Done. 7 new tables + 4 incidents + 4 runbooks ready.")
    print()
    print("Correlated scenarios:")
    print("  A (Apr 25) — UPI ghost payments + CRM spike (47 tickets) + Redis saturation")
    print("  B (May 15) — DCC rate stale + EMI batch partial + MongoDB replication lag")
    print("  C (Apr 18) — SMS OTP gateway congestion + 63 OTP complaints + code-05 correlation")
    print("  D (Apr 20) — NAC bulk session expiry (15 terminals) + TMS config bug + rollback")
    print("  E (Jun 01) — ISG PG VISA latency spike + code-91 + BIN table routing update")


if __name__ == "__main__":
    main()
