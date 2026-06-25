"""
kafka_mqtt_logs_seed.py — Seed Kafka consumer lag, MQTT delivery, and structured log tables.

Creates and populates three new tables that model the real ICICI acquiring architecture:

  ops_kafka_lag        — Kafka consumer group lag snapshots per topic
  ops_mqtt_delivery    — MQTT payment notification delivery records per merchant
  ops_logs             — Structured application logs from dux_core, api_gateway,
                         kafka, mqtt_broker, redis, tms, switch

All data is correlated to the 2026-04-25 10:00–10:44 UPI callback failure incident
(INC-2026-0410) so the ops agent can tell a complete causal story:

  10:02 — MQTT broker starts dropping connections to NPCI callback endpoint
  10:02 — Kafka merchant-notification-svc consumer starts lagging
  10:15 — Kafka lag reaches 4,200 messages; CRITICAL threshold breached
  10:15 — Redis connection pool hits 98% utilisation (notification retries flooding it)
  10:44 — NPCI circuit restored; MQTT broker reconnects
  10:50 — Kafka lag starts draining; DUX Core callback re-delivery begins
  11:30 — Kafka lag cleared; 94 of 134 ghost payments resolved; 40 still stuck

Run from project root:
    python Seed_scripts/kafka_mqtt_logs_seed.py
"""
from __future__ import annotations

import os
import sys
import json
import random
import datetime as dt

# ── Path fix so we can import api_server's engine helper ─────────────────────
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/duxiq_local",
)
engine = create_engine(DATABASE_URL, echo=False)

# ── Incident anchor ───────────────────────────────────────────────────────────
INC_DATE = dt.date(2026, 4, 25)
INCIDENT_START = dt.datetime(2026, 4, 25, 10, 2, 0)
INCIDENT_END   = dt.datetime(2026, 4, 25, 10, 44, 0)
CIRCUIT_RESTORE = dt.datetime(2026, 4, 25, 10, 44, 0)
KAFKA_CLEAR     = dt.datetime(2026, 4, 25, 11, 30, 0)

random.seed(42)


# ─────────────────────────────────────────────────────────────────────────────
# 1. ops_kafka_lag
# ─────────────────────────────────────────────────────────────────────────────

def create_kafka_lag_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_kafka_lag (
            id               SERIAL PRIMARY KEY,
            ts               TIMESTAMPTZ NOT NULL,
            topic            VARCHAR(120) NOT NULL,
            consumer_group   VARCHAR(120) NOT NULL,
            partition_no     INTEGER NOT NULL DEFAULT 0,
            current_offset   BIGINT NOT NULL,
            log_end_offset   BIGINT NOT NULL,
            lag_messages     BIGINT NOT NULL,
            lag_seconds      INTEGER,
            broker_id        VARCHAR(60),
            status           VARCHAR(20) NOT NULL DEFAULT 'OK',
            environment      VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_kafka_lag_ts ON ops_kafka_lag (ts DESC)"
    ))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_kafka_lag_topic ON ops_kafka_lag (topic, consumer_group)"
    ))


KAFKA_TOPICS = [
    # (topic, consumer_group, normal_lag, partition_count)
    ("upi-callback-events",      "merchant-notification-svc",  5,   3),
    ("upi-callback-events",      "audit-log-consumer",        10,   3),
    ("upi-settlement-advice",    "settlement-processor",        3,   2),
    ("upi-settlement-advice",    "recon-pipeline",             8,   2),
    ("payment-audit-events",     "audit-log-consumer",        12,   4),
    ("pos-txn-events",           "analytics-consumer",          2,   6),
    ("pos-txn-events",           "fraud-detection-svc",         4,   6),
    ("heartbeat-events",         "device-health-svc",           1,   2),
    ("settlement-batch-results", "ops-notification-svc",        2,   1),
]

def seed_kafka_lag(conn):
    conn.execute(text("DELETE FROM ops_kafka_lag"))

    rows = []

    # Generate 48h of 5-minute snapshots (2026-04-24 10:00 → 2026-04-26 10:00)
    base_ts = dt.datetime(2026, 4, 24, 10, 0, 0)
    snap_count = 576  # 48h × 12 snaps/hour

    base_offsets = {t[0]: random.randint(1_000_000, 5_000_000) for t in KAFKA_TOPICS}

    for snap_i in range(snap_count):
        ts = base_ts + dt.timedelta(minutes=5 * snap_i)
        in_incident  = INCIDENT_START <= ts <= CIRCUIT_RESTORE
        recovering   = CIRCUIT_RESTORE < ts <= KAFKA_CLEAR
        # How far into the incident / recovery?
        incident_minutes = max(0, (ts - INCIDENT_START).total_seconds() / 60) if in_incident else 0
        recover_minutes  = max(0, (ts - CIRCUIT_RESTORE).total_seconds() / 60) if recovering else 0

        for (topic, cg, normal_lag, n_parts) in KAFKA_TOPICS:
            affected = topic in ("upi-callback-events", "upi-settlement-advice", "payment-audit-events")

            for part in range(n_parts):
                base_off = base_offsets[topic] + part * 500_000 + snap_i * random.randint(200, 800)
                if in_incident and affected:
                    # Lag builds up over incident duration
                    ramp = min(1.0, incident_minutes / 13.0)  # full lag at ~13 min
                    if topic == "upi-callback-events" and cg == "merchant-notification-svc":
                        extra_lag = int(4200 * ramp / n_parts)
                    elif topic == "upi-settlement-advice":
                        extra_lag = int(1800 * ramp / n_parts)
                    else:
                        extra_lag = int(900 * ramp / n_parts)
                    lag = normal_lag + extra_lag + random.randint(-2, 5)
                elif recovering and affected:
                    # Lag drains over recovery duration
                    drain = min(1.0, recover_minutes / 46.0)  # clears in ~46 min
                    if topic == "upi-callback-events" and cg == "merchant-notification-svc":
                        peak_lag = 4200 // n_parts
                    elif topic == "upi-settlement-advice":
                        peak_lag = 1800 // n_parts
                    else:
                        peak_lag = 900 // n_parts
                    lag = max(0, int(peak_lag * (1 - drain))) + random.randint(0, 3)
                else:
                    lag = normal_lag + random.randint(-2, 8)

                lag = max(0, lag)
                log_end = base_off + lag
                # Approx lag_seconds: assume 0.5 msgs/sec throughput per partition
                lag_secs = int(lag / max(0.5, random.uniform(0.3, 1.2)))

                if lag > 3000:
                    status = "CRITICAL"
                elif lag > 500:
                    status = "LAGGING"
                elif lag > 100:
                    status = "SLOW"
                else:
                    status = "OK"

                broker_id = f"kafka-broker-0{(part % 3) + 1}"
                rows.append({
                    "ts": ts,
                    "topic": topic,
                    "consumer_group": cg,
                    "partition_no": part,
                    "current_offset": base_off,
                    "log_end_offset": log_end,
                    "lag_messages": lag,
                    "lag_seconds": lag_secs,
                    "broker_id": broker_id,
                    "status": status,
                    "environment": "prod",
                })

    conn.execute(text("""
        INSERT INTO ops_kafka_lag
            (ts, topic, consumer_group, partition_no, current_offset, log_end_offset,
             lag_messages, lag_seconds, broker_id, status, environment)
        VALUES
            (:ts, :topic, :consumer_group, :partition_no, :current_offset, :log_end_offset,
             :lag_messages, :lag_seconds, :broker_id, :status, :environment)
    """), rows)

    print(f"  ✓ ops_kafka_lag: {len(rows):,} rows inserted")
    # Print peak stats
    peak = max(rows, key=lambda r: r["lag_messages"])
    print(f"    Peak lag: topic={peak['topic']} cg={peak['consumer_group']} "
          f"partition={peak['partition_no']} lag={peak['lag_messages']} msgs "
          f"at {peak['ts']}")


# ─────────────────────────────────────────────────────────────────────────────
# 2. ops_mqtt_delivery
# ─────────────────────────────────────────────────────────────────────────────

def create_mqtt_delivery_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_mqtt_delivery (
            id                  SERIAL PRIMARY KEY,
            ts                  TIMESTAMPTZ NOT NULL,
            merchant_id         VARCHAR(50),
            terminal_id         VARCHAR(50),
            notification_type   VARCHAR(60) NOT NULL,
            payload_size_bytes  INTEGER,
            status              VARCHAR(20) NOT NULL,
            retry_count         INTEGER DEFAULT 0,
            last_attempt_ts     TIMESTAMPTZ,
            error_code          VARCHAR(60),
            error_msg           TEXT,
            topic               VARCHAR(120),
            broker_id           VARCHAR(60),
            environment         VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_mqtt_delivery_ts ON ops_mqtt_delivery (ts DESC)"
    ))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_mqtt_delivery_merchant ON ops_mqtt_delivery (merchant_id, ts)"
    ))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_mqtt_delivery_status ON ops_mqtt_delivery (status, ts)"
    ))


def seed_mqtt_delivery(conn):
    conn.execute(text("DELETE FROM ops_mqtt_delivery"))

    rows = []

    # Pull ghost merchant/terminal IDs from the ghost payment transactions seeded earlier
    try:
        ghost_txns = conn.execute(text("""
            SELECT DISTINCT merchant_id, terminal_id
            FROM pos_transaction_details
            WHERE response_code = '00'
              AND settlement_status = 'PENDING'
              AND payment_channel IN ('SQR', 'DQR')
              AND transaction_date::date = '2026-04-25'
            LIMIT 60
        """)).fetchall()
        ghost_pairs = [(r[0], r[1]) for r in ghost_txns]
    except Exception:
        ghost_pairs = []

    if not ghost_pairs:
        # Fallback: use generic IDs
        ghost_pairs = [(f"SP00000000053{i:02d}", f"EP{60000+i:06d}") for i in range(30)]

    # 1. Normal pre-incident deliveries: 2026-04-25 08:00–10:01  (all DELIVERED)
    pre_start = dt.datetime(2026, 4, 25, 8, 0, 0)
    for i in range(240):
        ts = pre_start + dt.timedelta(seconds=random.randint(0, 7260))
        mid, tid = random.choice(ghost_pairs)
        rows.append({
            "ts": ts,
            "merchant_id": mid,
            "terminal_id": tid,
            "notification_type": random.choice(["PAYMENT_SUCCESS", "PAYMENT_SUCCESS", "STATUS_UPDATE"]),
            "payload_size_bytes": random.randint(512, 2048),
            "status": "DELIVERED",
            "retry_count": 0,
            "last_attempt_ts": ts,
            "error_code": None,
            "error_msg": None,
            "topic": "merchant/payment/notify",
            "broker_id": "mqtt-broker-01",
            "environment": "prod",
        })

    # 2. Incident window: 2026-04-25 10:02–10:44  (FAILED / RETRYING / EXPIRED)
    #    One PAYMENT_SUCCESS notification per ghost transaction
    error_codes = ["ERR_BROKER_CONN_REFUSED", "ERR_ACK_TIMEOUT", "ERR_SESSION_EXPIRED"]
    error_msgs  = [
        "MQTT broker connection refused: NPCI-UPI-CHN endpoint unreachable",
        "ACK timeout after 30s: merchant subscription session inactive",
        "Session expired: client reconnect required",
    ]
    incident_ts_range = (INCIDENT_START, INCIDENT_END)
    for idx, (mid, tid) in enumerate(ghost_pairs):
        # 134 ghost txns, but ghost_pairs may be <=60; iterate to cover ~134
        for rep in range(2 if len(ghost_pairs) < 67 else 1):
            ts = INCIDENT_START + dt.timedelta(seconds=random.randint(0, 2520))
            retries = random.randint(1, 3)
            ei = random.randint(0, len(error_codes) - 1)
            last_attempt = ts + dt.timedelta(seconds=retries * 30)
            # After 3 retries → EXPIRED; less → FAILED or RETRYING
            status = "EXPIRED" if retries >= 3 else ("RETRYING" if retries == 2 else "FAILED")
            rows.append({
                "ts": ts,
                "merchant_id": mid,
                "terminal_id": tid,
                "notification_type": "PAYMENT_SUCCESS",
                "payload_size_bytes": random.randint(800, 1800),
                "status": status,
                "retry_count": retries,
                "last_attempt_ts": last_attempt,
                "error_code": error_codes[ei],
                "error_msg": error_msgs[ei],
                "topic": "merchant/payment/notify",
                "broker_id": "mqtt-broker-01",
                "environment": "prod",
            })

    # 3. Recovery: 2026-04-25 10:44–12:00  (mix of DELIVERED after re-delivery, and still FAILED)
    recover_start = dt.datetime(2026, 4, 25, 10, 45, 0)
    for i in range(94):  # 94 of 134 ghost txns re-delivered successfully
        mid, tid = ghost_pairs[i % len(ghost_pairs)]
        ts = recover_start + dt.timedelta(seconds=random.randint(0, 4500))
        rows.append({
            "ts": ts,
            "merchant_id": mid,
            "terminal_id": tid,
            "notification_type": "PAYMENT_SUCCESS",
            "payload_size_bytes": random.randint(800, 1800),
            "status": "DELIVERED",
            "retry_count": 1,
            "last_attempt_ts": ts,
            "error_code": None,
            "error_msg": None,
            "topic": "merchant/payment/notify",
            "broker_id": "mqtt-broker-01",
            "environment": "prod",
        })
    for i in range(40):  # 40 still stuck — need manual re-delivery
        mid, tid = ghost_pairs[i % len(ghost_pairs)]
        ts = recover_start + dt.timedelta(seconds=random.randint(0, 1800))
        rows.append({
            "ts": ts,
            "merchant_id": mid,
            "terminal_id": tid,
            "notification_type": "PAYMENT_SUCCESS",
            "payload_size_bytes": random.randint(800, 1800),
            "status": "FAILED",
            "retry_count": 3,
            "last_attempt_ts": ts + dt.timedelta(seconds=90),
            "error_code": "ERR_MAX_RETRIES_EXCEEDED",
            "error_msg": "Max retry attempts (3) exceeded; manual re-delivery required via CALLBACK_REDELIVERY_JOB",
            "topic": "merchant/payment/notify",
            "broker_id": "mqtt-broker-01",
            "environment": "prod",
        })

    # 4. Normal background deliveries for other days (last 7 days)
    bkg_start = dt.datetime(2026, 6, 3, 0, 0, 0)  # anchor - 6 days
    for i in range(600):
        ts = bkg_start + dt.timedelta(hours=random.uniform(0, 144))
        mid, tid = random.choice(ghost_pairs)
        rows.append({
            "ts": ts,
            "merchant_id": mid,
            "terminal_id": tid,
            "notification_type": random.choice(["PAYMENT_SUCCESS", "PAYMENT_SUCCESS",
                                                 "PAYMENT_FAILURE", "STATUS_UPDATE"]),
            "payload_size_bytes": random.randint(300, 2048),
            "status": "DELIVERED" if random.random() < 0.97 else "FAILED",
            "retry_count": 0,
            "last_attempt_ts": ts,
            "error_code": None,
            "error_msg": None,
            "topic": "merchant/payment/notify",
            "broker_id": f"mqtt-broker-0{random.randint(1, 2)}",
            "environment": "prod",
        })

    conn.execute(text("""
        INSERT INTO ops_mqtt_delivery
            (ts, merchant_id, terminal_id, notification_type, payload_size_bytes,
             status, retry_count, last_attempt_ts, error_code, error_msg,
             topic, broker_id, environment)
        VALUES
            (:ts, :merchant_id, :terminal_id, :notification_type, :payload_size_bytes,
             :status, :retry_count, :last_attempt_ts, :error_code, :error_msg,
             :topic, :broker_id, :environment)
    """), rows)

    failed = sum(1 for r in rows if r["status"] in ("FAILED", "EXPIRED"))
    delivered = sum(1 for r in rows if r["status"] == "DELIVERED")
    print(f"  ✓ ops_mqtt_delivery: {len(rows):,} rows inserted "
          f"({failed} FAILED/EXPIRED, {delivered} DELIVERED)")


# ─────────────────────────────────────────────────────────────────────────────
# 3. ops_logs
# ─────────────────────────────────────────────────────────────────────────────

def create_logs_table(conn):
    conn.execute(text("""
        CREATE TABLE IF NOT EXISTS ops_logs (
            id           SERIAL PRIMARY KEY,
            ts           TIMESTAMPTZ NOT NULL,
            source       VARCHAR(50) NOT NULL,
            level        VARCHAR(10) NOT NULL,
            component    VARCHAR(100),
            message      TEXT NOT NULL,
            context      JSONB,
            trace_id     VARCHAR(64),
            merchant_id  VARCHAR(50),
            terminal_id  VARCHAR(50),
            incident_id  VARCHAR(30),
            environment  VARCHAR(20) DEFAULT 'prod'
        )
    """))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_ops_logs_ts ON ops_logs (ts DESC)"
    ))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_ops_logs_source_level ON ops_logs (source, level, ts DESC)"
    ))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_ops_logs_incident ON ops_logs (incident_id)"
    ))
    conn.execute(text(
        "CREATE INDEX IF NOT EXISTS idx_ops_logs_message ON ops_logs USING gin(to_tsvector('english', message))"
    ))


def _ts_offset(base: dt.datetime, seconds: int) -> dt.datetime:
    return base + dt.timedelta(seconds=seconds)


def seed_logs(conn):
    conn.execute(text("DELETE FROM ops_logs"))

    rows = []
    inc = "INC-2026-0410"

    # ── Baseline healthy logs (2026-04-25 09:00–10:01) ──────────────────────

    baseline_msgs = [
        ("dux_core",    "INFO",  "PaymentProcessor",       "Authorization request processed: terminal={tid} rc=00 amount=₹{amt}",  None),
        ("dux_core",    "INFO",  "UPICallbackDispatcher",  "Callback dispatched successfully to merchant={mid} for txn={txn}",     None),
        ("api_gateway", "INFO",  "WAF",                     "Request authorized: endpoint=/api/v1/pay/authorize latency=42ms",      None),
        ("api_gateway", "INFO",  "RateLimiter",             "Rate check passed: client_ip=10.0.1.{x} requests=34/60s",             None),
        ("kafka",       "INFO",  "ProducerMetrics",         "Topic upi-callback-events: messages_produced=128 acks=128 latency=6ms", None),
        ("mqtt_broker", "INFO",  "ConnectionManager",       "Merchant subscription active: broker=mqtt-broker-01 sessions=847",    None),
        ("redis",       "INFO",  "ConnectionPool",          "Pool status: active=12 idle=88 waiting=0 utilization=12%",             None),
        ("tms",         "INFO",  "HeartbeatSweep",          "Heartbeat sweep complete: 803 terminals reported OK",                  None),
    ]
    baseline_start = dt.datetime(2026, 4, 25, 9, 0, 0)
    for i in range(180):
        ts = baseline_start + dt.timedelta(seconds=random.randint(0, 3660))
        src, lvl, comp, msg_tpl, ctx = random.choice(baseline_msgs)
        msg = msg_tpl.format(
            tid=f"EP{random.randint(60000,62000):06d}",
            mid=f"SP{random.randint(53000,55000):011d}",
            txn=f"TXN2026042500{random.randint(100,999):03d}",
            amt=random.randint(100, 9999),
            x=random.randint(1, 254),
        )
        rows.append({
            "ts": ts, "source": src, "level": lvl, "component": comp,
            "message": msg, "context": None, "trace_id": None,
            "merchant_id": None, "terminal_id": None,
            "incident_id": None, "environment": "prod",
        })

    # ── Incident onset: 10:02 — MQTT broker starts dropping connections ──────

    rows.append({
        "ts": _ts_offset(INCIDENT_START, 0),
        "source": "mqtt_broker", "level": "ERROR",
        "component": "NPCICallbackChannel",
        "message": "Connection to NPCI-UPI-CHN callback endpoint lost: "
                   "circuit CIRCUIT_DEGRADED event received, dropping 0 queued messages",
        "context": json.dumps({"circuit": "NPCI-UPI-CHN", "broker": "mqtt-broker-01",
                                "active_sessions": 847, "queued_messages": 0}),
        "trace_id": "tr-0420-9a1b2c", "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })
    rows.append({
        "ts": _ts_offset(INCIDENT_START, 4),
        "source": "dux_core", "level": "ERROR",
        "component": "UPICallbackDispatcher",
        "message": "MQTT publish failed for PAYMENT_SUCCESS notification: "
                   "broker connection refused (NPCI circuit degraded)",
        "context": json.dumps({"broker": "mqtt-broker-01", "topic": "merchant/payment/notify",
                                "error": "ERR_BROKER_CONN_REFUSED", "retry_scheduled": True}),
        "trace_id": "tr-0420-9a1b2c", "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })
    rows.append({
        "ts": _ts_offset(INCIDENT_START, 8),
        "source": "kafka", "level": "WARN",
        "component": "ConsumerGroupCoordinator",
        "message": "Consumer group merchant-notification-svc: lag on topic "
                   "upi-callback-events rising (lag=47) — possible downstream slowdown",
        "context": json.dumps({"topic": "upi-callback-events", "consumer_group": "merchant-notification-svc",
                                "lag": 47, "threshold": 100}),
        "trace_id": None, "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })

    # ── 10:05–10:15: escalating errors ──────────────────────────────────────
    escalation_logs = [
        (5*60,  "dux_core",    "ERROR",  "UPICallbackDispatcher",
         "Callback delivery failed for 23 transactions: MQTT broker offline, queuing for retry",
         {"failed_txns": 23, "queued_for_retry": 23, "retry_job": "CALLBACK_REDELIVERY_JOB"}),
        (5*60,  "mqtt_broker", "ERROR",  "NPCICallbackChannel",
         "Retry attempt 1 failed: NPCI-UPI-CHN endpoint still unreachable (timeout=30s)",
         {"circuit": "NPCI-UPI-CHN", "attempt": 1, "next_retry_in": "30s"}),
        (7*60,  "redis",       "WARN",   "ConnectionPool",
         "Pool utilization at 71%: notification retry flood causing cache contention",
         {"utilization_pct": 71, "active": 71, "idle": 29, "waiting": 4}),
        (9*60,  "dux_core",    "ERROR",  "UPICallbackDispatcher",
         "Callback delivery failed for 89 transactions: cumulative ghost payment count rising",
         {"failed_txns": 89, "total_ghost_txns": 89, "affected_channels": ["SQR", "DQR"]}),
        (11*60, "kafka",       "ERROR",  "ConsumerGroupCoordinator",
         "Consumer group merchant-notification-svc CRITICAL lag: 1240 messages behind on "
         "upi-callback-events — notification pipeline stalled",
         {"topic": "upi-callback-events", "consumer_group": "merchant-notification-svc",
          "lag": 1240, "threshold": 500}),
        (12*60, "dux_core",    "WARN",   "BatchJobScheduler",
         "CALLBACK_REDELIVERY_JOB scheduled but cannot start: MQTT broker still offline",
         {"job": "CALLBACK_REDELIVERY_JOB", "status": "WAITING", "blocker": "ERR_MQTT_BROKER_OFFLINE"}),
        (13*60, "redis",       "WARN",   "ConnectionPool",
         "Pool utilization at 98%: near saturation — some notification writes being queued",
         {"utilization_pct": 98, "active": 98, "idle": 2, "waiting": 12}),
        (13*60, "kafka",       "ERROR",  "ConsumerGroupCoordinator",
         "Consumer group merchant-notification-svc CRITICAL lag: 4200 messages behind — "
         "SLA breach: processing delay > 15 minutes",
         {"topic": "upi-callback-events", "consumer_group": "merchant-notification-svc",
          "lag": 4200, "lag_seconds": 1260, "sla_breach": True}),
    ]
    for offset_s, src, lvl, comp, msg, ctx in escalation_logs:
        rows.append({
            "ts": _ts_offset(INCIDENT_START, offset_s),
            "source": src, "level": lvl, "component": comp,
            "message": msg,
            "context": json.dumps(ctx),
            "trace_id": f"tr-0420-{random.randint(10000,99999):05x}",
            "merchant_id": None, "terminal_id": None,
            "incident_id": inc, "environment": "prod",
        })

    # ── Ghost payment individual callback failure logs ────────────────────────
    try:
        ghost_txns = conn.execute(text("""
            SELECT transaction_id, merchant_id, terminal_id, amount
            FROM pos_transaction_details
            WHERE response_code = '00'
              AND settlement_status = 'PENDING'
              AND payment_channel IN ('SQR', 'DQR')
              AND transaction_date::date = '2026-04-25'
            LIMIT 134
        """)).fetchall()
    except Exception:
        ghost_txns = []

    for i, txn in enumerate(ghost_txns[:134]):
        txn_id, mid, tid, amount = txn
        ts = INCIDENT_START + dt.timedelta(seconds=random.randint(10, 2500))
        rows.append({
            "ts": ts,
            "source": "dux_core", "level": "ERROR",
            "component": "UPICallbackDispatcher",
            "message": f"PAYMENT_SUCCESS callback NOT delivered to merchant: "
                       f"txn_id={txn_id} amount=₹{float(amount or 0):.2f} "
                       f"status=PENDING — merchant app will show FAILED",
            "context": json.dumps({
                "txn_id": txn_id,
                "merchant_id": mid,
                "terminal_id": tid,
                "amount": float(amount or 0),
                "channel": "SQR" if i % 3 != 0 else "DQR",
                "error": "ERR_BROKER_CONN_REFUSED",
                "customer_charged": True,
                "merchant_notified": False,
            }),
            "trace_id": f"tr-{mid[-4:] if mid else '0000'}-{txn_id[-6:] if txn_id else '000000'}",
            "merchant_id": mid,
            "terminal_id": tid,
            "incident_id": inc,
            "environment": "prod",
        })

    # ── 10:44: circuit restored ───────────────────────────────────────────────
    rows.append({
        "ts": CIRCUIT_RESTORE,
        "source": "mqtt_broker", "level": "INFO",
        "component": "NPCICallbackChannel",
        "message": "NPCI-UPI-CHN circuit restored — MQTT broker reconnected to callback endpoint. "
                   "Starting queued notification flush.",
        "context": json.dumps({"circuit": "NPCI-UPI-CHN", "broker": "mqtt-broker-01",
                                "queued_to_flush": 134, "flush_job": "CALLBACK_REDELIVERY_JOB"}),
        "trace_id": "tr-0420-restore-01", "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })
    rows.append({
        "ts": _ts_offset(CIRCUIT_RESTORE, 45),
        "source": "dux_core", "level": "INFO",
        "component": "BatchJobScheduler",
        "message": "CALLBACK_REDELIVERY_JOB started: processing 134 stuck ghost payment notifications",
        "context": json.dumps({"job": "CALLBACK_REDELIVERY_JOB", "records_to_process": 134,
                                "start_ts": CIRCUIT_RESTORE.isoformat()}),
        "trace_id": "tr-0420-redeliver-01", "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })
    rows.append({
        "ts": _ts_offset(CIRCUIT_RESTORE, 90),
        "source": "kafka", "level": "INFO",
        "component": "ConsumerGroupCoordinator",
        "message": "Consumer group merchant-notification-svc: lag draining after circuit restore "
                   "(lag=2800 → recovering at ~85 msgs/min)",
        "context": json.dumps({"topic": "upi-callback-events", "lag": 2800, "drain_rate": "85/min"}),
        "trace_id": None, "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })

    # ── 11:30: resolution ─────────────────────────────────────────────────────
    rows.append({
        "ts": KAFKA_CLEAR,
        "source": "dux_core", "level": "WARN",
        "component": "BatchJobScheduler",
        "message": "CALLBACK_REDELIVERY_JOB completed with PARTIAL success: "
                   "94/134 notifications re-delivered. 40 still in FAILED state — "
                   "manual intervention required (ERR_MAX_RETRIES_EXCEEDED)",
        "context": json.dumps({
            "job": "CALLBACK_REDELIVERY_JOB", "status": "PARTIAL",
            "delivered": 94, "failed": 40,
            "failure_reason": "ERR_MAX_RETRIES_EXCEEDED",
            "action_required": "Manual re-delivery via ops portal or NPCI settlement credit",
        }),
        "trace_id": "tr-0420-redeliver-01", "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })
    rows.append({
        "ts": KAFKA_CLEAR,
        "source": "kafka", "level": "INFO",
        "component": "ConsumerGroupCoordinator",
        "message": "Consumer group merchant-notification-svc: lag cleared (lag=0) — "
                   "pipeline caught up after 89 minutes",
        "context": json.dumps({"topic": "upi-callback-events", "lag": 0, "duration_min": 89}),
        "trace_id": None, "merchant_id": None, "terminal_id": None,
        "incident_id": inc, "environment": "prod",
    })

    # ── Normal background logs for recent 7 days (not incident-related) ───────
    recent_start = dt.datetime(2026, 6, 3, 0, 0, 0)
    normal_msgs = [
        ("dux_core",    "INFO",  "PaymentProcessor",  "Batch authorization completed: 1,240 txns approved, 47 declined (sr=96.3%)"),
        ("api_gateway", "INFO",  "HealthCheck",        "Health check OK: all upstream services responding"),
        ("kafka",       "INFO",  "ProducerMetrics",    "upi-callback-events: 842 messages produced, avg_latency=4ms"),
        ("mqtt_broker", "INFO",  "ConnectionManager",  "Active broker connections: 832 merchant sessions"),
        ("redis",       "INFO",  "ConnectionPool",     "Pool utilization 18% — nominal"),
        ("tms",         "INFO",  "ConfigPush",         "Terminal config sync complete: 803 terminals updated"),
        ("dux_core",    "WARN",  "RateLimiter",        "API rate limit warning: merchant SP0000000053446 at 87% of quota"),
        ("switch",      "INFO",  "CircuitMonitor",     "NPCI-UPI-CHN: uptime 99.98%, avg_latency=31ms — nominal"),
        ("api_gateway", "WARN",  "WAF",                "WAF rule triggered: suspicious payload blocked from 103.45.67.89"),
        ("dux_core",    "ERROR", "SettlementBatch",    "VISA T+1 settlement hold: 14 transactions pending bank processing (normal hold, expires tomorrow)"),
    ]
    for i in range(300):
        ts = recent_start + dt.timedelta(hours=random.uniform(0, 144))
        src, lvl, comp, msg = random.choice(normal_msgs)
        rows.append({
            "ts": ts, "source": src, "level": lvl, "component": comp,
            "message": msg, "context": None, "trace_id": None,
            "merchant_id": None, "terminal_id": None,
            "incident_id": None, "environment": "prod",
        })

    conn.execute(text("""
        INSERT INTO ops_logs
            (ts, source, level, component, message, context,
             trace_id, merchant_id, terminal_id, incident_id, environment)
        VALUES
            (:ts, :source, :level, :component, :message, :context,
             :trace_id, :merchant_id, :terminal_id, :incident_id, :environment)
    """), rows)

    errors = sum(1 for r in rows if r["level"] == "ERROR")
    warns  = sum(1 for r in rows if r["level"] == "WARN")
    print(f"  ✓ ops_logs: {len(rows):,} rows inserted "
          f"({errors} ERROR, {warns} WARN, {len(rows)-errors-warns} INFO)")


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def main():
    print("=== kafka_mqtt_logs_seed.py ===")
    print(f"Target DB: {DATABASE_URL}")
    print()

    with engine.begin() as conn:
        print("Creating tables…")
        create_kafka_lag_table(conn)
        create_mqtt_delivery_table(conn)
        create_logs_table(conn)
        print("  ✓ All tables created/verified")
        print()

        print("Seeding data…")
        seed_kafka_lag(conn)
        seed_mqtt_delivery(conn)
        seed_logs(conn)

    print()
    print("✅ Done. Three new tables are ready:")
    print("   ops_kafka_lag       — Kafka consumer lag (48h, 5-min snapshots)")
    print("   ops_mqtt_delivery   — MQTT notification delivery records")
    print("   ops_logs            — Structured application logs")
    print()
    print("Incident INC-2026-0410 (2026-04-25 10:02–11:30) is fully correlated across all three tables.")


if __name__ == "__main__":
    main()
