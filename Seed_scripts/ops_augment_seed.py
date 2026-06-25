"""
ops_augment_seed.py — Seed 7 new operational data tables for the DUX IQ Ops Agent.

Tables created:
  ops_switch_events      — payment switch / circuit events (routing failures, timeouts, reconnects)
  ops_network_status     — acquirer network circuit health per card scheme / region
  ops_batch_jobs         — settlement, recon, ETL batch job run history
  ops_incidents          — incident / support ticket history (linked to terminals & merchants)
  ops_deployments        — app, firmware, config deployment events
  ops_alerts             — fired system alerts + SLA breach records
  ops_ownership_map      — team ownership of terminals, circuits, batch jobs, and services
  ops_runbooks           — step-by-step runbook entries keyed by response code / component

Seeded data is anchored to 2026-04-20 → 2026-04-27 to match the existing transaction dataset.
Deliberate correlations injected so the agent can cross-reference them during RCA:
  - VISA circuit degradation (2026-04-27 08:30–12:00) → explains code-91 spike on 91024001 / T8899001
  - Firmware deploy 1.0.0.1 to terminal batch (2026-04-25 02:00) → preceded failures on EP006013
  - Settlement batch FAILED on 2026-04-27 → 47 records stuck for merchant SP0000000005346
  - P2 incident INC-2024-0412 open for code-91 cluster
  - SLA breach alert fired at 09:15 for fleet success-rate drop
"""
from __future__ import annotations

import random
import datetime as dt
from sqlalchemy import create_engine, text

DATABASE_URL = "postgresql://postgres:postgres@localhost:5432/duxiq_local"
engine = create_engine(DATABASE_URL)

ANCHOR = dt.datetime(2026, 4, 27, 23, 59, 59)
random.seed(42)

def ts(days_back: float, hour: int = None, minute: int = None) -> dt.datetime:
    base = ANCHOR - dt.timedelta(days=days_back)
    if hour is not None:
        base = base.replace(hour=hour, minute=minute or 0, second=random.randint(0, 59))
    return base

# ── Key actors from existing data ──────────────────────────────────────────────
KEY_TERMINALS = [
    ("91024001",  "200123456789012"),   # code-91 cluster
    ("T8899001",  "SP0000000005346"),   # code-51/65 cluster
    ("EP006013",  "SP0000000005413"),   # offline terminal
    ("EP005357",  "SP0000000004757"),
    ("EP005873",  "SP0000000005273"),
    ("EP005652",  "SP0000000005052"),
    ("EP005641",  "SP0000000005041"),
    ("EP006032",  "SP0000000005432"),
]

CITIES = ["Mumbai","New Delhi","Bangalore","Chennai","Hyderabad","Kolkata","Pune","Ahmedabad"]

with engine.begin() as conn:

    # ══════════════════════════════════════════════════════════════════
    # 1. ops_switch_events — payment switch & network circuit events
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_switch_events CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_switch_events (
            event_id        SERIAL PRIMARY KEY,
            event_time      TIMESTAMP NOT NULL,
            event_type      VARCHAR(60) NOT NULL,
            severity        VARCHAR(20) NOT NULL,    -- CRITICAL/HIGH/MEDIUM/INFO
            switch_node     VARCHAR(60) NOT NULL,
            circuit         VARCHAR(60),             -- VISA/MASTERCARD/RUPAY/NPCI/INTERNAL
            region          VARCHAR(40),
            response_code   VARCHAR(10),             -- associated ISO-8583 code if any
            affected_txns   INT DEFAULT 0,
            description     TEXT,
            resolved_at     TIMESTAMP,
            p_date          DATE
        )
    """))

    switch_events = [
        # === VISA circuit degradation on Apr-27 (explains code-91 spike) ===
        (ts(0, 8, 30), "CIRCUIT_DEGRADED",    "HIGH",     "SWITCH-MUM-01", "VISA",       "Mumbai",    "91",  247, "VISA authorisation circuit experiencing high latency (avg 8.2s). Timeout responses increasing.", ts(0,12,15)),
        (ts(0, 8, 35), "ROUTING_TIMEOUT",      "HIGH",     "SWITCH-MUM-01", "VISA",       "Mumbai",    "91",  89,  "ISO 8583 auth requests to VISA host timing out after 8s threshold.", ts(0,12,15)),
        (ts(0, 9, 2),  "CIRCUIT_BREAKER_OPEN", "CRITICAL", "SWITCH-MUM-01", "VISA",       "Mumbai",    "91",  134, "Circuit breaker opened for VISA Mumbai node after 30% error rate exceeded.", ts(0,11,45)),
        (ts(0,11,48),  "CIRCUIT_RESTORED",     "INFO",     "SWITCH-MUM-01", "VISA",       "Mumbai",    None, 0,   "VISA circuit restored after failover to SWITCH-MUM-02. Monitoring latency.", None),
        (ts(0,12,0),   "CIRCUIT_DEGRADED",     "MEDIUM",   "SWITCH-DEL-01", "VISA",       "Delhi",     "91",  43,  "Residual VISA timeout events from Mumbai failover traffic overflow.", ts(0,13,10)),

        # === MASTERCARD intermittent on Apr-26 ===
        (ts(1, 14,20), "ROUTING_FAILURE",      "MEDIUM",   "SWITCH-BLR-01", "MASTERCARD", "Bangalore", "05",  18,  "Mastercard routing table update caused brief misdirected auth requests.", ts(1,15,5)),
        (ts(1, 14,25), "CONFIG_CHANGE",        "INFO",     "SWITCH-BLR-01", "MASTERCARD", "Bangalore", None, 0,   "Mastercard BIN range table updated — 4 new ranges added.", None),

        # === NPCI/RuPay QR issues Apr-25 ===
        (ts(2, 10,0),  "CIRCUIT_DEGRADED",     "MEDIUM",   "SWITCH-CHN-01", "NPCI",       "Chennai",   "91",  62,  "NPCI UPI switch degraded. QR payment success rate dropped to 74% for 40 mins.", ts(2,10,45)),
        (ts(2, 10,44), "CIRCUIT_RESTORED",     "INFO",     "SWITCH-CHN-01", "NPCI",       "Chennai",   None, 0,   "NPCI UPI circuit restored. Success rate back to 98%.", None),

        # === Routine events ===
        (ts(3, 2,0),   "PLANNED_MAINTENANCE",  "INFO",     "SWITCH-MUM-02", "INTERNAL",   "Mumbai",    None, 0,   "Scheduled switch OS patching window 02:00–04:00. Traffic failed over to SWITCH-MUM-01.", ts(3,4,0)),
        (ts(4, 7,0),   "HEARTBEAT_MISS",       "MEDIUM",   "SWITCH-HYD-01", "RUPAY",      "Hyderabad", "96",  7,   "Switch heartbeat missed 3 consecutive intervals. Auto-reconnect initiated.", ts(4,7,8)),
        (ts(5, 3,0),   "PLANNED_MAINTENANCE",  "INFO",     "SWITCH-DEL-02", "INTERNAL",   "Delhi",     None, 0,   "Switch config sync — routing weight rebalanced across Delhi nodes.", ts(5,3,45)),
        (ts(6, 16,30), "LATENCY_SPIKE",        "MEDIUM",   "SWITCH-KOL-01", "MASTERCARD", "Kolkata",   "68",  11,  "MC authorisation latency spike (avg 4.1s). Likely upstream issuer load.", ts(6,17,10)),
        (ts(7, 9,0),   "CIRCUIT_DEGRADED",     "HIGH",     "SWITCH-MUM-01", "RUPAY",      "Mumbai",    "91",  29,  "RuPay NPCI circuit brief outage — switch node restart.", ts(7,9,22)),
    ]
    for ev in switch_events:
        et, evtype, sev, node, circ, region, rc, atxns, desc, resolved = ev
        conn.execute(text("""
            INSERT INTO ops_switch_events
              (event_time,event_type,severity,switch_node,circuit,region,response_code,
               affected_txns,description,resolved_at,p_date)
            VALUES (:et,:evtype,:sev,:node,:circ,:region,:rc,:atxns,:desc,:resolved,:pd)
        """), {"et":et,"evtype":evtype,"sev":sev,"node":node,"circ":circ,"region":region,
               "rc":rc,"atxns":atxns,"desc":desc,"resolved":resolved,"pd":et.date()})

    print("✓ ops_switch_events:", len(switch_events), "rows")

    # ══════════════════════════════════════════════════════════════════
    # 2. ops_network_status — acquirer circuit health snapshot
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_network_status CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_network_status (
            id              SERIAL PRIMARY KEY,
            circuit_name    VARCHAR(80) NOT NULL,
            circuit_type    VARCHAR(40) NOT NULL,   -- VISA/MASTERCARD/RUPAY/NPCI/AMEX/INTERNAL
            region          VARCHAR(40),
            status          VARCHAR(20) NOT NULL,   -- UP/DOWN/DEGRADED/MAINTENANCE
            uptime_7d_pct   NUMERIC(5,2),
            avg_latency_ms  INT,
            p99_latency_ms  INT,
            error_rate_pct  NUMERIC(5,2),
            last_incident   TIMESTAMP,
            last_checked    TIMESTAMP NOT NULL,
            notes           TEXT
        )
    """))

    network_rows = [
        ("VISA-MUM-PRIMARY",      "VISA",       "Mumbai",    "DEGRADED",    98.12, 312,  890,  2.41, ts(0,8,30),  ANCHOR, "Partial recovery after morning circuit breaker event. Monitoring."),
        ("VISA-MUM-SECONDARY",    "VISA",       "Mumbai",    "UP",          99.98, 48,   120,  0.02, ts(7,9,0),   ANCHOR, "Carrying overflow traffic from primary. Stable."),
        ("VISA-DEL-PRIMARY",      "VISA",       "Delhi",     "UP",          99.91, 55,   142,  0.08, ts(0,12,0),  ANCHOR, None),
        ("MC-BLR-PRIMARY",        "MASTERCARD", "Bangalore", "UP",          99.75, 62,   180,  0.12, ts(1,14,20), ANCHOR, "Routing table refresh completed successfully."),
        ("MC-MUM-PRIMARY",        "MASTERCARD", "Mumbai",    "UP",          99.95, 44,   110,  0.04, None,        ANCHOR, None),
        ("RUPAY-MUM-PRIMARY",     "RUPAY",      "Mumbai",    "UP",          99.60, 71,   220,  0.18, ts(7,9,0),   ANCHOR, "Recovered from brief outage 7 days ago."),
        ("NPCI-UPI-CHN",          "NPCI",       "Chennai",   "UP",          99.82, 88,   310,  0.09, ts(2,10,0),  ANCHOR, "Fully recovered from Apr-25 degradation."),
        ("NPCI-UPI-MUM",          "NPCI",       "Mumbai",    "UP",          99.97, 55,   140,  0.02, None,        ANCHOR, None),
        ("AMEX-MUM",              "AMEX",       "Mumbai",    "UP",          100.0, 120,  350,  0.00, None,        ANCHOR, None),
        ("INTERNAL-SETTLEMENT",   "INTERNAL",   "Pan-India", "UP",          99.99, 18,   45,   0.01, ts(3,2,0),   ANCHOR, "Post-maintenance window. All nodes healthy."),
        ("INTERNAL-RECON",        "INTERNAL",   "Pan-India", "DEGRADED",    97.40, 340,  1200, 3.10, ts(0,3,0),   ANCHOR, "Recon pipeline lag detected. Batch team investigating."),
    ]
    for row in network_rows:
        cname, ctype, region, status, up7, latavg, latp99, errpct, linc, lchk, notes = row
        conn.execute(text("""
            INSERT INTO ops_network_status
              (circuit_name,circuit_type,region,status,uptime_7d_pct,avg_latency_ms,
               p99_latency_ms,error_rate_pct,last_incident,last_checked,notes)
            VALUES (:cn,:ct,:r,:s,:u,:la,:lp,:ep,:li,:lc,:n)
        """), {"cn":cname,"ct":ctype,"r":region,"s":status,"u":up7,"la":latavg,
               "lp":latp99,"ep":errpct,"li":linc,"lc":lchk,"n":notes})

    print("✓ ops_network_status:", len(network_rows), "rows")

    # ══════════════════════════════════════════════════════════════════
    # 3. ops_batch_jobs — settlement, recon, ETL job runs
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_batch_jobs CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_batch_jobs (
            job_run_id          SERIAL PRIMARY KEY,
            job_name            VARCHAR(80) NOT NULL,
            job_type            VARCHAR(40) NOT NULL,  -- SETTLEMENT/RECON/REPORT/ETL/HEARTBEAT_SWEEP
            status              VARCHAR(20) NOT NULL,  -- SUCCESS/FAILED/RUNNING/SKIPPED/PARTIAL
            started_at          TIMESTAMP NOT NULL,
            ended_at            TIMESTAMP,
            duration_secs       INT,
            records_input       INT,
            records_processed   INT,
            records_failed      INT,
            error_code          VARCHAR(40),
            error_message       TEXT,
            triggered_by        VARCHAR(40),           -- SCHEDULED/MANUAL/RETRY
            retry_of            INT REFERENCES ops_batch_jobs(job_run_id),
            p_date              DATE
        )
    """))

    batch_jobs = []

    # Daily settlement batch (runs at 01:30 each day)
    for day_back in range(8):
        d = ANCHOR.date() - dt.timedelta(days=day_back)
        start = dt.datetime(d.year, d.month, d.day, 1, 30, 0)
        if day_back == 0:   # Apr-27 — FAILED (linked to VISA circuit event)
            batch_jobs.append(("DAILY_SETTLEMENT_BATCH", "SETTLEMENT", "PARTIAL",
                start, start + dt.timedelta(minutes=47), 47*60,
                1241, 1194, 47, "ERR_ISSUER_TIMEOUT",
                "47 VISA transactions could not be settled — issuer host returned timeout. Will retry in next window.",
                "SCHEDULED", None, d))
        else:
            dur = random.randint(18, 38) * 60
            processed = random.randint(800, 1300)
            batch_jobs.append(("DAILY_SETTLEMENT_BATCH", "SETTLEMENT", "SUCCESS",
                start, start + dt.timedelta(seconds=dur), dur,
                processed, processed, 0, None, None, "SCHEDULED", None, d))

    # Daily recon job (runs at 03:00)
    retry_id_map = {}
    for day_back in range(8):
        d = ANCHOR.date() - dt.timedelta(days=day_back)
        start = dt.datetime(d.year, d.month, d.day, 3, 0, 0)
        if day_back == 0:   # Apr-27 — FAILED
            batch_jobs.append(("DAILY_RECON_PIPELINE", "RECON", "FAILED",
                start, start + dt.timedelta(minutes=12), 12*60,
                1241, 980, 261, "ERR_MISMATCH_COUNT",
                "Transaction count mismatch: 261 records in switch log not found in settlement file. Likely due to partial settlement batch.",
                "SCHEDULED", None, d))
            retry_id_map[d] = len(batch_jobs)  # will be retry'd
        else:
            dur = random.randint(8, 22) * 60
            inp = random.randint(700, 1300)
            batch_jobs.append(("DAILY_RECON_PIPELINE", "RECON", "SUCCESS",
                start, start + dt.timedelta(seconds=dur), dur,
                inp, inp, 0, None, None, "SCHEDULED", None, d))

    # Recon retry on Apr-27 at 07:00 (manual trigger after investigation)
    batch_jobs.append(("DAILY_RECON_PIPELINE", "RECON", "PARTIAL",
        ts(0, 7, 0), ts(0, 7, 0) + dt.timedelta(minutes=18), 18*60,
        261, 214, 47, "ERR_VISA_PENDING",
        "214/261 unmatched records reconciled manually. 47 VISA transactions still pending issuer confirmation — held for T+1 settlement.",
        "MANUAL", None, ANCHOR.date()))

    # Heartbeat sweep job (every 6 hours)
    for day_back in range(3):
        for hour in [0, 6, 12, 18]:
            d = ANCHOR.date() - dt.timedelta(days=day_back)
            start = dt.datetime(d.year, d.month, d.day, hour, 0, 0)
            dur = random.randint(2, 5) * 60
            silent = random.randint(40, 80)
            batch_jobs.append(("TERMINAL_HEARTBEAT_SWEEP", "HEARTBEAT_SWEEP", "SUCCESS",
                start, start + dt.timedelta(seconds=dur), dur,
                803, 803, 0, None,
                f"Sweep complete. {silent} terminals silent >48h flagged for field ops review.",
                "SCHEDULED", None, d))

    # Weekly MDR report
    batch_jobs.append(("WEEKLY_MDR_REPORT", "REPORT", "SUCCESS",
        ts(1, 5, 0), ts(1, 5, 0) + dt.timedelta(minutes=8), 8*60,
        803, 803, 0, None, None, "SCHEDULED", None, (ANCHOR - dt.timedelta(days=1)).date()))

    # ETL terminal master sync
    for day_back in [0, 3, 6]:
        d = ANCHOR.date() - dt.timedelta(days=day_back)
        start = dt.datetime(d.year, d.month, d.day, 4, 0, 0)
        status = "FAILED" if day_back == 0 else "SUCCESS"
        err_msg = "DSN master sync timeout — 3 records skipped. Will retry." if day_back == 0 else None
        batch_jobs.append(("TERMINAL_MASTER_SYNC_ETL", "ETL", status,
            start, start + dt.timedelta(minutes=5 if status=="SUCCESS" else 2), 300 if status=="SUCCESS" else 120,
            803, 800 if status=="FAILED" else 803, 3 if status=="FAILED" else 0,
            "ERR_DSN_TIMEOUT" if status=="FAILED" else None, err_msg, "SCHEDULED", None, d))

    for job in batch_jobs:
        jname, jtype, jstatus, jstart, jend, jdur, jinp, jproc, jfail, jerr, jerrmsg, jtrig, jretry, jpdate = job
        conn.execute(text("""
            INSERT INTO ops_batch_jobs
              (job_name,job_type,status,started_at,ended_at,duration_secs,
               records_input,records_processed,records_failed,
               error_code,error_message,triggered_by,p_date)
            VALUES (:n,:t,:s,:sa,:ea,:d,:ri,:rp,:rf,:ec,:em,:tb,:pd)
        """), {"n":jname,"t":jtype,"s":jstatus,"sa":jstart,"ea":jend,"d":jdur,
               "ri":jinp,"rp":jproc,"rf":jfail,"ec":jerr,"em":jerrmsg,"tb":jtrig,"pd":jpdate})

    print("✓ ops_batch_jobs:", len(batch_jobs), "rows")

    # ══════════════════════════════════════════════════════════════════
    # 4. ops_incidents — incident / support ticket history
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_incidents CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_incidents (
            ticket_id           VARCHAR(20) PRIMARY KEY,
            title               TEXT NOT NULL,
            description         TEXT,
            priority            VARCHAR(5) NOT NULL,     -- P1/P2/P3/P4
            status              VARCHAR(20) NOT NULL,    -- OPEN/IN_PROGRESS/RESOLVED/CLOSED
            category            VARCHAR(40),             -- NETWORK/DEVICE/SETTLEMENT/FRAUD/CONFIG
            affected_component  VARCHAR(80),
            terminal_id         VARCHAR(40),
            merchant_id         VARCHAR(60),
            response_code       VARCHAR(10),
            created_at          TIMESTAMP NOT NULL,
            updated_at          TIMESTAMP,
            resolved_at         TIMESTAMP,
            assigned_to         VARCHAR(60),
            team                VARCHAR(60),
            resolution_notes    TEXT,
            p_date              DATE
        )
    """))

    incidents = [
        # === OPEN — code-91 VISA cluster (current incident) ===
        ("INC-2026-0412", "P2 – VISA issuer inoperative: code 91 cluster on 2 terminals",
         "Terminal 91024001 (merchant 200123456789012) and T8899001 (SP0000000005346) both returning response code 91 'issuer inoperative'. 18 failures in last 7 days. Correlates with VISA-MUM-PRIMARY circuit degradation event at 08:30 on 2026-04-27. Settlement batch also partial-failed with 47 VISA records stuck.",
         "P2", "IN_PROGRESS", "NETWORK", "VISA-MUM-PRIMARY circuit",
         "91024001", "200123456789012", "91",
         ts(0, 9, 15), ts(0, 11, 30), None,
         "Rahul Sharma", "Network Operations",
         None, ANCHOR.date()),

        # === OPEN — EP006013 offline ===
        ("INC-2026-0408", "P3 – Terminal EP006013 silent >13 days (Saxena Foods, New Delhi)",
         "Terminal EP006013 at merchant SP0000000005413 (Saxena Foods, New Delhi) has not sent a heartbeat since 2026-04-14. Last health log shows 'Bad' network status. Merchant has escalated via customer care twice. Field ops dispatch pending.",
         "P3", "IN_PROGRESS", "DEVICE", "Terminal EP006013",
         "EP006013", "SP0000000005413", None,
         ts(13, 10, 0), ts(1, 14, 0), None,
         "Priya Nair", "Field Operations",
         None, ANCHOR.date()),

        # === OPEN — Recon pipeline lag ===
        ("INC-2026-0413", "P3 – Recon pipeline: 47 VISA transactions unreconciled (T+1 hold)",
         "Daily recon job on 2026-04-27 failed with ERR_MISMATCH_COUNT. 261 records unmatched initially; 214 resolved in manual retry. 47 VISA records from terminal 91024001 still pending issuer confirmation due to morning circuit event. Amount at risk: ₹3.87L.",
         "P3", "OPEN", "SETTLEMENT", "DAILY_RECON_PIPELINE",
         "91024001", "200123456789012", None,
         ts(0, 8, 0), ts(0, 12, 0), None,
         "Anjali Verma", "Settlement Operations",
         None, ANCHOR.date()),

        # === RESOLVED — NPCI UPI Apr-25 ===
        ("INC-2026-0405", "P3 – NPCI UPI circuit degraded (Chennai, 40 mins)",
         "NPCI UPI switch in Chennai degraded 10:00–10:45 on 2026-04-25. QR payment success rate dropped to 74%. 62 failed transactions across 9 terminals. Auto-recovery completed.",
         "P3", "RESOLVED", "NETWORK", "NPCI-UPI-CHN",
         None, None, "91",
         ts(2, 10, 0), ts(2, 10, 50), ts(2, 11, 0),
         "Rahul Sharma", "Network Operations",
         "NPCI circuit auto-recovered at 10:45. All 62 transactions retried successfully. Post-mortem: NPCI upstream maintenance not communicated in advance.", (ANCHOR - dt.timedelta(days=2)).date()),

        # === RESOLVED — MC BLR routing ===
        ("INC-2026-0406", "P3 – Mastercard routing failure after BIN table update (Bangalore)",
         "18 MC transactions failed with code 05 after BIN range table update on 2026-04-26. Root cause: new BIN ranges conflicted with cached routing rules. Fix: routing cache cleared.",
         "P3", "RESOLVED", "NETWORK", "MC-BLR-PRIMARY",
         None, None, "05",
         ts(1, 14, 20), ts(1, 15, 10), ts(1, 15, 30),
         "Kiran Rao", "Switch Operations",
         "Routing table cache cleared. BIN conflict resolved. Added pre-deployment BIN conflict check to runbook RBK-006.", (ANCHOR - dt.timedelta(days=1)).date()),

        # === RESOLVED — T8899001 high failure rate ===
        ("INC-2026-0399", "P3 – Terminal T8899001 excess frequency limit errors (code 65)",
         "Terminal T8899001 (SP0000000005346, Arora Apparels, Kolkata) generating high volume of code 65 'exceeds frequency limit'. 1062 occurrences. Root cause: merchant POS configured for retry loop on declined transactions, exhausting per-card daily limit.",
         "P3", "RESOLVED", "CONFIG", "Terminal T8899001",
         "T8899001", "SP0000000005346", "65",
         ts(5, 11, 0), ts(4, 14, 0), ts(4, 15, 30),
         "Priya Nair", "Merchant Operations",
         "Merchant informed. Retry logic disabled on POS terminal. Code-65 volume dropped from ~150/day to 0.", (ANCHOR - dt.timedelta(days=4)).date()),

        # === CLOSED — settlement SLA breach ===
        ("INC-2026-0388", "P2 – Settlement SLA breach: 23 merchants delayed T+2→T+3",
         "Settlement SLA breached for 23 merchants on 2026-04-21. Cause: settlement file generation job WEEKLY_MDR_REPORT ran 4 hours late due to storage I/O bottleneck on batch server.",
         "P2", "CLOSED", "SETTLEMENT", "DAILY_SETTLEMENT_BATCH",
         None, None, None,
         ts(6, 8, 0), ts(6, 14, 0), ts(5, 10, 0),
         "Anjali Verma", "Settlement Operations",
         "Batch server storage upgraded from HDD to SSD. Settlement job now averaging 22 minutes (was 4+ hours). Runbook RBK-003 updated with new SLO thresholds.", (ANCHOR - dt.timedelta(days=5)).date()),

        # Some P4 closed tickets
        ("INC-2026-0401", "P4 – Single terminal EP005652 app crash (v1.0.0.0)",
         "Terminal EP005652 crashed once on boot after firmware update to v1.0.0.0. Self-recovered. Logged for monitoring.",
         "P4", "CLOSED", "DEVICE", "Terminal EP005652",
         "EP005652", "SP0000000005052", None,
         ts(4, 16, 0), ts(4, 16, 20), ts(3, 9, 0),
         "Field Ops Bot", "Field Operations",
         "Terminal self-recovered. Monitoring for 72h. No recurrence.", (ANCHOR - dt.timedelta(days=4)).date()),
    ]

    for inc in incidents:
        (tid_,title,desc,prio,status,cat,comp,term,merch,rc,
         created,updated,resolved,assigned,team,notes,pdate) = inc
        conn.execute(text("""
            INSERT INTO ops_incidents
              (ticket_id,title,description,priority,status,category,
               affected_component,terminal_id,merchant_id,response_code,
               created_at,updated_at,resolved_at,assigned_to,team,
               resolution_notes,p_date)
            VALUES (:ti,:tl,:de,:pr,:st,:ca,:ac,:ter,:mer,:rc,
                    :cr,:up,:re,:as,:tm,:no,:pd)
        """), {"ti":tid_,"tl":title,"de":desc,"pr":prio,"st":status,"ca":cat,
               "ac":comp,"ter":term,"mer":merch,"rc":rc,
               "cr":created,"up":updated,"re":resolved,"as":assigned,"tm":team,
               "no":notes,"pd":pdate})

    print("✓ ops_incidents:", len(incidents), "rows")

    # ══════════════════════════════════════════════════════════════════
    # 5. ops_deployments — app, firmware, config deployment events
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_deployments CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_deployments (
            deploy_id           VARCHAR(20) PRIMARY KEY,
            component           VARCHAR(80) NOT NULL,
            deploy_type         VARCHAR(40) NOT NULL,  -- FIRMWARE/APP_UPDATE/CONFIG/HOTFIX/ROLLBACK
            version_from        VARCHAR(40),
            version_to          VARCHAR(40) NOT NULL,
            status              VARCHAR(20) NOT NULL,  -- SUCCESS/FAILED/PARTIAL/ROLLED_BACK
            deployed_at         TIMESTAMP NOT NULL,
            completed_at        TIMESTAMP,
            deployed_by         VARCHAR(60),
            terminals_targeted  INT,
            terminals_updated   INT,
            terminals_failed    INT,
            change_ref          VARCHAR(30),           -- linked change ticket
            notes               TEXT,
            rollback_reason     TEXT,
            p_date              DATE
        )
    """))

    deployments = [
        # === Firmware 1.0.0.1 push (2 days before code-91 spike — correlation point) ===
        ("DEP-2026-0089", "POS Terminal Firmware", "FIRMWARE",
         "1.0.0.0", "1.0.0.1", "PARTIAL",
         ts(2, 2, 0), ts(2, 4, 30),
         "Release Bot", 803, 791, 12,
         "CHG-2026-0134",
         "Firmware 1.0.0.1: improved VISA auth retry logic, heartbeat interval reduced to 5 min, memory leak fix. 12 terminals failed update (EP005652, EP006013 + 10 others) — will retry in next window.",
         None, (ANCHOR - dt.timedelta(days=2)).date()),

        # === App config push — VISA retry timeout change ===
        ("DEP-2026-0088", "POS App Config — VISA Timeout", "CONFIG",
         "timeout_8000ms", "timeout_6000ms", "SUCCESS",
         ts(3, 14, 0), ts(3, 14, 20),
         "Kiran Rao", 803, 803, 0,
         "CHG-2026-0131",
         "Reduced VISA authorisation timeout from 8000ms to 6000ms per card scheme recommendation. Applied to all 803 terminals.",
         None, (ANCHOR - dt.timedelta(days=3)).date()),

        # === Switch routing config ===
        ("DEP-2026-0085", "SWITCH-MUM-01 Routing Table", "CONFIG",
         "v44.2", "v44.3", "SUCCESS",
         ts(4, 3, 0), ts(4, 3, 15),
         "Rahul Sharma", None, None, None,
         "CHG-2026-0128",
         "Added 4 new VISA BIN ranges. Updated MC routing weights for Mumbai-Bangalore traffic.", None,
         (ANCHOR - dt.timedelta(days=4)).date()),

        # === Hotfix — retry loop fix for T8899001 ===
        ("DEP-2026-0086", "Terminal Config — Retry Logic Patch", "HOTFIX",
         "retry_loop_v1", "retry_loop_v2", "SUCCESS",
         ts(3, 16, 0), ts(3, 16, 5),
         "Priya Nair", 1, 1, 0,
         "INC-2026-0399",
         "Disabled aggressive retry loop on T8899001 that was causing code-65 frequency exhaustion. Single terminal targeted.",
         None, (ANCHOR - dt.timedelta(days=3)).date()),

        # === Settlement batch server upgrade ===
        ("DEP-2026-0082", "Batch Server Storage Upgrade", "APP_UPDATE",
         "HDD-2TB", "SSD-4TB", "SUCCESS",
         ts(5, 10, 0), ts(5, 12, 30),
         "Infra Team", None, None, None,
         "INC-2026-0388",
         "Storage upgrade to resolve settlement job latency. Batch server I/O throughput improved 18x.", None,
         (ANCHOR - dt.timedelta(days=5)).date()),

        # === Failed firmware rollback attempt ===
        ("DEP-2026-0090", "POS Terminal Firmware — Retry Failed Terminals", "FIRMWARE",
         "1.0.0.0", "1.0.0.1", "PARTIAL",
         ts(0, 22, 0), ts(0, 23, 15),
         "Release Bot", 12, 8, 4,
         "CHG-2026-0134",
         "Retry push to 12 terminals that failed DEP-2026-0089. 8 updated successfully. EP006013 and 3 others still unreachable (offline).",
         None, ANCHOR.date()),
    ]

    for dep in deployments:
        (did,comp,dtype,vfrom,vto,dstatus,dat,cat,dby,
         tgt,upd,fail,chref,notes,rbreason,pdate) = dep
        conn.execute(text("""
            INSERT INTO ops_deployments
              (deploy_id,component,deploy_type,version_from,version_to,status,
               deployed_at,completed_at,deployed_by,terminals_targeted,
               terminals_updated,terminals_failed,change_ref,notes,rollback_reason,p_date)
            VALUES (:id,:co,:dt,:vf,:vt,:st,:da,:ca,:db,:tt,:tu,:tf,:cr,:no,:rb,:pd)
        """), {"id":did,"co":comp,"dt":dtype,"vf":vfrom,"vt":vto,"st":dstatus,
               "da":dat,"ca":cat,"db":dby,"tt":tgt,"tu":upd,"tf":fail,
               "cr":chref,"no":notes,"rb":rbreason,"pd":pdate})

    print("✓ ops_deployments:", len(deployments), "rows")

    # ══════════════════════════════════════════════════════════════════
    # 6. ops_alerts — fired alerts + SLA breaches
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_alerts CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_alerts (
            alert_id            SERIAL PRIMARY KEY,
            alert_name          VARCHAR(120) NOT NULL,
            alert_type          VARCHAR(40) NOT NULL,   -- THRESHOLD/ANOMALY/HEARTBEAT/SLA_BREACH/CIRCUIT
            severity            VARCHAR(20) NOT NULL,   -- CRITICAL/HIGH/MEDIUM/LOW
            fired_at            TIMESTAMP NOT NULL,
            resolved_at         TIMESTAMP,
            is_active           BOOLEAN DEFAULT TRUE,
            component           VARCHAR(80),
            terminal_id         VARCHAR(40),
            merchant_id         VARCHAR(60),
            metric_name         VARCHAR(80),
            metric_value        NUMERIC(12,4),
            threshold_value     NUMERIC(12,4),
            sla_target          VARCHAR(80),
            sla_status          VARCHAR(20),            -- BREACHED/AT_RISK/MET
            acknowledged_by     VARCHAR(60),
            linked_incident     VARCHAR(20),
            p_date              DATE
        )
    """))

    alerts = [
        # === ACTIVE — fleet SR SLA breach ===
        ("Fleet Success Rate Below SLA (74.6% < 90%)", "SLA_BREACH", "CRITICAL",
         ts(0, 9, 15), None, True,
         "Fleet", None, None, "fleet_success_rate_pct", 74.61, 90.0,
         "Fleet SR ≥ 90%", "BREACHED", "Rahul Sharma", "INC-2026-0412", ANCHOR.date()),

        # === ACTIVE — code-91 anomaly ===
        ("Anomaly: Response Code 91 Spike (+340% vs baseline)", "ANOMALY", "HIGH",
         ts(0, 8, 45), None, True,
         "VISA-MUM-PRIMARY", "91024001", "200123456789012",
         "rc91_failure_count", 18, 4,
         "RC-91 count ≤ baseline+2σ", "BREACHED", "Rahul Sharma", "INC-2026-0412", ANCHOR.date()),

        # === ACTIVE — recon pipeline ===
        ("Recon Pipeline: 47 Unreconciled Records (SLA: T+1)", "SLA_BREACH", "HIGH",
         ts(0, 7, 30), None, True,
         "DAILY_RECON_PIPELINE", None, None,
         "unreconciled_txn_count", 47, 0,
         "All transactions reconciled within T+1", "BREACHED", "Anjali Verma", "INC-2026-0413", ANCHOR.date()),

        # === ACTIVE — terminal offline ===
        ("Terminal EP006013 Heartbeat Missing >13 Days", "HEARTBEAT", "HIGH",
         ts(13, 14, 0), None, True,
         "Terminal EP006013", "EP006013", "SP0000000005413",
         "hours_since_heartbeat", 312, 48,
         "Heartbeat within 48h", "BREACHED", "Priya Nair", "INC-2026-0408", ANCHOR.date()),

        # === ACTIVE — settlement batch partial ===
        ("Settlement Batch PARTIAL: 47 Failed Records", "THRESHOLD", "HIGH",
         ts(0, 2, 20), None, True,
         "DAILY_SETTLEMENT_BATCH", None, None,
         "settlement_failed_records", 47, 0,
         "Zero failed settlement records", "BREACHED", "Anjali Verma", "INC-2026-0413", ANCHOR.date()),

        # === RESOLVED — NPCI circuit ===
        ("NPCI UPI Circuit Degraded — Chennai", "CIRCUIT", "MEDIUM",
         ts(2, 10, 0), ts(2, 10, 50), False,
         "NPCI-UPI-CHN", None, None,
         "circuit_error_rate_pct", 26.0, 5.0,
         "Circuit error rate < 5%", "BREACHED", "Rahul Sharma", "INC-2026-0405", (ANCHOR - dt.timedelta(days=2)).date()),

        # === RESOLVED — MC routing ===
        ("Mastercard Routing Failure: 18 Transactions Affected", "THRESHOLD", "MEDIUM",
         ts(1, 14, 20), ts(1, 15, 30), False,
         "MC-BLR-PRIMARY", None, None,
         "mc_failed_txns_5min", 18, 3,
         "MC failed transactions (5m window) ≤ 3", "BREACHED", "Kiran Rao", "INC-2026-0406", (ANCHOR - dt.timedelta(days=1)).date()),

        # === ACTIVE — high failure rate terminals (top offenders) ===
        ("Terminal T8899001 Success Rate Critical (< 75%)", "THRESHOLD", "MEDIUM",
         ts(0, 6, 0), None, True,
         "Terminal T8899001", "T8899001", "SP0000000005346",
         "terminal_success_rate_pct", 71.4, 75.0,
         "Terminal SR ≥ 75%", "BREACHED", None, None, ANCHOR.date()),

        # === LOW — memory alert on a terminal ===
        ("Terminal EP005873 Internal Memory Low (<10%)", "THRESHOLD", "LOW",
         ts(1, 18, 0), None, True,
         "Terminal EP005873", "EP005873", "SP0000000005273",
         "internal_memory_free_pct", 8.2, 10.0,
         "Internal memory > 10% free", "BREACHED", None, None, (ANCHOR - dt.timedelta(days=1)).date()),
    ]

    for al in alerts:
        (aname,atype,asev,fired,resolved,active,
         comp,term,merch,metric,mval,tval,
         sla,slast,ack,linc,pdate) = al
        conn.execute(text("""
            INSERT INTO ops_alerts
              (alert_name,alert_type,severity,fired_at,resolved_at,is_active,
               component,terminal_id,merchant_id,metric_name,metric_value,threshold_value,
               sla_target,sla_status,acknowledged_by,linked_incident,p_date)
            VALUES (:an,:at,:as,:fi,:re,:ia,:co,:te,:me,:mn,:mv,:tv,
                    :sl,:ss,:ac,:li,:pd)
        """), {"an":aname,"at":atype,"as":asev,"fi":fired,"re":resolved,"ia":active,
               "co":comp,"te":term,"me":merch,"mn":metric,"mv":mval,"tv":tval,
               "sl":sla,"ss":slast,"ac":ack,"li":linc,"pd":pdate})

    print("✓ ops_alerts:", len(alerts), "rows")

    # ══════════════════════════════════════════════════════════════════
    # 7. ops_ownership_map — who owns what
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_ownership_map CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_ownership_map (
            id              SERIAL PRIMARY KEY,
            component_type  VARCHAR(40) NOT NULL,  -- TERMINAL_GROUP/CIRCUIT/BATCH_JOB/SERVICE/REGION
            component_id    VARCHAR(120) NOT NULL,
            team_name       VARCHAR(80) NOT NULL,
            team_email      VARCHAR(120),
            primary_contact VARCHAR(80),
            oncall_contact  VARCHAR(80),
            escalation_l1   VARCHAR(80),
            escalation_l2   VARCHAR(80),
            sla_tier        VARCHAR(10),            -- PLATINUM/GOLD/SILVER
            runbook_ids     TEXT,                  -- comma-separated runbook IDs
            notes           TEXT
        )
    """))

    ownership = [
        ("CIRCUIT",       "VISA-MUM-PRIMARY",          "Network Operations",    "netops@duxiq.in",      "Rahul Sharma",   "NetOps On-Call",     "Vikram Mehta (Head, Network)", "CTO",                "PLATINUM", "RBK-001,RBK-002", "SLA: 99.95% uptime. P1 response: 15 min."),
        ("CIRCUIT",       "VISA-DEL-PRIMARY",           "Network Operations",    "netops@duxiq.in",      "Rahul Sharma",   "NetOps On-Call",     "Vikram Mehta",                 "CTO",                "PLATINUM", "RBK-001,RBK-002", None),
        ("CIRCUIT",       "MC-BLR-PRIMARY",             "Switch Operations",     "switchops@duxiq.in",   "Kiran Rao",      "SwitchOps On-Call",  "Divya Singh (Head, Switch)",   "CTO",                "PLATINUM", "RBK-001,RBK-006", None),
        ("CIRCUIT",       "NPCI-UPI-CHN",               "Network Operations",    "netops@duxiq.in",      "Rahul Sharma",   "NetOps On-Call",     "Vikram Mehta",                 "CTO",                "GOLD",     "RBK-001,RBK-007", None),
        ("CIRCUIT",       "RUPAY-MUM-PRIMARY",          "Network Operations",    "netops@duxiq.in",      "Sonal Joshi",    "NetOps On-Call",     "Vikram Mehta",                 "CTO",                "GOLD",     "RBK-001",         None),
        ("CIRCUIT",       "INTERNAL-SETTLEMENT",        "Settlement Operations", "settlement@duxiq.in",  "Anjali Verma",   "Settlement On-Call", "Deepak Kulkarni (Head, Ops)",  "COO",                "PLATINUM", "RBK-003,RBK-004", "SLA: T+1 settlement. Breach escalates to COO."),
        ("CIRCUIT",       "INTERNAL-RECON",             "Settlement Operations", "settlement@duxiq.in",  "Anjali Verma",   "Settlement On-Call", "Deepak Kulkarni",              "COO",                "GOLD",     "RBK-003,RBK-005", None),
        ("BATCH_JOB",     "DAILY_SETTLEMENT_BATCH",     "Settlement Operations", "settlement@duxiq.in",  "Anjali Verma",   "Settlement On-Call", "Deepak Kulkarni",              "COO",                "PLATINUM", "RBK-003",         "Runs 01:30 IST daily. SLA: complete by 05:00."),
        ("BATCH_JOB",     "DAILY_RECON_PIPELINE",       "Settlement Operations", "settlement@duxiq.in",  "Anjali Verma",   "Settlement On-Call", "Deepak Kulkarni",              "COO",                "GOLD",     "RBK-003,RBK-005", "Runs 03:00 IST daily."),
        ("BATCH_JOB",     "TERMINAL_HEARTBEAT_SWEEP",   "Field Operations",      "fieldops@duxiq.in",    "Priya Nair",     "FieldOps On-Call",   "Deepak Kulkarni",              "COO",                "SILVER",   "RBK-008",         None),
        ("TERMINAL_GROUP","Mumbai Fleet",               "Field Operations",      "fieldops@duxiq.in",    "Priya Nair",     "FieldOps On-Call",   "Deepak Kulkarni",              "COO",                "GOLD",     "RBK-008,RBK-009", "~210 terminals. Field engineer: Santosh Patil (+91-98200-00001)."),
        ("TERMINAL_GROUP","Delhi Fleet",                "Field Operations",      "fieldops@duxiq.in",    "Priya Nair",     "FieldOps On-Call",   "Deepak Kulkarni",              "COO",                "GOLD",     "RBK-008,RBK-009", "~195 terminals. Field engineer: Arun Kumar (+91-98110-00002)."),
        ("TERMINAL_GROUP","Bangalore Fleet",            "Field Operations",      "fieldops@duxiq.in",    "Priya Nair",     "FieldOps On-Call",   "Deepak Kulkarni",              "COO",                "GOLD",     "RBK-008,RBK-009", "~130 terminals. Field engineer: Ravi Gowda (+91-98440-00003)."),
        ("SERVICE",       "POS Terminal Firmware",      "Platform Engineering",  "platform@duxiq.in",    "Kiran Rao",      "Platform On-Call",   "Divya Singh",                  "CTO",                "GOLD",     "RBK-010",         "Current prod: v1.0.0.1. Rollback: v1.0.0.0."),
        ("SERVICE",       "POS App Config",             "Platform Engineering",  "platform@duxiq.in",    "Kiran Rao",      "Platform On-Call",   "Divya Singh",                  "CTO",                "PLATINUM", "RBK-010,RBK-011", None),
        ("REGION",        "Mumbai",                     "Field Operations",      "fieldops@duxiq.in",    "Priya Nair",     "FieldOps On-Call",   "Deepak Kulkarni",              "COO",                "GOLD",     "RBK-008",         None),
        ("REGION",        "Delhi",                      "Field Operations",      "fieldops@duxiq.in",    "Priya Nair",     "FieldOps On-Call",   "Deepak Kulkarni",              "COO",                "GOLD",     "RBK-008",         None),
    ]

    for ow in ownership:
        (ctype,cid,tname,temail,pcon,oncall,esc1,esc2,sla,rbids,notes) = ow
        conn.execute(text("""
            INSERT INTO ops_ownership_map
              (component_type,component_id,team_name,team_email,primary_contact,
               oncall_contact,escalation_l1,escalation_l2,sla_tier,runbook_ids,notes)
            VALUES (:ct,:ci,:tn,:te,:pc,:oc,:e1,:e2,:sl,:rb,:no)
        """), {"ct":ctype,"ci":cid,"tn":tname,"te":temail,"pc":pcon,
               "oc":oncall,"e1":esc1,"e2":esc2,"sl":sla,"rb":rbids,"no":notes})

    print("✓ ops_ownership_map:", len(ownership), "rows")

    # ══════════════════════════════════════════════════════════════════
    # 8. ops_runbooks — step-by-step operational runbooks
    # ══════════════════════════════════════════════════════════════════
    conn.execute(text("DROP TABLE IF EXISTS ops_runbooks CASCADE"))
    conn.execute(text("""
        CREATE TABLE ops_runbooks (
            runbook_id      VARCHAR(20) PRIMARY KEY,
            title           TEXT NOT NULL,
            applies_to      TEXT,           -- comma-sep response codes OR component names
            trigger         TEXT,           -- when to use this runbook
            owner_team      VARCHAR(80),
            last_updated    DATE,
            steps           TEXT NOT NULL   -- numbered plain-text steps
        )
    """))

    runbooks = [
        ("RBK-001",
         "Issuer / Switch Circuit Degradation Response (Code 91 / 96)",
         "91,96,68",
         "Response code 91 or 96 affecting ≥2 terminals or ≥1 merchant; or circuit alert fired",
         "Network Operations", dt.date(2026, 3, 15),
         """1. CHECK blast radius: confirm whether code 91/96 is isolated (1 merchant) or fleet-wide (≥5 terminals).
2. CHECK ops_switch_events for any CIRCUIT_DEGRADED or CIRCUIT_BREAKER_OPEN event in the last 2 hours.
3. CHECK ops_network_status for the affected card scheme circuit (VISA/MC/RUPAY) — look for status=DEGRADED/DOWN.
4. If circuit event exists: open P2 incident, assign to Network Operations on-call.
5. Contact card scheme NOC (VISA: +1-800-847-2911 | MC: +1-636-722-7111 | NPCI: 1800-120-1740).
6. Notify affected merchants via SMS template T-DECLINE-91 if impact > 30 min.
7. Trigger manual retry for stuck settlement records via ops_batch_jobs MANUAL trigger.
8. If no switch event: check terminal connectivity (soundbox_health_log network_status) — may be device-side.
9. Escalate to L2 (Head of Network) if not resolved in 60 min."""),

        ("RBK-002",
         "Acquirer Network Circuit Failover Procedure",
         "VISA-MUM-PRIMARY,MC-BLR-PRIMARY,NPCI-UPI-CHN",
         "Primary circuit DOWN or DEGRADED >15 min",
         "Network Operations", dt.date(2026, 2, 20),
         """1. Confirm circuit status in ops_network_status (status = DOWN or DEGRADED).
2. Log into switch management console (SWITCH-MUM-01 / SWITCH-DEL-01 etc.).
3. Shift traffic to secondary circuit: update routing weight in switch config.
4. Deploy config via ops_deployments as deploy_type=CONFIG, change_ref=auto-generated.
5. Monitor traffic on secondary for 10 min — verify error rate drops below 1%.
6. Open incident ticket, link to circuit alert and switch event.
7. Engage card scheme technical support for primary circuit recovery ETA.
8. Do NOT revert to primary until primary uptime is confirmed stable for ≥30 min."""),

        ("RBK-003",
         "Settlement Batch Failure / Partial Settlement Recovery",
         "DAILY_SETTLEMENT_BATCH,DAILY_RECON_PIPELINE",
         "Settlement batch status = FAILED or PARTIAL; unreconciled record count > 0",
         "Settlement Operations", dt.date(2026, 4, 1),
         """1. Check ops_batch_jobs for the failed/partial run — note records_failed and error_code.
2. ERR_ISSUER_TIMEOUT: retry after circuit recovery (link to RBK-001). Use MANUAL trigger.
3. ERR_MISMATCH_COUNT: run recon_manual_match script — cross-reference switch log vs settlement file.
4. For VISA pending records: contact VISA settlement desk (visasettlement@visa.com) with RRN list.
5. Update linked incident ticket with retry status and expected resolution time.
6. If records_failed > 100: escalate to Head of Settlement Operations immediately.
7. Merchant communication: if settlement delay > T+1, trigger SMS template T-SETTLEMENT-DELAY.
8. Post-resolution: verify all records in settlement_details table with settlement_status = SETTLED."""),

        ("RBK-004",
         "Reconciliation Mismatch Investigation",
         "DAILY_RECON_PIPELINE,ERR_MISMATCH_COUNT",
         "Recon job returns ERR_MISMATCH_COUNT or unreconciled count > 0",
         "Settlement Operations", dt.date(2026, 3, 10),
         """1. Get unmatched RRNs from recon job output log.
2. Query pos_transaction_details WHERE retrieval_reference_number IN (unmatched_rrns).
3. Cross-check against settlement_details for same merchant+date.
4. Category A — found in pos_transaction_details but not settlement: likely settlement file generation issue → rerun settlement export for that date.
5. Category B — in settlement file but not pos_transaction_details: investigate switch log for late-arriving records.
6. Category C — duplicate RRNs: flag for fraud ops review.
7. For VISA records: confirm with VISA using their online dispute tool before marking as unreconciled."""),

        ("RBK-005",
         "Terminal Offline / No Heartbeat Response",
         "HEARTBEAT,EP006013",
         "Terminal heartbeat missing >48 hours; heartbeat alert fired",
         "Field Operations", dt.date(2026, 4, 10),
         """1. Confirm last heartbeat time and hours_silent from soundbox_health_log.
2. Check soundbox_disconnectivity_log for MQTT disconnect reason — look for POWER_OFF, NETWORK_LOSS, APP_CRASH.
3. Check last network_status from soundbox_health_log — if 'Bad' or null: likely connectivity issue.
4. Call merchant directly (use mid_master.merchant_phone or ops contact) — verify device is powered on.
5. If merchant confirms device on but no heartbeat: dispatch field engineer (see ops_ownership_map for region contact).
6. Check if firmware update is pending (DEP status=PARTIAL for that terminal) — failed update can prevent heartbeat.
7. Field engineer steps: (a) power cycle, (b) verify SIM status, (c) check antenna, (d) factory reset if needed.
8. Update incident ticket with field visit outcome. If resolved, verify heartbeat in ops_alerts."""),

        ("RBK-006",
         "BIN Table Update Routing Conflict Resolution",
         "05,MC-BLR-PRIMARY",
         "MC/VISA routing failures after BIN table deployment",
         "Switch Operations", dt.date(2026, 4, 26),
         """1. Check ops_deployments for recent CONFIG deploy to switch routing table.
2. Verify if error spike started within 30 min of deploy completion.
3. Clear routing cache on affected switch node: ssh switchops@SWITCH-XXX-XX 'clear route-cache'.
4. If not resolved: rollback BIN table to previous version (ops_deployments deploy_type=ROLLBACK).
5. Re-run BIN conflict validation script before next deployment.
6. Update runbook with new BIN ranges that caused conflict for reference."""),

        ("RBK-007",
         "UPI / QR Payment Circuit Degradation",
         "NPCI-UPI-CHN,NPCI-UPI-MUM,91",
         "NPCI UPI circuit degraded; QR success rate < 85%",
         "Network Operations", dt.date(2026, 2, 28),
         """1. Check ops_network_status for NPCI circuit status.
2. Check ops_switch_events for CIRCUIT_DEGRADED events on NPCI nodes.
3. Call NPCI NOC: 1800-120-1740. Get incident reference number.
4. If NPCI confirms outage: notify affected merchants via SMS template T-UPI-DOWN.
5. Suggest merchant fallback: instruct to accept card swipe/dip instead.
6. Monitor: once NPCI confirms restoration, verify QR success rate recovery in transaction_trends."""),

        ("RBK-008",
         "Field Dispatch for Offline Terminal",
         "HEARTBEAT",
         "Terminal offline confirmed (powered, connectivity verified) — requires physical inspection",
         "Field Operations", dt.date(2026, 3, 1),
         """1. Confirm merchant address from mid_master (merchant_address, merchant_city).
2. Assign nearest field engineer from ops_ownership_map (component_type=REGION, component_id=<city>).
3. Create field visit ticket with: terminal_id, merchant_id, last_heartbeat, error description.
4. Engineer checklist on-site: (a) power status, (b) SIM tray and data balance, (c) app version, (d) network bars.
5. If hardware fault: initiate device replacement via Device Management portal.
6. Update incident ticket with visit outcome and new heartbeat confirmation timestamp."""),
    ]

    for rbk in runbooks:
        rid, title, applies, trigger, team, updated, steps = rbk
        conn.execute(text("""
            INSERT INTO ops_runbooks (runbook_id,title,applies_to,trigger,owner_team,last_updated,steps)
            VALUES (:ri,:ti,:ap,:tr,:te,:up,:st)
        """), {"ri":rid,"ti":title,"ap":applies,"tr":trigger,"te":team,"up":updated,"st":steps})

    print("✓ ops_runbooks:", len(runbooks), "rows")

print("\n✅ All 7 augmentation tables seeded successfully.")
EOF