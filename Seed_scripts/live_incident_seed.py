"""
live_incident_seed.py — Backfill the flagship "live now" incident so every
drill-down holds up.

The data anchor is 2026-06-09 and there is a P1 there (INC-20260609-FLT1), but
its CORROBORATING evidence tables were empty/thin at that timestamp — so when a
user drilled into "the logs", "kafka lag", "the deploy that triggered it", the
tools returned nothing and the agent was tempted to fabricate. This script makes
the incident fully coherent across EVERY table at matching timestamps, with a
tight causal chain:

  08:55  CERT_RENEWAL pushed to the MQTT broker cluster (the trigger)
  09:05  broker TLS handshake failures begin → 481 soundbox sessions drop
  09:05–09:18  notification pipeline backs up:
               • ops_logs        broker / kafka / redis / dux_core ERROR lines
               • ops_kafka_lag   merchant-notification-svc lag 1.2k → 4.2k (CRITICAL)
               • ops_db_health   Redis pool 97% (retry flood)
               • ops_mqtt_delivery  PAYMENT_SUCCESS notifications FAIL (broker timeout)
  09:12  SLA-breach + critical alerts fire, linked to the incident
  09:15+ ghost-payment (DEBIT_NO_CREDIT) CRM tickets land
  + co-occurring settlement thread: DAILY_SETTLEMENT_BATCH PARTIAL,
    CALLBACK_REDELIVERY_JOB draining the backlog

Everything is tagged so the script is idempotent (delete-then-insert).

Run from project root:
    python Seed_scripts/live_incident_seed.py
"""
from __future__ import annotations

import os
import random
import datetime as dt
from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/duxiq_local")
engine = create_engine(DATABASE_URL)

INC = "INC-20260609-FLT1"
DEPLOY_ID = "DEP-2026-0609"
CHG = "CHG-2026-0609"
D = "2026-06-09"
random.seed(609)

def ts(h, m, s=0):
    return f"{D} {h:02d}:{m:02d}:{s:02d}"


def main():
    with engine.begin() as c:
        # Affected terminals/merchants from the real disconnect burst (for coherence).
        affected = c.execute(text("""
            SELECT DISTINCT d.terminal_id, d.merchant_id
            FROM soundbox_disconnectivity_log d
            WHERE d.created_date::date = :day AND d.reason = 'MQTT_BROKER_TIMEOUT'
              AND d.terminal_id IS NOT NULL
            LIMIT 90
        """), {"day": D}).all()
        affected = [(t, m) for t, m in affected]
        if not affected:
            affected = [(f"EP0060{i:02d}", f"SP00000000054{i:02d}") for i in range(60, 99)]

        # ─────────────────────────────────────────────────────────────────
        # 1. TRIGGER — CERT_RENEWAL on the MQTT broker (deployment + tms event)
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_deployments WHERE deploy_id = :d"), {"d": DEPLOY_ID})
        c.execute(text("""
            INSERT INTO ops_deployments
              (deploy_id, component, deploy_type, version_from, version_to, status,
               deployed_at, completed_at, deployed_by, terminals_targeted,
               terminals_updated, terminals_failed, change_ref, notes, rollback_reason)
            VALUES (:id,'MQTT-BROKER-PRIMARY','CERT_RENEWAL','tls-2024.1','tls-2026.1','COMPLETED',
                    :start,:done,'platform-automation',0,0,0,:chg,
                    'Scheduled TLS certificate rotation on the MQTT broker cluster. '
                    'Post-rotation, broker began rejecting client TLS handshakes — suspected '
                    'intermediate-CA chain mismatch. Correlates with soundbox session drops from 09:05.',
                    NULL)
        """), {"id": DEPLOY_ID, "start": ts(8, 55), "done": ts(9, 2), "chg": CHG})

        c.execute(text("DELETE FROM ops_tms_events WHERE deploy_id = :d"), {"d": DEPLOY_ID})
        c.execute(text("""
            INSERT INTO ops_tms_events
              (ts, event_type, deploy_id, terminal_id, merchant_id, terminals_targeted,
               terminals_success, terminals_failed, version_before, version_after, status,
               error_code, error_msg, triggered_by, incident_id)
            VALUES (:ts,'CERT_RENEWAL',:d,NULL,NULL,803,322,481,'tls-2024.1','tls-2026.1','PARTIAL',
                    'ERR_TLS_HANDSHAKE','481 broker clients failed TLS handshake after cert rotation '
                    '(intermediate CA chain mismatch).','platform-automation',:inc)
        """), {"ts": ts(8, 55), "d": DEPLOY_ID, "inc": INC})

        # ─────────────────────────────────────────────────────────────────
        # 2. ops_logs — broker / kafka / redis / dux_core ERROR lines
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_logs WHERE incident_id = :i"), {"i": INC})
        logs = [
            (ts(9, 5, 2),  "mqtt_broker", "ERROR", "MQTT-BROKER-PRIMARY",
             "TLS handshake failed: client certificate chain could not be validated after cert rotation (CHG-2026-0609). Rejecting connection."),
            (ts(9, 5, 9),  "mqtt_broker", "ERROR", "MQTT-BROKER-PRIMARY",
             "Connection timeout — 481 soundbox client sessions dropped within 30s of cert rotation."),
            (ts(9, 6, 0),  "mqtt_broker", "WARN",  "MQTT-BROKER-PRIMARY",
             "Keepalive expired for 'merchant/payment/notify' subscribers; publish backlog forming."),
            (ts(9, 6, 30), "dux_core",    "ERROR", "notification-dispatch",
             "MQTT publish failed: broker unavailable. Queuing PAYMENT_SUCCESS notifications to Kafka for retry."),
            (ts(9, 7, 0),  "kafka",       "WARN",  "merchant-notification-svc",
             "Consumer group 'merchant-notification-svc' lag rising on upi-callback-events: 1240 messages."),
            (ts(9, 9, 0),  "kafka",       "WARN",  "merchant-notification-svc",
             "Consumer group lag 2980 messages; consumer rebalance triggered on upi-callback-events."),
            (ts(9, 11, 0), "kafka",       "ERROR", "merchant-notification-svc",
             "Consumer lag 4200 messages — CRITICAL threshold breached on upi-callback-events. Offset commit delayed."),
            (ts(9, 10, 0), "redis",       "WARN",  "redis-cache-01",
             "Connection pool utilization 94% — notification retry flood from failed MQTT deliveries."),
            (ts(9, 12, 0), "redis",       "ERROR", "redis-cache-01",
             "Connection pool utilization 97% — approaching exhaustion; retry callbacks blocking."),
            (ts(9, 12, 30),"dux_core",    "ERROR", "fleet-health",
             "Fleet heartbeat silence: 801/803 terminals have not reported in >3m. Raising SLA breach."),
            (ts(9, 14, 0), "mqtt_broker", "WARN",  "MQTT-BROKER-PRIMARY",
             "Partial recovery: 322 clients re-handshaked with rotated cert; 481 still failing pending CA chain fix."),
            (ts(9, 18, 0), "dux_core",    "INFO",  "notification-dispatch",
             "CALLBACK_REDELIVERY_JOB started to drain 4200-message notification backlog."),
        ]
        for t_, src, lvl, comp, msg in logs:
            c.execute(text("""
                INSERT INTO ops_logs (ts, source, level, component, message, incident_id, environment)
                VALUES (:ts,:src,:lvl,:comp,:msg,:inc,'production')
            """), {"ts": t_, "src": src, "lvl": lvl, "comp": comp, "msg": msg, "inc": INC})

        # ─────────────────────────────────────────────────────────────────
        # 3. ops_kafka_lag — merchant-notification-svc lag spike
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_kafka_lag WHERE ts::date = :day AND broker_id = 'kafka-broker-01'"),
                  {"day": D})
        # Incident is OPEN/ongoing (481 clients still failing) → lag spikes then
        # plateaus ELEVATED through the day rather than fully draining.
        lag_curve = [(ts(9, 7), 1240, 18, "LAGGING"), (ts(9, 9), 2980, 41, "LAGGING"),
                     (ts(9, 11), 4200, 63, "CRITICAL"), (ts(9, 15), 3100, 47, "CRITICAL"),
                     (ts(11, 0), 2600, 39, "CRITICAL"), (ts(14, 0), 2750, 41, "CRITICAL"),
                     (ts(18, 30), 2480, 37, "CRITICAL"), (ts(23, 0), 2310, 35, "CRITICAL")]
        base_off = 88412310
        for t_, lag, secs, status in lag_curve:
            c.execute(text("""
                INSERT INTO ops_kafka_lag
                  (ts, topic, consumer_group, partition_no, current_offset, log_end_offset,
                   lag_messages, lag_seconds, broker_id, status, environment)
                VALUES (:ts,'upi-callback-events','merchant-notification-svc',0,:cur,:end,
                        :lag,:secs,'kafka-broker-01',:st,'production')
            """), {"ts": t_, "cur": base_off, "end": base_off + lag, "lag": lag, "secs": secs, "st": status})

        # ─────────────────────────────────────────────────────────────────
        # 4. ops_db_health — Redis pool spike
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_db_health WHERE db_type='REDIS' AND status IN ('DEGRADED','CRITICAL') AND ts::date=:day"),
                  {"day": D})
        # Redis eases from the acute retry flood but stays elevated while the
        # broker outage (and notification retries) persist.
        redis_curve = [(ts(9, 8), 880, 88.0, 4, "OK"), (ts(9, 10), 940, 94.0, 9, "DEGRADED"),
                       (ts(9, 12), 970, 97.0, 22, "CRITICAL"), (ts(11, 0), 915, 91.5, 12, "DEGRADED"),
                       (ts(18, 0), 905, 90.5, 11, "DEGRADED")]
        for t_, used, util, lat, status in redis_curve:
            c.execute(text("""
                INSERT INTO ops_db_health
                  (ts, db_type, instance_id, role, status, conn_pool_used, conn_pool_max,
                   utilization_pct, latency_ms, replication_lag_ms, memory_used_mb, memory_max_mb,
                   ops_per_sec, error_msg, environment)
                VALUES (:ts,'REDIS','redis-cache-01','PRIMARY',:st,:used,1000,:util,:lat,0,6100,8192,
                        :ops,:err,'production')
            """), {"ts": t_, "st": status, "used": used, "util": util, "lat": lat,
                   "ops": 14000 - used * 5,
                   "err": ("Connection pool near exhaustion — notification retry flood from failed MQTT deliveries"
                           if status != "OK" else None)})

        # ─────────────────────────────────────────────────────────────────
        # 5. ops_mqtt_delivery — PAYMENT_SUCCESS notifications FAIL
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_mqtt_delivery WHERE ts::date=:day AND error_code='ERR_BROKER_TLS'"),
                  {"day": D})
        for i, (tid, mid) in enumerate(affected):
            t_ = ts(9, 5 + (i % 13), random.randint(0, 59))
            c.execute(text("""
                INSERT INTO ops_mqtt_delivery
                  (ts, merchant_id, terminal_id, notification_type, payload_size_bytes, status,
                   retry_count, last_attempt_ts, error_code, error_msg, topic, broker_id, environment)
                VALUES (:ts,:mid,:tid,'PAYMENT_SUCCESS',512,'FAILED',:rc,:la,'ERR_BROKER_TLS',
                        'Broker rejected publish: TLS session invalid after cert rotation (CHG-2026-0609).',
                        'merchant/payment/notify','mqtt-broker-01','production')
            """), {"ts": t_, "mid": mid, "tid": tid, "rc": random.randint(2, 5),
                   "la": ts(9, 18, random.randint(0, 59))})

        # ─────────────────────────────────────────────────────────────────
        # 6. ops_alerts — SLA breach + critical alerts linked to the incident
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_alerts WHERE linked_incident = :i"), {"i": INC})
        alerts = [
            ("MQTT Broker Availability SLA Breach", "SLA_BREACH", "CRITICAL", True, ts(9, 12), None,
             "MQTT-BROKER-PRIMARY", "broker_availability_pct", 59.90, 99.90, "Broker availability ≥ 99.9%", "BREACHED"),
            ("Fleet Heartbeat Silence", "THRESHOLD", "CRITICAL", True, ts(9, 13), None,
             "FLEET_CORE", "terminals_silent", 801.0, 50.0, "≤ 50 silent terminals", "BREACHED"),
            ("Kafka Consumer Lag Critical (merchant-notification-svc)", "THRESHOLD", "CRITICAL", True, ts(9, 11), None,
             "KAFKA", "consumer_lag_messages", 4200.0, 1000.0, "Lag ≤ 1000", "BREACHED"),
            ("Redis Pool Near Exhaustion", "THRESHOLD", "HIGH", True, ts(9, 12), None,
             "REDIS", "pool_utilization_pct", 97.0, 90.0, "Pool ≤ 90%", "BREACHED"),
        ]
        for (name, atype, sev, active, fired, resolved, comp, metric, val, thr, sla, slast) in alerts:
            c.execute(text("""
                INSERT INTO ops_alerts
                  (alert_name, alert_type, severity, is_active, fired_at, resolved_at, component,
                   terminal_id, merchant_id, metric_name, metric_value, threshold_value, sla_target,
                   sla_status, linked_incident, acknowledged_by)
                VALUES (:n,:at,:sev,:act,:fired,:res,:comp,NULL,NULL,:metric,:val,:thr,:sla,:slast,:inc,'oncall-payops')
            """), {"n": name, "at": atype, "sev": sev, "act": active, "fired": fired, "res": resolved,
                   "comp": comp, "metric": metric, "val": val, "thr": thr, "sla": sla, "slast": slast, "inc": INC})

        # ─────────────────────────────────────────────────────────────────
        # 7. ops_crm_tickets — DEBIT_NO_CREDIT (ghost payment) spike
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_crm_tickets WHERE incident_id = :i"), {"i": INC})
        for i, (tid, mid) in enumerate(affected[:22]):
            amt = random.choice([240, 499, 1250, 2414, 760, 3100, 540])
            c.execute(text("""
                INSERT INTO ops_crm_tickets
                  (ticket_id, ts, category, sub_category, channel, customer_phone, merchant_id,
                   terminal_id, transaction_id, amount, complaint_text, status, resolution,
                   resolved_at, incident_id, environment)
                VALUES (:tk,:ts,'DEBIT_NO_CREDIT','UPI_CALLBACK_FAILURE','APP',:ph,:mid,:tid,NULL,:amt,
                        :txt,'OPEN',NULL,NULL,:inc,'production')
            """), {"tk": f"CRM-2026-906{i:02d}", "ts": ts(9, 15 + (i % 40) // 6, random.randint(0, 59)),
                   "ph": f"9{random.randint(700000000, 999999999)}", "mid": mid, "tid": tid, "amt": amt,
                   "txt": f"UPI payment done, ₹{amt} debited, but the soundbox did not announce it and the "
                          f"merchant machine shows no confirmation.", "inc": INC})

        # ─────────────────────────────────────────────────────────────────
        # 8. ops_batch_jobs — settlement partial + callback re-delivery
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_batch_jobs WHERE error_message LIKE '%[INC-20260609-FLT1]%'"))
        c.execute(text("""
            INSERT INTO ops_batch_jobs
              (job_name, job_type, status, started_at, ended_at, duration_secs,
               records_input, records_processed, records_failed, error_code, error_message,
               triggered_by, retry_of, p_date)
            VALUES ('DAILY_SETTLEMENT_BATCH','SETTLEMENT','PARTIAL',
                    :st,:en,9000,41872,39610,2262,'ERR_PENDING_CONFIRMATION',
                    'Settlement backlog: 2262 UPI records held pending payment confirmation — '
                    'notification pipeline degraded by MQTT broker outage. INR 2.36 Cr pending. [INC-20260609-FLT1]',
                    'SCHEDULED',NULL,:day)
        """), {"st": ts(1, 30), "en": ts(4, 0), "day": D})
        c.execute(text("""
            INSERT INTO ops_batch_jobs
              (job_name, job_type, status, started_at, ended_at, duration_secs,
               records_input, records_processed, records_failed, error_code, error_message,
               triggered_by, retry_of, p_date)
            VALUES ('CALLBACK_REDELIVERY_JOB','NOTIFICATION','RUNNING',
                    :st,NULL,NULL,4200,2100,0,NULL,
                    'Draining the 4200-message notification backlog from the MQTT broker outage (RBK-007). [INC-20260609-FLT1]',
                    'MANUAL',NULL,:day)
        """), {"st": ts(9, 18), "day": D})

        # ─────────────────────────────────────────────────────────────────
        # 9. ops_switch_events — one correlated callback-delivery failure
        # ─────────────────────────────────────────────────────────────────
        c.execute(text("DELETE FROM ops_switch_events WHERE description LIKE '%CHG-2026-0609%'"))
        c.execute(text("""
            INSERT INTO ops_switch_events
              (event_time, event_type, severity, switch_node, circuit, region, response_code,
               affected_txns, description, resolved_at, p_date)
            VALUES (:ts,'CALLBACK_DELIVERY_FAILURE','HIGH','MQTT-BROKER-PRIMARY','NPCI','ALL',NULL,4200,
                    'UPI callback notifications failing to deliver to soundboxes after broker cert rotation '
                    '(CHG-2026-0609). Backlog draining via CALLBACK_REDELIVERY_JOB.',NULL,:day)
        """), {"ts": ts(9, 11), "day": D})

    # Report
    with engine.connect() as c:
        def n(sql, p=None):
            return c.execute(text(sql), p or {}).scalar()
        n_logs  = n("SELECT count(*) FROM ops_logs WHERE incident_id=:i", {"i": INC})
        n_kafka = n("SELECT count(*) FROM ops_kafka_lag WHERE ts::date=:d AND broker_id='kafka-broker-01'", {"d": D})
        n_redis = n("SELECT count(*) FROM ops_db_health WHERE db_type='REDIS' AND ts::date=:d AND status<>'OK'", {"d": D})
        n_mqtt  = n("SELECT count(*) FROM ops_mqtt_delivery WHERE error_code='ERR_BROKER_TLS' AND ts::date=:d", {"d": D})
        n_alert = n("SELECT count(*) FROM ops_alerts WHERE linked_incident=:i", {"i": INC})
        n_crm   = n("SELECT count(*) FROM ops_crm_tickets WHERE incident_id=:i", {"i": INC})
        n_batch = n("SELECT count(*) FROM ops_batch_jobs WHERE error_message LIKE '%[INC-20260609-FLT1]%'")
    print("✅ Live incident INC-20260609-FLT1 backfilled & coherent:")
    print(f"   trigger:      deploy {DEPLOY_ID} (CERT_RENEWAL) + 1 TMS event @ 08:55")
    print(f"   ops_logs:     {n_logs} rows (mqtt_broker/kafka/redis/dux_core)")
    print(f"   kafka_lag:    {n_kafka} snapshots (merchant-notification-svc spike)")
    print(f"   db_health:    {n_redis} Redis-degraded rows")
    print(f"   mqtt_deliv:   {n_mqtt} FAILED notifications")
    print(f"   alerts:       {n_alert} linked alerts")
    print(f"   crm_tickets:  {n_crm} DEBIT_NO_CREDIT tickets")
    print(f"   batch_jobs:   {n_batch} jobs (settlement PARTIAL + callback redelivery)")


if __name__ == "__main__":
    main()
