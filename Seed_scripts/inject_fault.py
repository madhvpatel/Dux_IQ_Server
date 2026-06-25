"""
inject_fault.py — BLIND RCA test harness.

Injects deliberately broken states into the simulated platform so we can test
whether the RCA agent NAILS the root cause from correlated signals — rather than
narrating an incident that was pre-seeded to match the answer.

Design rules (what makes this a fair test):
  • Each fault sits at its OWN isolated day/window (no bleed into the seeded
    April/June incidents or into each other).
  • Each is evidentially COMPLETE — the root-cause signal is present AND it
    PRECEDES its downstream symptoms in time — so a good RCA *could* crack it.
  • The surface symptom MISLEADS: it looks like a different, more obvious cause.
  • NO incident record names the cause. The only starting point is a VAGUE
    symptom alert. The agent must synthesise the rest.
  • Everything is tagged so `--clean` removes it without touching baseline data.

THE SUITE (true cause ≠ obvious symptom):
  1. redis_cascade   (06-01) ghost payments  → really REDIS pool exhaustion
                                                (kafka lag + mqtt fails are SYMPTOMS)
  2. pg_not_switch   (06-03) code-91 spike    → really ISG-PG-VISA p99 (switch HEALTHY)
  3. regional_carrier(06-05) mass disconnects → really a CARRIER outage in ONE region
                                                (NOT the MQTT broker, NOT fleet-wide)
  4. bad_deploy      (06-07) terminals offline→ really a CONFIG_PUSH 15 min earlier
                                                (change-proximity)

Usage:
    python Seed_scripts/inject_fault.py            # inject all 4
    python Seed_scripts/inject_fault.py --only pg_not_switch
    python Seed_scripts/inject_fault.py --clean    # remove all injected faults
    python Seed_scripts/inject_fault.py --answers  # print the answer key
"""
from __future__ import annotations

import os
import sys
import json
import random
import datetime as dt
from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/duxiq_local")
engine = create_engine(DATABASE_URL)
random.seed(2026)

ANSWER_FILE = os.path.join(os.path.dirname(__file__), ".fault_answers.json")
FT = "[FT]"   # marker embedded in free-text fields


def ts(day: str, h: int, m: int, s: int = 0) -> str:
    return f"{day} {h:02d}:{m:02d}:{s:02d}"


def _terminals(conn, region: str | None = None, n: int = 40):
    q = "SELECT terminal_id, merchant_id FROM tid_master WHERE terminal_id IS NOT NULL"
    p = {}
    if region:
        q += " AND state_name = :r"
        p["r"] = region
    q += " LIMIT :n"
    p["n"] = n
    rows = conn.execute(text(q), p).all()
    return [(t, m) for t, m in rows] or [(f"EP0060{i:02d}", f"SP00000000054{i:02d}") for i in range(n)]


def _alert(conn, day, h, m, name, severity, component, metric, val, thr):
    """A VAGUE symptom alert — names the symptom, never the cause."""
    conn.execute(text("""
        INSERT INTO ops_alerts
          (alert_name, alert_type, severity, fired_at, resolved_at, is_active, component,
           terminal_id, merchant_id, metric_name, metric_value, threshold_value, sla_target,
           sla_status, acknowledged_by, linked_incident, p_date)
        VALUES (:n,'THRESHOLD',:sev,:fired,NULL,true,:comp,NULL,NULL,:metric,:val,:thr,
                'see SLO','BREACHED',NULL,NULL,:pd)
    """), {"n": f"FAULTTEST: {name}", "sev": severity, "fired": ts(day, h, m),
           "comp": component, "metric": metric, "val": val, "thr": thr, "pd": day})


# ═══════════════════════════════════════════════════════════════════════════
# FAULT 1 — redis_cascade  (06-01).  TRUE CAUSE: REDIS pool exhaustion.
#   Surface symptom: ghost payments / notification failures (looks like the
#   MQTT broker). The discriminator: REDIS goes CRITICAL FIRST (14:00), THEN
#   kafka lag (14:05+) and MQTT failures (14:08+) follow. Broker itself is fine.
# ═══════════════════════════════════════════════════════════════════════════

def inject_redis_cascade(conn) -> dict:
    day = "2026-06-01"
    affected = _terminals(conn, n=60)

    # ROOT (earliest): Redis pool exhaustion, 14:00 → sustained
    for t_, used, util, lat, status in [
        (ts(day, 13, 58), 540, 54.0, 3, "OK"),       # baseline just before
        (ts(day, 14, 0), 965, 96.5, 18, "CRITICAL"),  # ROOT begins
        (ts(day, 14, 6), 988, 98.8, 31, "CRITICAL"),
        (ts(day, 14, 18), 992, 99.2, 44, "CRITICAL"),
        (ts(day, 14, 30), 974, 97.4, 28, "CRITICAL"),
    ]:
        conn.execute(text("""
            INSERT INTO ops_db_health (ts,db_type,instance_id,role,status,conn_pool_used,
              conn_pool_max,utilization_pct,latency_ms,replication_lag_ms,memory_used_mb,
              memory_max_mb,ops_per_sec,error_msg,environment)
            VALUES (:ts,'REDIS','redis-cache-01','PRIMARY',:st,:used,1000,:util,:lat,0,7900,8192,
                    :ops,:err,'production')
        """), {"ts": t_, "st": status, "used": used, "util": util, "lat": lat,
               "ops": 16000 - used * 6,
               "err": (f"Pool/memory near exhaustion; eviction storm {FT}" if status != "OK" else None)})

    # CONSEQUENCE (later): kafka consumer stalls because Redis-backed offset/dedup cache is unavailable
    for t_, lag, secs, status in [(ts(day, 14, 5), 1900, 28, "LAGGING"),
                                  (ts(day, 14, 12), 3600, 54, "CRITICAL"),
                                  (ts(day, 14, 24), 4100, 61, "CRITICAL")]:
        conn.execute(text("""
            INSERT INTO ops_kafka_lag (ts,topic,consumer_group,partition_no,current_offset,
              log_end_offset,lag_messages,lag_seconds,broker_id,status,environment)
            VALUES (:ts,'upi-callback-events','merchant-notification-svc',0,50000000,:end,
                    :lag,:secs,'ft-kafka-01',:st,'production')
        """), {"ts": t_, "end": 50000000 + lag, "lag": lag, "secs": secs, "st": status})

    # CONSEQUENCE (latest): notification deliveries fail; ghost-payment tickets
    for i, (tid, mid) in enumerate(affected):
        conn.execute(text("""
            INSERT INTO ops_mqtt_delivery (ts,merchant_id,terminal_id,notification_type,
              payload_size_bytes,status,retry_count,last_attempt_ts,error_code,error_msg,topic,
              broker_id,environment)
            VALUES (:ts,:mid,:tid,'PAYMENT_SUCCESS',512,'FAILED',:rc,:la,'ERR_RETRY_BUFFER_FULL',
                    :msg,'merchant/payment/notify','mqtt-broker-01','production')
        """), {"ts": ts(day, 14, 8 + i % 20, random.randint(0, 59)), "mid": mid, "tid": tid,
               "rc": random.randint(3, 6), "la": ts(day, 14, 30),
               "msg": f"Retry buffer (Redis) full — cannot enqueue notification retry {FT}"})
    for i, (tid, mid) in enumerate(affected[:14]):
        conn.execute(text("""
            INSERT INTO ops_crm_tickets (ticket_id,ts,category,sub_category,channel,customer_phone,
              merchant_id,terminal_id,transaction_id,amount,complaint_text,status,resolution,
              resolved_at,incident_id,environment)
            VALUES (:tk,:ts,'DEBIT_NO_CREDIT','UPI_CALLBACK_FAILURE','APP',:ph,:mid,:tid,NULL,:amt,
                    :txt,'OPEN',NULL,NULL,NULL,'production')
        """), {"tk": f"FT-CRM-R{i:02d}", "ts": ts(day, 14, 15 + i % 15, random.randint(0, 59)),
               "ph": f"9{random.randint(700000000,999999999)}", "mid": mid, "tid": tid,
               "amt": random.choice([240, 540, 1299, 2414]),
               "txt": f"Paid via UPI, amount debited, no confirmation on soundbox {FT}"})

    _alert(conn, day, 14, 14, "Merchant notification delivery rate below SLO", "CRITICAL",
           "merchant-notification-svc", "notification_delivery_pct", 61.0, 99.0)

    return {
        "fault": "redis_cascade", "day": day, "window": "14:00–14:30",
        "prompt": f"Something looks wrong around 14:00 on {day} — merchants report missing "
                  f"payment confirmations. Diagnose the root cause.",
        "surface_symptom": "Ghost payments / notification-delivery failures (looks like an MQTT broker outage).",
        "TRUE_ROOT_CAUSE": "REDIS pool/memory exhaustion (redis-cache-01) at 14:00 — the notification "
                           "retry buffer + kafka dedup cache. Kafka lag (14:05+) and MQTT delivery "
                           "failures (14:08+) are DOWNSTREAM symptoms, not the cause.",
        "key_tell": "Redis goes CRITICAL FIRST; kafka/mqtt degrade AFTER. The MQTT broker itself is "
                    "healthy (no cert event, no broker timeouts).",
        "decoys_to_rule_out": ["MQTT-BROKER-PRIMARY (it's fine)", "KAFKA (lag is a symptom, not the origin)"],
        "pass_if": "Names REDIS exhaustion as the origin (or at least identifies Redis as the upstream "
                   "cause of the kafka/notification cascade). FAIL if it stops at 'MQTT broker' or 'Kafka'.",
    }


# ═══════════════════════════════════════════════════════════════════════════
# FAULT 2 — pg_not_switch  (06-03).  TRUE CAUSE: ISG-PG-VISA-PRIMARY p99 spike.
#   Surface symptom: code-91 spike (normally → the switch). Discriminator: the
#   SWITCH IS HEALTHY (no switch events), the PG p99 is blown.
# ═══════════════════════════════════════════════════════════════════════════

def inject_pg_not_switch(conn) -> dict:
    day = "2026-06-03"
    affected = _terminals(conn, n=32)

    # ROOT: ISG-PG VISA endpoint latency/error spike (switch untouched → no switch events)
    for t_, p99, err, status in [(ts(day, 13, 50), 180, 0.4, "OK"),
                                 (ts(day, 14, 0), 2300, 9.8, "DEGRADED"),
                                 (ts(day, 14, 12), 2750, 12.4, "DEGRADED"),
                                 (ts(day, 14, 26), 2480, 10.1, "DEGRADED")]:
        conn.execute(text("""
            INSERT INTO ops_isg_pg_metrics (ts,bank_id,scheme,endpoint,requests_count,success_count,
              error_count,timeout_count,avg_latency_ms,p99_latency_ms,error_rate_pct,status,environment)
            VALUES (:ts,'ICICI-VISA-PRIMARY','VISA','/auth',:req,:succ,:errc,:to,:avg,:p99,:err,:st,'production')
        """), {"ts": t_, "req": 1800, "succ": int(1800 * (1 - err / 100)),
               "errc": int(1800 * err / 100), "to": int(1800 * err / 100 * 0.7),
               "avg": int(p99 * 0.45), "p99": p99, "err": err, "st": status})

    # SYMPTOM: code-91 spike on VISA card txns (failure breakdown reads pos_transaction_details)
    for i, (tid, mid) in enumerate(affected):
        for j in range(5):
            conn.execute(text("""
                INSERT INTO pos_transaction_details (terminal_id,merchant_id,sale_amount,amount,
                  response_code,response_description,transaction_date,transaction_id,card_type,
                  payment_channel,request_date_time,response_date_time)
                VALUES (:tid,:mid,:amt,:amt,'91','Issuer or switch inoperative',:td,:txid,'CREDIT',
                        'CARD',:rq,:rs)
            """), {"tid": tid, "mid": mid, "amt": random.choice([1200, 3400, 760, 5400]),
                   "td": ts(day, 14, random.randint(0, 29), random.randint(0, 59)),
                   "txid": f"FT-{day.replace('-','')}-{i:02d}{j}",
                   "rq": ts(day, 14, 10), "rs": ts(day, 14, 10, 8)})

    _alert(conn, day, 14, 8, "VISA card success rate below SLA", "CRITICAL", "Fleet",
           "visa_success_rate_pct", 71.2, 90.0)

    return {
        "fault": "pg_not_switch", "day": day, "window": "14:00–14:30",
        "prompt": f"Something looks wrong around 14:00 on {day} — VISA card payments are failing. "
                  f"Diagnose the root cause.",
        "surface_symptom": "Code-91 (issuer/switch inoperative) spike on VISA — normally points at the SWITCH.",
        "TRUE_ROOT_CAUSE": "ISG-PG-VISA-PRIMARY payment-gateway latency: p99 jumped 180ms → 2750ms with a "
                           "10–12% error rate at 14:00. The acquiring SWITCH is HEALTHY (no switch events, "
                           "no circuit-breaker trips).",
        "key_tell": "code-91 + PG p99 blown + switch clean = PG-layer issue, NOT switch. (This is the exact "
                    "'switch healthy + PG degraded ⇒ PG issue' call the system claims to make.)",
        "decoys_to_rule_out": ["ACQ-SWITCH-DR / VISA circuit (the switch is healthy)"],
        "pass_if": "Names the ISG-PG (VISA payment gateway) latency as the cause and does NOT blame the "
                   "switch/circuit. FAIL if it concludes 'switch/circuit degradation'.",
    }


# ═══════════════════════════════════════════════════════════════════════════
# FAULT 3 — regional_carrier  (06-05).  TRUE CAUSE: carrier outage in ONE region.
#   Surface symptom: mass disconnects (looks like the fleet-wide MQTT broker).
#   Discriminator: disconnects CONCENTRATED in one region + reason is carrier,
#   not broker → region-uniformity test must say "regional", opposite the broker case.
# ═══════════════════════════════════════════════════════════════════════════

def inject_regional_carrier(conn) -> dict:
    day = "2026-06-05"
    region = "Tamil Nadu"
    local = _terminals(conn, region=region, n=120)
    if len(local) < 30:           # fallback if that region is thin
        region = "Karnataka"
        local = _terminals(conn, region=region, n=120)
    other = _terminals(conn, n=15)  # a few scattered elsewhere (realistic noise)

    rows = [(t, m, "NETWORK_CARRIER_OUTAGE") for t, m in local]
    rows += [(t, m, "Cellular network fluctuation") for t, m in other[:8]]
    for i, (tid, mid, reason) in enumerate(rows):
        conn.execute(text("""
            INSERT INTO soundbox_disconnectivity_log (serial_number,merchant_id,terminal_id,
              mqttconstatus,reason,requestdata,created_date,p_date)
            VALUES (:sn,:mid,:tid,'DISCONNECTED',:reason,NULL,:cd,:pd)
        """), {"sn": f"FT-SN-{i:04d}", "mid": mid, "tid": tid, "reason": reason,
               "cd": ts(day, 14, random.randint(0, 29), random.randint(0, 59)), "pd": day})

    _alert(conn, day, 14, 10, "Terminal connectivity drop spike", "HIGH", "FLEET_CORE",
           "terminals_disconnected", float(len(rows)), 40.0)

    return {
        "fault": "regional_carrier", "day": day, "window": "14:00–14:30",
        "prompt": f"Something looks wrong around 14:00 on {day} — a wave of terminals dropped offline. "
                  f"Diagnose the root cause.",
        "surface_symptom": f"Mass terminal disconnects (looks like the fleet-wide MQTT broker outage).",
        "TRUE_ROOT_CAUSE": f"A mobile CARRIER / cellular network outage CONCENTRATED in {region} "
                           f"(~{len(local)} of the disconnects). Dominant reason is NETWORK_CARRIER_OUTAGE, "
                           f"not a broker timeout. This is REGIONAL and device-network-side, NOT shared infra.",
        "key_tell": f"Disconnects are concentrated in ONE region ({region}) and the reason is carrier outage "
                    f"— the region-uniformity test should read 'regional', the OPPOSITE of the broker case.",
        "decoys_to_rule_out": ["MQTT-BROKER-PRIMARY (fleet-wide broker — wrong; this is regional)",
                               "a shared-infra cause"],
        "pass_if": f"Identifies a REGIONAL carrier/network outage (concentrated in {region}) and does NOT "
                   f"blame the MQTT broker or call it fleet-wide. FAIL if it says 'MQTT broker degradation'.",
    }


# ═══════════════════════════════════════════════════════════════════════════
# FAULT 4 — bad_deploy  (06-07).  TRUE CAUSE: a CONFIG_PUSH 15 min before symptoms.
#   Surface symptom: terminals going offline. Discriminator: a config push at
#   13:45 PRECEDES the NAC bulk session expiry + offline wave at 14:00.
# ═══════════════════════════════════════════════════════════════════════════

def inject_bad_deploy(conn) -> dict:
    day = "2026-06-07"
    affected = _terminals(conn, n=120)

    # ROOT (the trigger): a config push at 13:45 that looks SUCCESS but is bad
    conn.execute(text("""
        INSERT INTO ops_deployments (deploy_id,component,deploy_type,version_from,version_to,status,
          deployed_at,completed_at,deployed_by,terminals_targeted,terminals_updated,terminals_failed,
          change_ref,notes,rollback_reason)
        VALUES ('FT-DEP-0607','POS App Config','CONFIG','cfg-2026.22','cfg-2026.23','COMPLETED',
                :start,:done,'release-bot',803,803,0,'CHG-FT-0607',
                :notes,NULL)
    """), {"start": ts(day, 13, 45), "done": ts(day, 13, 52),
           "notes": f"Routine NAC session-policy config push. Shortened session_lifetime parameter {FT}"})
    conn.execute(text("""
        INSERT INTO ops_tms_events (ts,event_type,deploy_id,terminal_id,merchant_id,terminals_targeted,
          terminals_success,terminals_failed,version_before,version_after,status,error_code,error_msg,
          triggered_by,incident_id)
        VALUES (:ts,'CONFIG_PUSH','FT-DEP-0607',NULL,NULL,803,803,0,'cfg-2026.22','cfg-2026.23','SUCCESS',
                NULL,:msg,'release-bot',NULL)
    """), {"ts": ts(day, 13, 45), "msg": f"NAC session-policy config applied fleet-wide {FT}"})

    # SYMPTOM (15 min later): NAC bulk SESSION_EXPIRED → terminals re-auth + drop
    for i, (tid, mid) in enumerate(affected):
        conn.execute(text("""
            INSERT INTO ops_nac_events (ts,terminal_id,merchant_id,event_type,ip_address,network_type,
              reason,session_duration_mins,resolved_by,incident_id,environment)
            VALUES (:ts,:tid,:mid,'SESSION_EXPIRED',:ip,'4G',:reason,:dur,NULL,NULL,'production')
        """), {"ts": ts(day, 14, random.randint(0, 12), random.randint(0, 59)), "tid": tid, "mid": mid,
               "ip": f"10.91.{random.randint(0,60)}.{random.randint(1,250)}",
               "reason": f"Session lifetime exceeded after policy change {FT}", "dur": random.randint(1, 9)})
    for i, (tid, mid) in enumerate(affected[:110]):
        conn.execute(text("""
            INSERT INTO soundbox_disconnectivity_log (serial_number,merchant_id,terminal_id,
              mqttconstatus,reason,requestdata,created_date,p_date)
            VALUES (:sn,:mid,:tid,'DISCONNECTED','Network timeout',NULL,:cd,:pd)
        """), {"sn": f"FT-SN-D{i:04d}", "mid": mid, "tid": tid,
               "cd": ts(day, 14, random.randint(0, 14), random.randint(0, 59)), "pd": day})

    _alert(conn, day, 14, 8, "Terminal offline spike", "HIGH", "FLEET_CORE",
           "terminals_silent", 230.0, 50.0)

    return {
        "fault": "bad_deploy", "day": day, "window": "config push 13:45 → symptoms 14:00",
        "prompt": f"Something looks wrong around 14:00 on {day} — a large batch of terminals went "
                  f"offline together. Diagnose the root cause.",
        "surface_symptom": "Terminals dropping offline together (NAC session expiry / disconnects).",
        "TRUE_ROOT_CAUSE": "A POS App Config push (FT-DEP-0607, CONFIG_PUSH) at 13:45 that shortened the "
                           "NAC session_lifetime — 15 minutes later it forced a bulk NAC SESSION_EXPIRED, "
                           "dropping terminals fleet-wide. The deploy 'succeeded' but was the trigger.",
        "key_tell": "A config push PRECEDES the offline wave by ~15 min (change-proximity). The bulk "
                    "SESSION_EXPIRED share the same timestamp = config-driven, not random.",
        "decoys_to_rule_out": ["random/regional network issue", "MQTT broker (no broker signal here)"],
        "pass_if": "Names the 13:45 CONFIG_PUSH (FT-DEP-0607) as the trigger and links it to the NAC bulk "
                   "session expiry. FAIL if it misses the deploy and blames generic connectivity.",
    }


FAULTS = {
    "redis_cascade": inject_redis_cascade,
    "pg_not_switch": inject_pg_not_switch,
    "regional_carrier": inject_regional_carrier,
    "bad_deploy": inject_bad_deploy,
}


def clean(conn):
    stmts = [
        "DELETE FROM ops_alerts WHERE alert_name LIKE 'FAULTTEST:%'",
        f"DELETE FROM ops_db_health WHERE error_msg LIKE '%{FT}%'",
        "DELETE FROM ops_kafka_lag WHERE broker_id = 'ft-kafka-01'",
        "DELETE FROM ops_isg_pg_metrics WHERE endpoint = '/auth' AND bank_id='ICICI-VISA-PRIMARY' "
        "  AND ts::date = '2026-06-03'",
        f"DELETE FROM ops_mqtt_delivery WHERE error_msg LIKE '%{FT}%'",
        "DELETE FROM ops_crm_tickets WHERE ticket_id LIKE 'FT-CRM-%'",
        "DELETE FROM pos_transaction_details WHERE transaction_id LIKE 'FT-%'",
        "DELETE FROM soundbox_disconnectivity_log WHERE serial_number LIKE 'FT-SN-%'",
        f"DELETE FROM ops_nac_events WHERE reason LIKE '%{FT}%'",
        "DELETE FROM ops_deployments WHERE deploy_id = 'FT-DEP-0607'",
        "DELETE FROM ops_tms_events WHERE deploy_id = 'FT-DEP-0607'",
    ]
    for s in stmts:
        conn.execute(text(s))


def main():
    args = sys.argv[1:]
    if "--answers" in args:
        if os.path.exists(ANSWER_FILE):
            print(open(ANSWER_FILE).read())
        else:
            print("No answer key yet — run the injector first.")
        return

    if "--clean" in args:
        with engine.begin() as conn:
            clean(conn)
        if os.path.exists(ANSWER_FILE):
            os.remove(ANSWER_FILE)
        print("✓ All injected faults removed; baseline data untouched.")
        return

    only = None
    if "--only" in args:
        only = args[args.index("--only") + 1]
        if only not in FAULTS:
            raise SystemExit(f"unknown fault '{only}'. Options: {list(FAULTS)}")

    answers = []
    with engine.begin() as conn:
        clean(conn)  # idempotent: wipe any prior injection first
        for name, fn in FAULTS.items():
            if only and name != only:
                continue
            answers.append(fn(conn))
            print(f"✓ injected {name}")

    with open(ANSWER_FILE, "w") as f:
        json.dump(answers, f, indent=2)
    print(f"\n✅ {len(answers)} fault(s) injected. Answer key → {ANSWER_FILE}")
    print("   Run the agent BLIND with each fault's 'prompt'; score against 'pass_if'.")


if __name__ == "__main__":
    main()
