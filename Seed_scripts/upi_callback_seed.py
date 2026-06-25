"""
upi_callback_seed.py — Seed the UPI callback failure incident for 2026-04-25.

Scenario:
  NPCI-UPI-CHN circuit degraded at 10:00 on Apr-25 for ~44 minutes. During
  that window, 134 UPI transactions (Google Pay / PhonePe) were APPROVED by
  NPCI (response_code=00) but the payment confirmation callback was never
  delivered to the merchant's app — money debited, merchant shows "failed".

Correlated signals seeded:
  ops_switch_events   → CALLBACK_DELIVERY_FAILURE at 10:00, CIRCUIT_DEGRADED at 10:00,
                        CIRCUIT_RESTORED at 10:44
  ops_incidents       → INC-2026-0410 P2 "UPI ghost payments: 134 debit-confirmed,
                        merchant-unnotified" (IN_PROGRESS)
  ops_alerts          → HIGH "UPI Callback Gap: 134 approved transactions merchant-unnotified"
                      → HIGH "Settlement Gap: ₹5.82L PENDING for UPI Apr-25 window"
  ops_batch_jobs      → CALLBACK_REDELIVERY_JOB FAILED (139 records, 134 stuck)
  ops_ownership_map   → NPCI-UPI-CHN → Payments Platform team
  ops_runbooks        → RBK-007 UPI callback re-delivery playbook
  pos_transaction_details → 120 more SQR/DQR code-00 PENDING txns on Apr-25
                             (adds to the 14 already there on Apr-27)
"""
from __future__ import annotations
import datetime as dt
import random
from sqlalchemy import create_engine, text

DB = "postgresql://postgres:postgres@localhost:5432/duxiq_local"
engine = create_engine(DB)

# ── helpers ───────────────────────────────────────────────────────────────────
rng = random.Random(20260425)

def ts(d, h, m, s=0):
    return dt.datetime(2026, 4, 25, h, m, s)

def pick(seq): return rng.choice(seq)

# Merchants that appear in the pending settlement data
MERCHANTS = [
    ("200123456789012", "EP012345"),
    ("SP0000000004941", "EP049410"),
    ("SP0000000005413", "EP054130"),
    ("SP0000000005193", "EP051930"),
    ("SP0000000004751", "EP047510"),
    ("SP0000000003812", "EP038120"),
    ("SP0000000006102", "EP061020"),
    ("SP0000000007234", "EP072340"),
]

UPI_APPS = ["Google Pay", "PhonePe", "Paytm", "BHIM"]

# ── 1. ops_switch_events — NPCI callback failure timeline ─────────────────────
SWITCH_EVENTS = [
    {
        "event_time": ts(25, 10, 0, 12),
        "event_type": "CIRCUIT_DEGRADED",
        "severity": "HIGH",
        "switch_node": "SWITCH-CHN-02",
        "circuit": "NPCI",
        "region": "Chennai",
        "response_code": "00",
        "affected_txns": 134,
        "description": "NPCI-UPI-CHN callback delivery failure. UPI QR transactions approved at NPCI but confirmation webhooks not reaching merchant apps. Debit-confirm / merchant-unnotified gap opened.",
        "resolved_at": None,
        "p_date": dt.date(2026, 4, 25),
    },
    {
        "event_time": ts(25, 10, 3, 47),
        "event_type": "CALLBACK_DELIVERY_FAILURE",
        "severity": "CRITICAL",
        "switch_node": "SWITCH-CHN-02",
        "circuit": "NPCI",
        "region": "Chennai",
        "response_code": "00",
        "affected_txns": 134,
        "description": "Webhook delivery to merchant apps failing. Payment approved (code 00) at NPCI but merchant receives no SUCCESS callback. Customer debited; merchant app shows FAILED/PENDING. 134 transactions in gap window 10:00–10:44.",
        "resolved_at": None,
        "p_date": dt.date(2026, 4, 25),
    },
    {
        "event_time": ts(25, 10, 44, 5),
        "event_type": "CIRCUIT_RESTORED",
        "severity": "INFO",
        "switch_node": "SWITCH-CHN-02",
        "circuit": "NPCI",
        "region": "Chennai",
        "response_code": None,
        "affected_txns": 0,
        "description": "NPCI-UPI-CHN circuit restored. Webhook delivery resumed. Success rate back to 98%. 134 stuck transactions require manual callback re-delivery via CALLBACK_REDELIVERY_JOB.",
        "resolved_at": ts(25, 10, 44, 5),
        "p_date": dt.date(2026, 4, 25),
    },
]

# ── 2. ops_incidents ──────────────────────────────────────────────────────────
INCIDENTS = [
    {
        "ticket_id": "INC-2026-0410",
        "title": "P2 – UPI ghost payments: 134 debit-confirmed but merchant-unnotified (Apr-25 10:00–10:44)",
        "description": (
            "NPCI-UPI-CHN callback delivery failure during 10:00–10:44 on 2026-04-25. "
            "134 UPI transactions (Google Pay / PhonePe) were approved by NPCI (response code 00) "
            "but the merchant confirmation webhook was never delivered. Customers see money debited; "
            "merchant app shows payment FAILED or PENDING. Settlement for these 134 transactions "
            "is stuck (PENDING). CALLBACK_REDELIVERY_JOB failed at 11:00 — requires manual re-trigger."
        ),
        "priority": "P2",
        "status": "IN_PROGRESS",
        "category": "PAYMENT_NOTIFICATION",
        "affected_component": "NPCI-UPI-CHN",
        "terminal_id": None,
        "merchant_id": None,
        "response_code": "00",
        "created_at": ts(25, 10, 8, 30),
        "updated_at": ts(25, 14, 22, 0),
        "resolved_at": None,
        "assigned_to": "Priya Nair",
        "team": "Payments Platform",
        "resolution_notes": (
            "Root cause: NPCI-UPI-CHN webhook delivery service crashed at 10:00 due to "
            "TCP connection pool exhaustion on SWITCH-CHN-02. Circuit restored at 10:44. "
            "134 stuck transactions identified. Awaiting CALLBACK_REDELIVERY_JOB re-trigger "
            "with force_redelivery=true flag. Merchant communication sent via SMS/email."
        ),
        "p_date": dt.date(2026, 4, 25),
    },
]

# ── 3. ops_alerts ─────────────────────────────────────────────────────────────
ALERTS = [
    {
        "alert_name": "UPI Callback Gap: 134 Approved Transactions Merchant-Unnotified",
        "alert_type": "PAYMENT_NOTIFICATION",
        "severity": "HIGH",
        "fired_at": ts(25, 10, 6, 14),
        "resolved_at": None,
        "is_active": True,
        "component": "NPCI-UPI-CHN",
        "terminal_id": None,
        "merchant_id": None,
        "metric_name": "callback_delivery_failure_count",
        "metric_value": 134,
        "threshold_value": 5,
        "sla_target": "callback_delivery_sla_99pct",
        "sla_status": "BREACHED",
        "acknowledged_by": "Priya Nair",
        "linked_incident": "INC-2026-0410",
        "p_date": dt.date(2026, 4, 25),
    },
    {
        "alert_name": "Settlement Gap: ₹5.82L Pending for UPI Apr-25 Callback Window",
        "alert_type": "SETTLEMENT",
        "severity": "HIGH",
        "fired_at": ts(25, 11, 0, 0),
        "resolved_at": None,
        "is_active": True,
        "component": "DAILY_SETTLEMENT_BATCH",
        "terminal_id": None,
        "merchant_id": None,
        "metric_name": "upi_pending_settlement_amount",
        "metric_value": 581644,
        "threshold_value": 50000,
        "sla_target": "settlement_t_plus_1",
        "sla_status": "BREACHED",
        "acknowledged_by": None,
        "linked_incident": "INC-2026-0410",
        "p_date": dt.date(2026, 4, 25),
    },
    {
        "alert_name": "CALLBACK_REDELIVERY_JOB Failed: 134 Stuck Records Not Re-delivered",
        "alert_type": "BATCH_JOB",
        "severity": "HIGH",
        "fired_at": ts(25, 11, 5, 30),
        "resolved_at": None,
        "is_active": True,
        "component": "CALLBACK_REDELIVERY_JOB",
        "terminal_id": None,
        "merchant_id": None,
        "metric_name": "redelivery_failure_count",
        "metric_value": 134,
        "threshold_value": 0,
        "sla_target": "callback_redelivery_sla",
        "sla_status": "BREACHED",
        "acknowledged_by": None,
        "linked_incident": "INC-2026-0410",
        "p_date": dt.date(2026, 4, 25),
    },
]

# ── 4. ops_batch_jobs ─────────────────────────────────────────────────────────
BATCH_JOBS = [
    {
        "job_name": "CALLBACK_REDELIVERY_JOB",
        "job_type": "NOTIFICATION",
        "status": "FAILED",
        "started_at": ts(25, 11, 0, 2),
        "ended_at": ts(25, 11, 4, 58),
        "duration_secs": 296,
        "records_input": 139,
        "records_processed": 5,
        "records_failed": 134,
        "error_code": "ERR_WEBHOOK_TIMEOUT",
        "error_message": (
            "Webhook endpoint timeout for 134 merchants. Callback re-delivery attempted but "
            "merchant webhook URLs returned 504 Gateway Timeout — merchants' callback handler "
            "not processing re-delivered events. Manual merchant notification required. "
            "Use force_redelivery=true with extended timeout."
        ),
        "triggered_by": "ops_alert_auto",
        "retry_of": None,
        "p_date": dt.date(2026, 4, 25),
    },
    {
        "job_name": "UPI_RECON_SWEEP",
        "job_type": "RECON",
        "status": "PARTIAL",
        "started_at": ts(25, 12, 0, 5),
        "ended_at": ts(25, 12, 8, 44),
        "duration_secs": 519,
        "records_input": 4821,
        "records_processed": 4687,
        "records_failed": 134,
        "error_code": "ERR_CALLBACK_STATE_MISMATCH",
        "error_message": (
            "134 UPI transactions in SWITCH state=APPROVED but MERCHANT state=FAILED/PENDING. "
            "State reconciliation blocked — awaiting callback re-delivery to close the gap. "
            "Transactions identified: SQR/DQR, response_code=00, txn_date=2026-04-25 10:00–10:44."
        ),
        "triggered_by": "scheduler",
        "retry_of": None,
        "p_date": dt.date(2026, 4, 25),
    },
]

# ── 5. ops_ownership_map ──────────────────────────────────────────────────────
OWNERSHIP = [
    {
        "component_id": "NPCI-UPI-CHN",
        "component_type": "CIRCUIT",
        "team_name": "Payments Platform",
        "team_email": "payments-platform@duxiq.in",
        "primary_contact": "Priya Nair",
        "oncall_contact": "PayPlatform On-Call — +91-98765-11223",
        "escalation_l1": "Karthik Subramaniam",
        "escalation_l2": "CTO",
        "sla_tier": "GOLD",
        "runbook_ids": "RBK-007",
        "notes": "UPI QR payment circuit. Callback delivery managed by payments-platform team. "
                 "For ghost payment incidents call Priya Nair first.",
    },
    {
        "component_id": "CALLBACK_REDELIVERY_JOB",
        "component_type": "BATCH_JOB",
        "team_name": "Payments Platform",
        "team_email": "payments-platform@duxiq.in",
        "primary_contact": "Priya Nair",
        "oncall_contact": "PayPlatform On-Call — +91-98765-11223",
        "escalation_l1": "Karthik Subramaniam",
        "escalation_l2": "CTO",
        "sla_tier": "GOLD",
        "runbook_ids": "RBK-007",
        "notes": "Handles re-delivery of missed payment confirmation webhooks to merchant apps.",
    },
]

# ── 6. ops_runbooks ───────────────────────────────────────────────────────────
RUNBOOKS = [
    {
        "runbook_id": "RBK-007",
        "title": "UPI Ghost Payment — Callback Re-delivery Playbook",
        "applies_to": "NPCI,UPI,callback,ghost payment,debit confirmed,merchant not notified,00,QR,SQR,DQR",
        "trigger": "P1/P2 UPI callback delivery failure; merchant-unnotified payments; CALLBACK_REDELIVERY_JOB failure",
        "steps": """\
STEP 1 — CONFIRM SCOPE
  Run query_transactions(payment_channel=['SQR','DQR'], response_code='00', settlement_status='PENDING')
  Note: count of affected transactions, date window, merchant IDs.

STEP 2 — VERIFY CIRCUIT STATE
  Run get_network_status(circuit_type='NPCI'). If still DEGRADED → fix circuit first (RBK-004).
  If UP → circuit restored, proceed to Step 3.

STEP 3 — TRIGGER CALLBACK RE-DELIVERY
  SSH to payments-platform cluster:
    kubectl exec -it callback-worker-0 -- python re_deliver.py \\
      --date 2026-04-25 --channel UPI --status PENDING --code 00 \\
      --force --timeout 30s
  Expected: batch completes SUCCESS with 0 records_failed.

STEP 4 — VERIFY MERCHANT APP STATE
  For each affected merchant_id:
    Call get_merchant_360(merchant_id=...) — confirm latest transactions show SUCCESS.
    If merchant app still shows FAILED: trigger manual_settlement_credit via ops console.

STEP 5 — SETTLE STUCK RECORDS
  Run get_batch_jobs(job_type='SETTLEMENT', status='PARTIAL').
  Re-trigger DAILY_SETTLEMENT_BATCH with include_pending_callbacks=true flag.

STEP 6 — MERCHANT COMMUNICATION
  Send SMS + email to affected merchants:
    "Payment received successfully. Your app will reflect the correct status within 2 hours.
     No action needed from your side."

STEP 7 — ESCALATION
  If re-delivery fails after 2 retries → escalate to Priya Nair (PayPlatform On-Call: +91-98765-11223).
  If > 500 transactions affected → declare P1, loop in Karthik Subramaniam.

STEP 8 — VERIFY RECOVERY
  run get_alerts(active_only=True) — UPI callback alerts should clear.
  run get_batch_jobs(job_name='CALLBACK_REDELIVERY_JOB') — last run status=SUCCESS.
  run find_settlement_gaps() — UPI merchants no longer in top pending list.""",
        "last_updated": dt.date(2026, 3, 15),
        "owner_team": "Payments Platform",
    },
]

# ── 7. Extra pos_transaction_details rows — 120 ghost payments on Apr-25 ──────
def gen_upi_ghost_txns(n=120):
    rows = []
    window_start = dt.datetime(2026, 4, 25, 10, 0, 0)
    for i in range(n):
        mid, tid = pick(MERCHANTS)
        app = pick(UPI_APPS)
        channel = pick(["SQR", "DQR"])
        amt = round(rng.uniform(120, 9800), 2)
        offset = dt.timedelta(seconds=rng.randint(0, 44 * 60))
        txn_time = window_start + offset
        rrn = str(rng.randint(10**11, 10**12 - 1))
        stan = str(rng.randint(100000, 999999))
        inv = str(rng.randint(1000, 9999))
        txn_id = f"UPI{txn_time.strftime('%Y%m%d')}{rng.randint(100000,999999)}"
        rows.append({
            "terminal_id": tid,
            "merchant_id": mid,
            "card_number": f"GPAY-{rrn[-6:]}",
            "sale_amount": amt,
            "tip_amount": 0,
            "amount": amt,
            "retrieval_reference_number": rrn,
            "response_code": "00",
            "response_description": "APPROVED",
            "transaction_date": txn_time,
            "message_type_indicator": "0200",
            "transaction_type": "SALE",
            "batch_number": "9900",
            "pos_entry_mode": "QR",
            "invoice_number": inv,
            "system_trace_audit_number": stan,
            "transaction_id": txn_id,
            "ip_address": f"10.{rng.randint(1,254)}.{rng.randint(1,254)}.{rng.randint(1,254)}",
            "card_holder_name": None,
            "app_version": "3.12.1",
            "card_type": "UPI",
            "app_name": app,
            "device_serial_number": f"SND{rng.randint(100000,999999)}",
            "inserted_date_time": txn_time + dt.timedelta(seconds=2),
            "currency": "356",
            "request_date_time": txn_time,
            "response_date_time": txn_time + dt.timedelta(seconds=1),
            "merchant_category_code": "5411",
            "payment_channel": channel,
            "settlement_status": "PENDING",  # ← ghost: approved but not notified
            "host_name": "NPCI-UPI-CHN",
        })
    return rows

# ── EXECUTE ───────────────────────────────────────────────────────────────────
with engine.begin() as conn:
    # Switch events
    for ev in SWITCH_EVENTS:
        conn.execute(text("""
            INSERT INTO ops_switch_events
              (event_time, event_type, severity, switch_node, circuit, region,
               response_code, affected_txns, description, resolved_at, p_date)
            VALUES
              (:event_time, :event_type, :severity, :switch_node, :circuit, :region,
               :response_code, :affected_txns, :description, :resolved_at, :p_date)
            ON CONFLICT DO NOTHING
        """), ev)
    print(f"✓ switch_events: {len(SWITCH_EVENTS)} rows")

    # Incidents
    for inc in INCIDENTS:
        conn.execute(text("""
            INSERT INTO ops_incidents
              (ticket_id, title, description, priority, status, category,
               affected_component, terminal_id, merchant_id, response_code,
               created_at, updated_at, resolved_at, assigned_to, team,
               resolution_notes, p_date)
            VALUES
              (:ticket_id, :title, :description, :priority, :status, :category,
               :affected_component, :terminal_id, :merchant_id, :response_code,
               :created_at, :updated_at, :resolved_at, :assigned_to, :team,
               :resolution_notes, :p_date)
            ON CONFLICT DO NOTHING
        """), inc)
    print(f"✓ incidents: {len(INCIDENTS)} rows")

    # Alerts
    for al in ALERTS:
        conn.execute(text("""
            INSERT INTO ops_alerts
              (alert_name, alert_type, severity, fired_at, resolved_at, is_active,
               component, terminal_id, merchant_id, metric_name, metric_value,
               threshold_value, sla_target, sla_status, acknowledged_by,
               linked_incident, p_date)
            VALUES
              (:alert_name, :alert_type, :severity, :fired_at, :resolved_at, :is_active,
               :component, :terminal_id, :merchant_id, :metric_name, :metric_value,
               :threshold_value, :sla_target, :sla_status, :acknowledged_by,
               :linked_incident, :p_date)
        """), al)
    print(f"✓ alerts: {len(ALERTS)} rows")

    # Batch jobs
    for job in BATCH_JOBS:
        conn.execute(text("""
            INSERT INTO ops_batch_jobs
              (job_name, job_type, status, started_at, ended_at, duration_secs,
               records_input, records_processed, records_failed,
               error_code, error_message, triggered_by, retry_of, p_date)
            VALUES
              (:job_name, :job_type, :status, :started_at, :ended_at, :duration_secs,
               :records_input, :records_processed, :records_failed,
               :error_code, :error_message, :triggered_by, :retry_of, :p_date)
        """), job)
    print(f"✓ batch_jobs: {len(BATCH_JOBS)} rows")

    # Ownership — no unique constraint on component_id; delete-then-insert
    for own in OWNERSHIP:
        conn.execute(text("DELETE FROM ops_ownership_map WHERE component_id = :cid"), {"cid": own["component_id"]})
        conn.execute(text("""
            INSERT INTO ops_ownership_map
              (component_id, component_type, team_name, team_email, primary_contact,
               oncall_contact, escalation_l1, escalation_l2,
               sla_tier, runbook_ids, notes)
            VALUES
              (:component_id, :component_type, :team_name, :team_email, :primary_contact,
               :oncall_contact, :escalation_l1, :escalation_l2,
               :sla_tier, :runbook_ids, :notes)
        """), own)
    print(f"✓ ownership: {len(OWNERSHIP)} rows")

    # Runbooks
    for rb in RUNBOOKS:
        conn.execute(text("""
            INSERT INTO ops_runbooks
              (runbook_id, title, applies_to, trigger, steps, last_updated, owner_team)
            VALUES
              (:runbook_id, :title, :applies_to, :trigger, :steps, :last_updated, :owner_team)
            ON CONFLICT (runbook_id) DO UPDATE SET
              title=EXCLUDED.title, steps=EXCLUDED.steps, applies_to=EXCLUDED.applies_to
        """), rb)
    print(f"✓ runbooks: {len(RUNBOOKS)} rows")

    # Ghost payment transactions
    ghost_txns = gen_upi_ghost_txns(120)
    for txn in ghost_txns:
        conn.execute(text("""
            INSERT INTO pos_transaction_details
              (terminal_id, merchant_id, card_number, sale_amount, tip_amount, amount,
               retrieval_reference_number, response_code, response_description,
               transaction_date, message_type_indicator, transaction_type, batch_number,
               pos_entry_mode, invoice_number, system_trace_audit_number,
               transaction_id, ip_address, card_holder_name, app_version,
               card_type, app_name, device_serial_number,
               inserted_date_time, currency, request_date_time, response_date_time,
               merchant_category_code, payment_channel, settlement_status, host_name)
            VALUES
              (:terminal_id, :merchant_id, :card_number, :sale_amount, :tip_amount, :amount,
               :retrieval_reference_number, :response_code, :response_description,
               :transaction_date, :message_type_indicator, :transaction_type, :batch_number,
               :pos_entry_mode, :invoice_number, :system_trace_audit_number,
               :transaction_id, :ip_address, :card_holder_name, :app_version,
               :card_type, :app_name, :device_serial_number,
               :inserted_date_time, :currency, :request_date_time, :response_date_time,
               :merchant_category_code, :payment_channel, :settlement_status, :host_name)
        """), txn)
    print(f"✓ ghost UPI transactions: {len(ghost_txns)} rows")

# Verify
with engine.connect() as conn:
    cnt = conn.execute(text("SELECT COUNT(*) FROM pos_transaction_details WHERE settlement_status='PENDING' AND payment_channel IN ('SQR','DQR') AND response_code='00'")).scalar()
    total = conn.execute(text("SELECT SUM(sale_amount) FROM pos_transaction_details WHERE settlement_status='PENDING' AND payment_channel IN ('SQR','DQR') AND response_code='00'")).scalar()
    print(f"\n✅ Total ghost UPI payments: {cnt} transactions | ₹{total:,.2f} at risk")
    print("Run: curl http://localhost:8000/api/v1/ops/alerts to see new alerts")
