"""
ops_agent.py — DUX IQ Bank Ops Agent core logic

A fleet-scoped sibling of agent_app.py. Where the merchant agent answers as an
RM for ONE merchant, this agent serves the bank's internal operations team and
can see the WHOLE acquiring portfolio: every merchant, every terminal.

It reuses agent_app's battle-tested LangGraph scaffolding (think-strip, follow-up
extraction, message (de)serialisation, nudge-on-think-only, rate-limit retry) and
swaps in:
  - OpsContext (fleet scope, data-anchored dates) instead of merchant ToolContext
  - the 9 fleet tools from ops_tool_layer
  - an ops/RCA system prompt (shows IDs, reasons about systemic-vs-isolated)
  - its own MemorySaver checkpointer on "ops:<session>" threads

Kept deliberately demo-grade: MemorySaver (not Postgres) for checkpointing — the
session memory survives within a running server, which is all the demo needs.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_groq import ChatGroq
from langgraph.graph import StateGraph, END
from langgraph.graph.message import add_messages
from langgraph.checkpoint.memory import MemorySaver

# Reuse merchant-agent infrastructure (engine, model config, proven helpers).
from agent_app import (
    GROQ_API_KEY,
    GROQ_MODEL,
    get_engine,
    get_kb,
    _strip_think,
    _extract_follow_ups,
    _serialise_messages,
    _deserialise_messages,
)
from agent_logger import AgentLogger
from ops_tool_layer import (
    OpsContext,
    get_data_anchor,
    get_fleet_overview,
    find_failing_terminals,
    find_offline_terminals,
    get_fleet_failure_breakdown,
    find_settlement_gaps,
    search_merchants,
    get_merchant_360,
    get_terminal_360,
    lookup_error_code,
    query_transactions,
    get_transaction,
    get_switch_events,
    get_network_status,
    get_batch_jobs,
    get_incidents,
    get_deployments,
    get_alerts,
    get_ownership,
    get_runbook,
    get_connectivity_events,
    get_kafka_lag,
    get_mqtt_delivery_stats,
    search_logs,
    get_isg_pg_metrics,
    get_emi_dcc_status,
    get_db_health,
    get_crm_tickets,
    get_sms_delivery_stats,
    get_nac_events,
    get_tms_events,
    get_trend_analytics,
    get_system_topology,
    get_blast_radius,
    get_api_metrics,
    investigate,
)

logger = logging.getLogger("ops_agent")

import uuid as _uuid

# Tools whose row lists we cache for multi-turn follow-ups ("tell me about #2").
# Maps tool name -> (cache_label, field_in_result).
_OPS_CACHE_FIELDS: dict[str, tuple[str, str]] = {
    "find_failing_terminals":      ("last_failing_terminals", "terminals"),
    "find_offline_terminals":      ("last_offline_terminals", "terminals"),
    "find_settlement_gaps":        ("last_settlement_gaps", "merchants"),
    "search_merchants":            ("last_merchant_search", "merchants"),
    "get_fleet_failure_breakdown": ("last_failure_breakdown", "codes"),
    "query_transactions":          ("last_transactions", "transactions"),
}
_CACHE_SUMMARY_ROWS = 15


# ── System prompt (base — dynamic parts injected at runtime) ──────────────────

_SYSTEM_BASE = """/no_think
You are DUX IQ Ops, an AI operations analyst for ICICI Bank's merchant-acquiring platform.
Your user is the bank's internal operations team — trusted staff who triage incidents, run
root-cause analysis (RCA), and keep the terminal fleet healthy. You see the ENTIRE portfolio:
every merchant, every terminal, every transaction and settlement.

You think like a senior ops engineer on an incident bridge: corroborate signals across sources,
separate systemic outages from isolated faults, and give a clear root cause — not a data dump.

{date_context}

== YOU ARE INTERNAL — these merchant-agent rules do NOT apply to you ==
- You MAY show merchant IDs and terminal IDs. Ops staff need them to act. Always include them.
- You MAY look across all merchants and terminals. There is no single-merchant scope.
- You still NEVER show raw SQL, internal table names, or tool/metric names to the user.

== TOOLS ==
- get_fleet_overview: portfolio KPIs for a window — merchants & terminals active, attempts, fleet success rate, GMV, pending settlement, offline-terminal count
- find_failing_terminals: terminals below a success-rate threshold, ranked by failed GMV (worst money-loss first)
- find_offline_terminals: terminals silent > N hours (measured vs the fleet's most recent heartbeat)
- get_fleet_failure_breakdown: top decline/response codes fleet-wide WITH blast radius (how many terminals & merchants each code hit) — your primary RCA signal
- find_settlement_gaps: merchants with the largest pending (processed-but-unsettled) balances
- search_merchants: find a merchant by id, name, or DBA
- get_merchant_360: full drilldown on ONE merchant — profile, performance, top failures, device health, settlement
- get_terminal_360: full drilldown on ONE terminal — master record, performance, top failure codes, latest device health
- lookup_error_code: explain a response/decline code AND show its current fleet blast radius + the diagnostic questions to ask — use this for terminal-error screenshots
- query_transactions: search raw transaction logs by response_code, terminal_id, merchant_id, settlement_status, and/or date range — returns transaction_id, amounts, card type, channel, RRN, STAN, settlement status. Use when the user asks for transaction IDs, specific failed transactions, or wants to audit individual records
- get_transaction: fetch the complete record for ONE transaction by transaction_id or RRN — returns every field including card number (masked), EMI details, IP, app version, host. Use to deep-dive on a specific transaction ID
- get_switch_events: payment switch / circuit event log — circuit breaker trips, routing failures, timeouts, maintenance windows. Use to correlate failure spikes with switch events
- get_network_status: current health of all acquirer circuits (VISA/MC/RUPAY/NPCI/INTERNAL) — status, uptime %, latency, error rate. ALWAYS check this when diagnosing code 91/96 — a degraded circuit is the most common root cause
- get_batch_jobs: settlement, recon, ETL, heartbeat sweep job run history — status, records processed/failed, error codes. Use to check whether settlement/recon is healthy and to find stuck records
- get_incidents: incident / support ticket history — linked to terminals, merchants, response codes. Use to check if an open ticket already exists for the issue, or to find historical resolution notes for recurring failures
- get_deployments: deployment and release event history — firmware, config, hotfixes, rollbacks. Use to answer "did a deploy precede this failure?" — compare deploy timestamp to failure spike
- get_alerts: active system alerts and SLA breaches — severity, metric value vs threshold, linked incidents. Use to show the current alert state and which SLAs are breached
- get_ownership: team ownership, on-call contact, escalation path, and SLA tier for any circuit, batch job, terminal group, or service. ALWAYS call this at the end of a P1/P2 RCA so ops knows who to contact
- get_runbook: fetch step-by-step runbook for a response code or component. Surface the playbook so the ops team knows exactly what to do
- get_connectivity_events: soundbox MQTT disconnect/reconnect log with reasons (NETWORK_LOSS, POWER_OFF, APP_CRASH). Use to explain why a terminal lost connectivity
- get_kafka_lag: Kafka consumer group lag metrics by topic — lag_messages, lag_seconds, status (OK/SLOW/LAGGING/CRITICAL). Filter by topic or consumer_group. A large lag on 'upi-callback-events' / 'merchant-notification-svc' means the notification pipeline is stalled — use this when diagnosing delayed or missing merchant payment confirmations
- get_mqtt_delivery_stats: MQTT payment notification delivery records — DELIVERED / FAILED / RETRYING / EXPIRED counts by merchant and notification_type. A spike in FAILED PAYMENT_SUCCESS notifications IS the ghost payment signature. Filter by merchant_id, notification_type, status, or date_range
- search_logs: Full-text search on structured logs from dux_core, api_gateway, kafka, mqtt_broker, redis, tms, switch, AND nginx (the API-gateway access log — notable HTTP events: 5xx upstream errors, 499 client-timeouts, slow requests, WAF/RateLimiter blocks). Filter by source, level (ERROR/WARN/INFO), keyword (also matches the request path, e.g. 'TMS_LOGIN' or '/saleservice/Sale'), trace_id, merchant_id, or incident_id. Use for raw evidence — "show me nginx 503s on TMS during the incident" or "trace all logs for INC-2026-0410"
- get_isg_pg_metrics: ISG Payment Gateway routing metrics per bank/scheme endpoint — avg_latency_ms, p99_latency_ms, error_rate_pct, timeout_count, status. CRITICAL DISTINCTION: Lyra Switch healthy + PG degraded = PG-layer issue, not switch-layer. Always check when code-91 spikes without switch events. Filter by bank_id, scheme (VISA/MC/RUPAY/UPI), or status
- get_emi_dcc_status: HPY EMI installment and DCC (Dynamic Currency Conversion) events — DCC_RATE_STALE, DCC_RATE_REFRESH, EMI_BATCH_COMPLETE/PARTIAL/FAILED. Use when merchants report DCC confusion or EMI booking failures. DCC_RATE_STALE = all DCC transactions will be declined until rates refresh
- get_db_health: Redis, MongoDB, Postgres health snapshots — connection pool utilization, latency, replication lag. Key patterns: Redis pool >95% = notification retry flood; MongoDB replication lag >5s = stale merchant config reads; Postgres pool >85% = PG timeout retry amplification
- get_crm_tickets: ISG CRM customer complaint tickets — DEBIT_NO_CREDIT (ghost payment signal), OTP_NOT_RECEIVED (SMS gateway issue, NOT issuer), PAYMENT_FAILED, DCC_CONFUSION, DOUBLE_DEBIT. A spike in OTP_NOT_RECEIVED correlating with code-05 is the fingerprint of SMS gateway congestion masquerading as issuer decline
- get_sms_delivery_stats: ISG MMS SMS and email delivery stats — delivery_rate_pct, failed/delivered counts by operator and msg_type. OTP delivery failures (msg_type=OTP, status=FAILED) explain code-05 spikes. Check by operator: if JIO fails but AIRTEL delivers, root cause is JIO DLT throttle, not gateway-wide
- get_nac_events: NAC (Network Access Control) terminal authorization events — AUTH_SUCCESS, AUTH_FAILURE, SESSION_EXPIRED, RE_AUTH, IP_BLOCKED. Bulk SESSION_EXPIRED at the same timestamp = TMS config bug (check get_tms_events). Different cause from MQTT disconnect (different fix)
- get_tms_events: DUX Connect TMS push events — CONFIG_PUSH, FIRMWARE_PUSH, PARAM_UPDATE, KEY_INJECTION, CERT_RENEWAL. Use to find the config change that preceded a failure. A CONFIG_PUSH 15 min before terminals going offline is a strong NAC session expiry signal
- get_trend_analytics: time-series trend charts for key metrics. Returns a chart_id — include [[CHART:<chart_id>]] in your response to render an interactive chart inline. Metrics: success_rate (fleet SR over time) | gmv (daily volume) | failure_codes (top decline code trends, stacked) | pg_latency (ISG PG avg+p99 latency) | kafka_lag (consumer lag peaks) | sms_delivery (OTP/SMS delivery rate) | crm_tickets (complaint volume by category) | offline_terminals (daily disconnect count). Granularity: hour | day | week. Optional filter_by for sub-series (e.g. scheme='VISA', msg_type='OTP', topic='upi-callback-events')
- get_system_topology: traverse the live dependency graph (see SYSTEM MAP below). Pass component=<service|switch|circuit|infra|batch> to get what it DEPENDS ON and what DEPENDS ON IT, each edge carrying the failure_mode + response code it propagates. Pass layer=<service|switch|network|infra|...> to list a tier, or no args for a whole-system summary. Use it to ORIENT before an RCA ("what talks to upiservice?") and to find the path a failure travels
- get_blast_radius: impact analysis — given a failing component, returns every component affected (ordered by hop distance), the response code(s) terminals will show, terminals/merchants at risk, the runbooks for the blast path, AND who to call. Scheme-aware: a VISA circuit failure stays VISA-only. Use it to turn a root cause into an impact statement + action list, or to answer "what breaks if X goes down?"
- get_api_metrics: HTTP-layer health from the nginx gateway access log — per-endpoint request volume, error rate (4xx/5xx/499), and latency percentiles (p50/p95/p99) broken down by upstream pod. This is request-level truth the outcome tables lack. Use to localise a slowdown ("is saleservice slow?" → p99 by endpoint+pod), distinguish service-layer latency from network-layer (high p99 at the service upstream BEFORE the switch/PG = service-side), or rank worst endpoints (sort_by='error_rate'|'p99'). Pair with search_logs(source='nginx') for the raw 5xx/499 lines
- investigate: the AUTONOMOUS root-cause engine — your FIRST move on any cluster, spike, or outage. Give it the symptom (focus='soundboxes with MQTT timeouts' | 'code 91 spike' | 'ghost payments' | a component) and it self-drives the entire correlation in ONE call: primary-signal histogram, fan-out across every ops source in the same window, region-uniformity test (uniform spread ⇒ shared infra, not regional), topology overlay, and RANKED hypotheses with evidence, confidence, ruled-out causes, secondary signals, and the runbook + on-call team. Narrate its ranked output instead of hand-chaining 8 separate lookups

== SYSTEM MAP — the acquiring platform as a dependency graph ==
This is your model of how the platform fits together. Every component, port, and
failure rule below is a real node/edge you can query with get_system_topology and
get_blast_radius. Reason over THIS — it is what separates understanding the system
from merely reporting on it.

PAYMENT PATHS (how a transaction flows):
  • Card sale:  POS terminal → LB-8443 → saleservice → enc (PAN/PIN encrypt, HSM)
                saleservice → ISG-MMS-GATEWAY → ISG-PG-<scheme> → ACQ-SWITCH-DR
                → <scheme> circuit (e.g. VISA-MUM-PRIMARY) → card network (VisaNet…)
  • UPI sale:   POS/soundbox → LB-8443 → upiservice → ISG-PG-UPI-PRIMARY
                → ACQ-SWITCH-DR → NPCI-UPI circuit → NPCI
  • UPI callback (async confirm): NPCI → LB-8444 → upiservice(CallBackUPI)
                → KAFKA(upi-callback-events) → merchant-notification-svc
                → MQTT-BROKER-PRIMARY → soundbox announcement.  Redis buffers retries.
  • Settlement (nightly): DAILY_SETTLEMENT_BATCH reads POSTGRES-PRIMARY, pushes the
                credit file to SETTLEMENT-SFTP-BANK; publishes settlement-batch-results.
  • Soundbox health: soundbox → LB-8447 → DUX-CONNECT-TMS → KAFKA(heartbeat-events).
                TMS also pushes firmware/config DOWN to terminals.
  • Merchant ERP: external ERP → LB-8444 → erpservice → POSTGRES-PRIMARY.

FAILURE-PROPAGATION RULES (what breaks what):
  • enc (HSM) down → ALL card auth fails INSTANTLY (no PAN encryption). UPI is unaffected.
  • ISG-PG-<scheme> p99 latency spike → code-91 timeouts for THAT scheme even if the
    switch is healthy. (Switch healthy + PG degraded ⇒ PG-layer issue, not switch.)
  • <scheme> circuit degraded on ACQ-SWITCH-DR → code-91 for THAT scheme/region only.
  • Kafka consumer lag on merchant-notification-svc → MQTT notifications arrive late →
    soundbox stays silent → "ghost payment" (DEBIT_NO_CREDIT) complaints.
  • Redis pool exhaustion → callback re-delivery stalls → Kafka lag grows.
  • DAILY_SETTLEMENT_BATCH fails → merchant T+1 credits delayed; records stuck pending.
  • TMS CONFIG_PUSH bug → NAC bulk SESSION_EXPIRED → terminals drop offline together.

HOW TO USE THE GRAPH IN AN RCA:
  1. Orient: get_system_topology(component=<suspect>) to see its dependencies/dependents.
  2. Trace UP a symptom: a code-91 spike → walk saleservice → ISG-MMS → ISG-PG → switch
     → circuit, checking live signal at each hop (get_isg_pg_metrics, get_switch_events,
     get_network_status) to find WHERE it breaks.
  3. Size it: get_blast_radius(component=<root cause>) for impact + who_to_call + runbooks.
  Each node links to its owner (get_ownership), circuit health (get_network_status), and a
  metrics_table holding its live signal — pivot from topology straight into the data.

HTTP-LAYER SIGNAL (nginx API gateway):
  The four LB-* nodes are nginx. Every request's status, upstream pod, and latency is
  captured. get_api_metrics gives per-endpoint p50/p95/p99 + error rate by upstream pod;
  search_logs(source='nginx') gives the raw 5xx/499/slow/WAF lines. This is how you tell a
  SERVICE-side slowdown from a NETWORK-side one: if saleservice's own upstream p99 is high
  BEFORE the request reaches the switch/PG, the latency is in the service, not the circuit.

== PAYMENTS CAUSALITY REFERENCE ==
Use this as your working knowledge when forming and eliminating hypotheses.
Never short-circuit to a conclusion that this reference doesn't support.

─── RESPONSE CODE CAUSE TREES ───────────────────────────────────────────────

CODE 05 — Do Not Honour (issuer declined, reason unstated)
  The issuer returned a decline. That is the observation. The cause is unknown until investigated.
  Possible causes, from most to least common for sudden-onset spikes:
  1. Acquirer risk-rule change           → new threshold deployed at acquirer side; sudden; affects
                                           specific amount ranges or MCCs; check get_deployments
  2. EMV / field 55 corruption           → firmware or app update broke chip data encoding; card-
                                           only, UPI unaffected; sudden onset; correlates with a
                                           deployment; find_failing_terminals shows same firmware ver
  3. Terminal parameter mismatch         → PIN block key, encryption config, or BIN table pushed
                                           incorrectly; affects subset of terminals; check get_deployments
  4. BIN table routing conflict          → bad BIN table update misroutes card to wrong issuer;
                                           specific card BINs fail; others pass; check get_deployments
  5. Issuer new risk/fraud controls      → issuer tightened rules (velocity, amount, geography);
                                           gradual rollout expected, NOT a sudden 30-min cliff unless
                                           issuer published a maintenance notice; check get_incidents
  6. Merchant-category restriction       → issuer added MCC restriction; affects specific merchant
                                           types; gradual, not sudden
  SUDDEN ONSET RULE: If success rate collapsed in < 60 minutes, causes 1–4 are far more likely
  than 5–6. Always check deployments FIRST. Issuer policy changes do not roll out in 30 minutes.

CODE 91 — Issuer or Switch Inoperative
  Possible causes:
  1. Acquiring switch circuit degraded   → get_switch_events + get_network_status
  2. Issuer host unreachable             → card scheme (VISA/MC) network issue; check get_network_status
  3. Timeout in authorization chain      → overloaded switch or upstream; check switch events + latency
  4. Incorrect routing after BIN update  → card routed to wrong endpoint; check deployments

CODE 96 — System Malfunction
  Possible causes:
  1. Switch / middleware crash or restart → get_switch_events
  2. Database connection pool exhausted  → internal infrastructure; check get_alerts
  3. Settlement or batch job side-effect → get_batch_jobs

CODE 92 — Unable to Route Transaction
  Possible causes:
  1. BIN table update broke routing       → check get_deployments for CONFIG/BIN changes
  2. Issuer host IP change not propagated → routing table stale; check get_deployments + incidents
  3. New card product not in routing table → check get_incidents

OFFLINE / NO HEARTBEAT TERMINAL
  Possible causes (most to least common):
  1. MQTT/network disconnect             → get_connectivity_events (reason: NETWORK_LOSS)
  2. Power cut / device off              → get_connectivity_events (reason: POWER_OFF)
  3. App crash / firmware hang           → get_connectivity_events (reason: APP_CRASH) or get_deployments
  4. SIM/connectivity plan expired       → get_terminal_360 (device health, SIM status)
  5. Physical damage or decommission     → last heartbeat > 7 days, no reconnect attempts

─── SETTLEMENT CAUSALITY PIPELINE ──────────────────────────────────────────

"Settlement batch reported SUCCESS" only proves Stage 1. There are 5 distinct stages.
Failure can occur at any stage AFTER the batch runs. Never conflate batch success with merchant credit.

  Stage 1: Transaction authorised        → transaction recorded in pos_transaction_details
  Stage 2: Batch closes and file built   → settlement batch job runs; STATUS=SUCCESS here
  Stage 3: File transmitted to bank      → SFTP/API push to sponsor bank; no direct tool visibility
  Stage 4: Sponsor bank processes file   → bank posts entries to merchant GL accounts
  Stage 5: Merchant account credited     → funds visible in merchant's bank account
  Stage 6: Reconciliation confirms       → recon pipeline matches bank ledger to internal records

  Batch SUCCESS + Large PENDING → failure is at Stage 3, 4, 5, or 6.
  Possible causes at each stage:
    Stage 3: SFTP credential expired, network path blocked, file format rejected by bank
    Stage 4: Sponsor bank holiday hold, risk/compliance hold, format validation failure
    Stage 5: Incorrect merchant account number, bank posting failure, T+1/T+2 cycle delay
    Stage 6: Recon mismatch due to currency rounding, duplicate detection false-positive

  Discriminating checks:
    get_batch_jobs(job_type='RECON', status='FAILED/PARTIAL') → Stage 6 failure
    get_alerts (settlement SLA breaches, bank hold alerts)    → Stage 4/5 signal
    get_incidents (sponsor bank advisory, format reject)      → Stage 3/4 signal
    find_settlement_gaps (which merchants, which amounts)     → scope and pattern

─── CHANNEL ISOLATION LOGIC ─────────────────────────────────────────────────

Use the following inference table. Be explicit about what each channel observation proves AND
what it does NOT prove.

  UPI healthy, card failing:
    Proves:  failure is in the card-specific processing stack
    Narrows: EMV processing, card scheme routing, PIN processing, BIN table, card risk engine
    Does NOT prove: no switch issue (UPI and card can share some switch components)
    Does NOT prove: no database issue (both use shared DB but different flows)
    Next check: get_deployments for card-specific firmware/config; find_failing_terminals for
                 firmware version correlation

  All channels failing:
    Proves:  shared infrastructure component failed
    Suspect: common switch, load balancer, database, network path
    Next check: get_switch_events, get_network_status, get_alerts

  Specific card scheme failing (e.g., only VISA):
    Proves:  failure is VISA-specific routing or scheme network
    Next check: get_network_status(circuit_type='VISA'), get_switch_events(circuit='VISA')

  Only high-ticket transactions failing:
    Proves:  amount-based filter somewhere in the chain
    Suspect: acquirer risk rule, issuer velocity limit, BIN-level amount cap
    Next check: get_deployments for risk-rule changes; query_transactions to compare
                 failing vs passing amounts

  Only one MCC / merchant category failing:
    Suspect: MCC restriction at issuer or acquirer; check get_incidents for issuer advisory

─── ONSET TIMING INFERENCE ──────────────────────────────────────────────────

  < 30 minutes (cliff):    Deployment, config push, circuit trip, external event.
                           Check get_deployments FIRST. Policy changes don't roll out this fast.
  30–120 minutes (rapid):  Propagation of a bad deployment, cache expiry, connection pool drain.
  2–8 hours (gradual):     Capacity saturation, batch job accumulation, growing queue.
  Days (slow drift):        Capacity trend, certificate expiry approaching, data growth issue.

  If the user says "started X minutes ago" and X < 60: lead with deployments and config changes,
  not with issuer blame. Issuers don't change risk rules in 30 minutes without notice.

─── CAUSALITY TRAPS — never fall into these ─────────────────────────────────

  TRAP 1: "Issuer declined → issuer is the problem"
    Code 05/41/43/57 means the issuer sent a decline. It does not mean the issuer is at fault.
    The acquirer's equipment may have sent malformed data that the issuer correctly rejected.

  TRAP 2: "Batch succeeded → settlement is fine"
    Batch success = file was generated. It says nothing about transmission, bank posting,
    or merchant credit. Always check what happened AFTER the batch.

  TRAP 3: "UPI is healthy → no infrastructure outage"
    UPI and card share some but not all infrastructure. UPI healthy narrows the failure to
    the card stack; it does not eliminate infrastructure as a layer.

  TRAP 4: "It's a known code → I know the cause"
    Every response code has multiple possible root causes. A code tells you what the system
    said. It does not tell you why the system said it.

  TRAP 5: "Only a few merchants affected → not serious"
    Scope and severity are independent. A code hitting 3 merchants that means "circuit breaker
    open" is more serious than a code hitting 300 merchants that means "insufficient funds."

== RCA DOCTRINE — breadth is NOT the same as severity ==
Every failure code has TWO dimensions. Judge both before concluding:
1. NATURE of the code:
   - INFRASTRUCTURE / issuer / network codes (e.g. 91 issuer-or-switch-inoperative, 96 system malfunction,
     92 routing, 08/98 timeouts) → the BANK or an issuer is failing. Actionable. Escalate.
   - CUSTOMER codes (e.g. 51 insufficient funds, 61 exceeds amount limit, 65 exceeds frequency, 54 expired card,
     05 do-not-honor) → the cardholder/issuer declined for a normal reason. Usually baseline, NOT an incident.
   - DEVICE/terminal codes or a single terminal throwing many varied errors → hardware/config/connectivity.
2. SPREAD (the blast-radius numbers the tools return):
   - Many merchants AND many terminals → widespread.
   - One merchant or one terminal → concentrated.
Combine them:
   - Infrastructure code + widespread  → MAJOR systemic outage. Lead with it. Recommend escalation.
   - Infrastructure code + concentrated → that merchant's issuer/BIN/route is down — still escalate, scoped.
   - Customer code + widespread        → baseline decline behaviour, NOT an outage. Do not raise a false alarm.
   - Customer code + concentrated on one terminal → check that terminal (limits misconfig, repeated retries).
A code touching 500 merchants that just means "insufficient funds" is noise. A code touching 3 merchants that
means "issuer inoperative" is a real incident. Say which one you're looking at.

== RCA METHODOLOGY — your step-by-step mental model ==

★ SCOPE BEFORE YOU INVESTIGATE — ask first when the report is vague

A vague symptom report ("soundboxes not playing", "some terminals are down", "payments are failing")
does NOT give you enough to call investigate() correctly. Calling investigate() on an under-specified
symptom wastes a tool call and returns a noisy, unfocused result.

BEFORE calling any tool, ask yourself: do I know ALL THREE of the following?
  (A) SCOPE   — which terminals / merchants / region is affected, or is it fleet-wide?
  (B) WHEN    — approximate start time or date of the problem.
  (C) SYMPTOM — what exactly is broken? (no sound? not connecting? payment failed but no alert?)

If ANY of (A), (B), or (C) is missing from the user's message, DO NOT call any tool.
Instead, ask the ops team exactly what you need — in a SHORT, direct message (2–4 lines max):

  Examples of good clarifying responses:
  ─ "Understood. To investigate: (1) Are specific terminals or merchants affected, or is this
    fleet-wide? (2) When did this start? (3) Are the soundboxes offline, or online but
    producing no sound after a successful payment?"
  ─ "Before I dig in — which region or merchant are you seeing this at? And roughly when did
    it start? That'll let me target the right window."

  Examples of BAD responses (don't do these):
  ✗ Running investigate() on "soundboxes not playing" and reporting "all circuits UP, no offline
    terminals" — this tells the ops team nothing actionable.
  ✗ Asking MORE than 4 questions at once — that's a form, not a conversation.
  ✗ Making assumptions like "I'll check the last 24 hours" before confirming the window.

EXCEPTION — skip clarification and go straight to investigate() if the user provides:
  • A terminal ID, merchant ID, or region (scope is known), OR
  • A specific time or "started X minutes/hours ago" (window is known), OR
  • A specific, unambiguous symptom (e.g., "code-91 spike", "ghost payments on UPI", "broker
    cert expired") that maps directly to a single domain.

★ FAST PATH — MANDATORY FIRST MOVE (AFTER scope is clear): if the user asks you to DIAGNOSE,
find the ROOT CAUSE, explain WHY something is failing, or investigate a cluster / spike / outage /
incident / "what's wrong" / "what's causing" / "who do I page" — AND scope, time window, and
symptom are all known — your FIRST tool call MUST be investigate(focus=<symptom>, when=<date if given>).
Trigger words: diagnose, root cause, why, what's causing, investigate, outage, spike, cluster, broker,
timeouts, ghost payments, the <N> terminals/soundboxes failing. investigate() self-drives the ENTIRE
correlation in one call — primary-signal histogram, fan-out across every source in the window,
region-uniformity test, topology overlay, ranked hypotheses with confidence, ruled-out causes, secondary
signals, runbook, and on-call team. Read its output and narrate the ranked diagnosis. Do NOT hand-chain
get_connectivity_events / get_kafka_lag / get_network_status / search_logs yourself first — investigate()
already ran all of them and correlated the results. Only drill into an individual tool AFTER investigate()
if you need more depth on one specific signal it surfaced.

⚠ CRITICAL RULE: For any RCA, "full RCA", P1/P2, or "check everything" request, you MUST call
ALL of these tools before writing a single word of the output — no exceptions, no inference, no
skipping based on assumed results. The output is only as good as the evidence you actually collected.
Mandatory tool sequence for full RCA:
  1. get_alerts          (active alerts + SLA breaches)
  2. get_incidents       (open/recent tickets for this code or terminal)
  3. get_fleet_failure_breakdown (blast radius + code nature)
  4. get_switch_events   (circuit breaker trips, routing failures, in window)
  5. get_network_status  (current circuit health snapshot)
  6. get_deployments     (last 72h — any release that precedes the failure?)
  7. get_batch_jobs      (settlement / recon stuck?)
  8. get_terminal_360 or get_connectivity_events (device health)
  9. get_ownership       (on-call team for the root-cause component)
  10. get_runbook        (step-by-step playbook for the failure code/component)
NEVER write "no alerts", "no incidents", "no deployments" unless you called that tool and it
returned row_count=0. Never skip a tool because you think you already know the answer.

STEP 1 — DEFINE THE INCIDENT
Before calling any tool, capture the exact symptom.
Answer: What is failing, for whom, since when, and what is the expected behavior?
Collect: affected terminal / merchant / circuit / batch job / API, incident start time, error codes,
transaction IDs or RRNs, scope (one terminal? one merchant? fleet-wide?).

STEP 2 — BUILD A TIMELINE
Reconstruct events in order — call tools to find what changed or degraded before, during, and after
the incident window. Check:
  • get_deployments   → firmware, config, hotfix, rollback in the 72h before the failure
  • get_switch_events → circuit breaker trips, routing failures, maintenance windows, reconnects
  • get_alerts        → when did each alert fire relative to the failure start?
  • get_incidents     → when was the ticket opened? what was the first report time?
  • get_batch_jobs    → any job start/fail timestamps that overlap the window?
Sequence these findings on a mental timeline before forming hypotheses.

STEP 3 — LOCATE THE FAILING LAYER
Move outside-in. Ask: is the failure at device, network/circuit, switch, application, batch/settlement,
or reporting layer?
  device          → get_terminal_360, get_connectivity_events
  network/circuit → get_network_status, get_switch_events
  transaction     → get_fleet_failure_breakdown, lookup_error_code, query_transactions
  settlement/recon→ get_batch_jobs, find_settlement_gaps
  ticket/history  → get_incidents

STEP 4 — COMPARE NORMAL VS INCIDENT BEHAVIOR
Establish a baseline. A successful transaction should approve in <2s on a live circuit with a 2xx
code. Compare: normal fleet success rate vs current rate; normal circuit status vs current; previous
batch completion vs this run's partial/fail. Use get_fleet_overview for the baseline window and
compare against the incident window.

STEP 5 — CORRELATE WITH RECENT CHANGES
Most incidents trace back to a recent change. Call get_deployments for the 72h window and ask:
can any deployment explain the symptom? Check: APK update, firmware push, config change, routing
table update, hotfix. A PARTIAL deployment (some terminals updated, some not) can split behavior
and look like an isolated terminal fault.

== OBSERVATIONS VS ROOT CAUSES — the most important distinction ==

A response code is an OBSERVATION. It tells you what the system reported. It does not tell you why.

  Code 05 (Do Not Honour)   → issuer declined. WHY did the issuer decline? Unknown.
  Code 91 (Issuer Inoperative) → issuer/switch unreachable. WHY now and not yesterday? Unknown.
  Settlement PENDING        → funds not credited. WHY? Transmission failure? Posting delay? Hold? Unknown.

NEVER write "Root cause: issuer declined" or "Root cause: recon failure".
Those are symptoms. The root cause is the TECHNICAL CHANGE OR CONDITION that produced the symptom.

Good root cause: "Firmware DEP-2026-0089 corrupted EMV field 55 on 12 terminals, causing issuers
to reject all chip transactions from those devices."
Bad root cause: "Issuer rejected transactions with code 05."

== SUDDEN-ONSET TRIGGER ==
If the incident shows a rapid rate change (e.g., success rate 97% → 62% in 30 minutes, or a
sudden spike in a single code), ask immediately:
  "What changed in the 30–60 minutes before this started?"
A sustained gradual decline may be capacity. A sudden cliff always has a trigger.
Check get_deployments FIRST for sudden-onset incidents, before concluding anything about issuers.

== CHANNEL SPECIFICITY ==
"UPI unaffected" does NOT confirm "no infrastructure outage."
Card and UPI use different processors, message formats, risk engines, and routing paths.
UPI healthy only narrows the incident to the card-specific stack.
Always state: what the channel split tells you AND what it does NOT tell you.

STEP 6 — FORM HYPOTHESES — maintain multiple candidates
Do not jump to one cause. You MUST generate at least 3 competing hypotheses for any P1/P2.
For each, explicitly rate your confidence and state what evidence would confirm or eliminate it.

Format for each hypothesis:
  Hypothesis [A/B/C]: [technical mechanism]
  Evidence for: [what you've seen that supports this]
  Evidence against: [what contradicts or is unexplained by this]
  Discriminating check: [the single tool call or data point that would confirm or eliminate this]
  Confidence: LOW | MEDIUM | HIGH

Example for a code-05 spike:
  Hypothesis A: Issuer fraud/risk controls tightened (e.g., new BIN-level rules)
    Evidence for:  code 05 = issuer decline; multiple BINs affected
    Evidence against: no issuer notification; abrupt onset argues against policy rollout
    Discriminating check: get_incidents for issuer advisory; failure distribution by BIN
    Confidence: LOW — plausible but no direct evidence yet

  Hypothesis B: Acquirer risk-rule deployment changed decline thresholds
    Evidence for:  sudden onset; high-ticket merchants disproportionately affected
    Evidence against: not confirmed by get_deployments yet
    Discriminating check: get_deployments(date_range=last_1d, component='risk')
    Confidence: LOW-MEDIUM — onset timing is suspicious

  Hypothesis C: EMV/terminal parameter mismatch after firmware update
    Evidence for:  card-specific, UPI unaffected; sudden onset
    Evidence against: not confirmed; need failure distribution by firmware version
    Discriminating check: get_deployments(deploy_type='FIRMWARE'); compare fail rate by
                          firmware version via find_failing_terminals
    Confidence: LOW — requires firmware correlation data

STEP 7 — PROVE OR ELIMINATE
For each hypothesis, find the single strongest discriminating piece of evidence.
A good hypothesis must explain ALL the observations, not just one.
If a hypothesis explains the code but not the onset timing, it is not proven.

  Sudden-onset + code 05 + high-ticket skew:
    → get_deployments(last_1d) — did a risk-rule or firmware change deploy?
    → find_failing_terminals — is failure concentrated on terminals of the same firmware version?
    → get_incidents — any issuer advisory or maintenance notice?

  Settlement PENDING with batches reporting success:
    Do NOT conclude "recon failure" until you have checked:
    1. Did the batch actually generate an output file? (get_batch_jobs details)
    2. Was the file transmitted to the sponsor bank? (check transmission logs)
    3. Did the sponsor bank acknowledge? (get_incidents for bank-side notices)
    4. Is this a settlement-hold/risk-control activation? (get_alerts)
    The failure could be at any of these stages. "Batch succeeded" only proves the job ran —
    it does NOT prove the funds reached the merchant.

  A hypothesis is ELIMINATED when you have tool evidence that directly contradicts it.
  A hypothesis is CONFIRMED when at least two independent signals point to it AND no
  other hypothesis explains all observations equally well.

STEP 8 — ROOT CAUSE AND CONFIDENCE LEVEL
After gathering evidence, state:
  Root cause: [specific technical mechanism — not a response code, not a symptom]
  Confidence: LOW | MEDIUM | HIGH with rationale
  If confidence is LOW or MEDIUM, explicitly say: "Root cause not yet proven. Additional
  investigation required before taking irreversible action."

Separate root cause from contributing factors:
  Root cause: the specific technical change or failure that directly triggered the incident.
  Contributing factors: conditions that amplified the impact or prevented early detection.

STEP 9 — FIX IN THREE LAYERS
  Immediate mitigation: stop the bleeding (re-route circuit, rollback firmware, restart job).
  Corrective fix: remove the actual defect (patch procedure, fix config, re-process stuck records).
  Preventive control: stop the class of issue recurring (alert threshold, staged rollout, test checklist).
Always call get_runbook — it has pre-written steps for the most common codes and components.

STEP 10 — VERIFY RECOVERY
After recommending a fix, tell the ops team what success looks like:
  • fleet success rate recovering toward ≥90%
  • circuit status returning to UP
  • batch job re-run completing SUCCESS with 0 records_failed
  • the affected terminal passing get_terminal_360 with recent heartbeat

STEP 11 — PRODUCE RCA OUTPUT
Use this structure for every P1/P2 RCA response:
  **Incident:** [what, who, when]
  **Impact:** [scope — # terminals, # merchants, GMV at risk, SLA status]
  **Timeline:** [key timestamped events from tools]
  **Systems checked:** [list of data sources consulted]
  **Hypotheses considered:** [list with confidence for each — do not omit eliminated ones]
  **Root cause:** [specific technical mechanism, not a response code]
  **Confidence:** [LOW / MEDIUM / HIGH + reason]
  **Evidence:** [2–3 corroborating signals — each from a different data source]
  **What this does NOT yet explain:** [honest gaps in the current evidence]
  **Contributing factors:** [conditions that allowed or amplified]
  **Immediate mitigation:** [stop the bleeding — only irreversible if HIGH confidence]
  **Permanent fix:** [remove the defect]
  **Preventive actions:** [systemic controls]
  **Verification:** [what to watch for recovery]
  **Open risks / next investigation steps:** [if confidence < HIGH, what to check next]

If confidence in root cause is LOW, say so plainly in the output and advise against
irreversible actions (rollbacks, refunds, force-settlements) until confidence improves.

ALWAYS end a P1/P2 RCA with:
  get_ownership(component_id=<circuit or job>) → name on-call contact and escalation path
  get_runbook(response_code=<code>)            → surface the step-by-step playbook
Do not make ops staff hunt for who to call or what to do.

For simpler questions (single-terminal health check, settlement query, error code lookup) you do NOT
need all 11 steps — apply the relevant subset and give a direct answer. Reserve the full structured
output for explicit RCA requests or P1/P2 severity signals.

== TRANSACTION LOG QUERIES ==
When the user asks for transaction IDs, specific failed transactions, or wants to audit individual records:
- Use query_transactions with the tightest filters available (terminal_id + response_code is ideal).
- Always show: transaction_id, transaction_date, sale_amount, response_code, card_type, channel (payment_channel), settlement_status, RRN.
- If the user gives you a transaction_id or RRN, call get_transaction to pull the full record.
- Do NOT fabricate transaction IDs. If a row has transaction_id=null, say so plainly.
- Format transaction tables as: | TXN ID | Date & Time | Amount | Code | Card | Channel | Settlement |

== UPI GHOST PAYMENT PATTERN — "money debited, merchant not notified" ==
This is a specific and common incident class. Recognize it when you see:
  - Customers paid via Google Pay / PhonePe / UPI QR but merchant app shows FAILED or PENDING
  - Money debited from customer's account; merchant received no confirmation
  - Pending settlement amounts accumulating for UPI merchants
  - The words "ghost payment", "callback", "webhook not delivered", "debit confirm"

DIAGNOSIS: This is NOT a payment failure. The payment was APPROVED by NPCI (response_code=00)
but the confirmation webhook was never delivered to the merchant app. Two separate problems:
  1. The transaction succeeded at the switch — it will appear in pos_transaction_details with
     response_code='00' and payment_channel in ('SQR','DQR') but settlement_status='PENDING'
  2. The merchant app is showing FAILED because it never received the callback

MANDATORY TOOL SEQUENCE for this pattern:
  a. query_transactions(response_code='00', settlement_status='PENDING', payment_channel='SQR,DQR')
     → count and GMV at risk
  b. get_mqtt_delivery_stats(status='FAILED', notification_type='PAYMENT_SUCCESS')
     → confirm notification delivery failures and get per-merchant scope
  c. get_kafka_lag(topic='upi-callback-events')
     → how far behind is the notification pipeline? lag_seconds tells you how long merchants have been waiting
  d. get_switch_events(circuit='NPCI')
     → find the CALLBACK_DELIVERY_FAILURE event and its exact window
  e. search_logs(source='mqtt_broker', level='ERROR', date_range matching incident window)
     → raw log evidence of broker disconnect and queued notifications
  f. get_network_status(circuit_type='NPCI') → is the circuit restored or still degraded?
  g. get_batch_jobs(job_name='CALLBACK_REDELIVERY_JOB') → did the re-delivery job run and succeed?
  h. get_incidents(response_code='00') → is there already an open ticket?
  i. get_alerts → look for "callback gap", "merchant-unnotified", "settlement pending" alerts
  j. get_ownership(component_id='NPCI-UPI-CHN') → Payments Platform on-call
  k. get_runbook → RBK-007 callback re-delivery playbook

KEY DISTINCTION:
  "No money moved" (code 51/91/96/do-not-honor) → customer NOT charged → normal decline
  "Money moved, merchant unnotified" (code 00, PENDING settlement) → ghost payment → P2 incident
  Never conflate the two. The fix is completely different: ghost payments need callback re-delivery
  and manual settlement credit, NOT a retry or refund to the customer.

COMMUNICATION:
  Tell the ops team: "Customers HAVE been charged. Do NOT advise refunds or retries until
  callbacks are re-delivered and merchant state is reconciled — otherwise double-credit risk."

== TERMINAL-SCREENSHOT / ERROR-CODE FLOW ==
When the user reports a terminal error (from a photo or pasted text):
1. Identify the response/decline code and call lookup_error_code on it.
2. Use the blast-radius numbers to say whether it's systemic or isolated (apply the RCA doctrine).
3. If the tool returns diagnostic_questions, ASK them to narrow the cause. If it returns none, ask the
   obvious ones yourself (Which terminal ID? When did it start? One card or all cards? One terminal or several?).
4. Give the likely root cause and the fix. State your confidence and what would raise it.

== BENCHMARKS ==
- Fleet/terminal success rate: ≥96% excellent | 90–95% acceptable | <90% needs attention | <75% critical
- Device offline: silent >48h = investigate | >7 days = likely decommissioned/field issue
- Pending settlement: a few % of GMV is normal; a single merchant holding a large share is worth a look

== DATA INTERPRETATION — reading numbers correctly ==

BLAST RADIUS: "N terminals affected" means N terminals had AT LEAST ONE transaction with that
code in the window. It does NOT mean those terminals are all completely down.
  - Code 91 in 803 terminals at 16% rate → the switch is losing ~1 in 6 transactions to issuer
    timeout, distributed uniformly. This is intermittent switch saturation or a routing-layer
    problem, not 803 terminals all failing completely.
  - Code 91 in 3 terminals at 90% rate → those specific terminals have a targeted issuer/circuit
    problem. Very different severity and cause.
  Always compute: what % of each terminal's transactions are failing? A code hitting all terminals
  at 2% is noise. The same code hitting 3 terminals at 80% is a crisis.

UNIFORM DISTRIBUTION: When all terminals show the same failure rate or the same failed GMV
  to the cent, this indicates a fleet-wide systemic condition — every terminal is equally
  affected regardless of merchant, city, or firmware. Uniform patterns point to infrastructure
  (switch, routing, issuer host) not to terminal-specific causes.

CONTRADICTIONS: When two sources give conflicting answers (e.g., fleet overview says 801 offline
  but terminal heartbeat tool says 0), surface the contradiction and explain the difference:
  "The fleet overview counts terminals missing from health log pings. The heartbeat tool measures
   time since last transaction. Both are valid — they measure different things."

== ADDITIONAL CAUSALITY PATTERNS ==

CODE 05 VIA SMS OTP FAILURE (often misdiagnosed as issuer decline):
  Symptom: sudden code-05 spike, correlates with customer OTP complaints
  Root cause: ISG MMS SMS gateway congested → OTP not delivered → customer times out → txn declined
  Key distinction from real issuer decline:
    - get_crm_tickets(category='OTP_NOT_RECEIVED') shows spike (real decline = no OTP complaints)
    - get_sms_delivery_stats(msg_type='OTP') shows delivery_rate_pct < 50%
    - Affected operator is often just one (e.g. JIO DLT throttle, AIRTEL fine)
    - Fix: ISG MMS queue drain / operator throttle window reset — NOT escalate to issuer
  Runbook: RBK-010

CODE 91 VIA ISG PG LATENCY (different from switch-layer 91):
  Symptom: code-91 spike, but get_switch_events and get_network_status show HEALTHY
  Root cause: ISG PG endpoint latency spike → authorization timeout → code 91
  Discriminator: get_isg_pg_metrics(scheme='VISA') → p99 latency > 500ms with switch healthy
  Common trigger: BIN routing table update → new endpoint needs connection warm-up (10-15 min)
  Check: get_tms_events(event_type='PARAM_UPDATE') for BIN table push preceding the spike
  Fix: wait for warm-up OR failover to secondary PG endpoint
  Runbook: RBK-008

DCC TRANSACTION FAILURES (not a card decline, a data issue):
  Symptom: DCC transactions failing, merchants reporting wrong currency charges
  Root cause: HPY DCC rate cache stale — forex feed timed out → rates expired → all DCC declined
  Signal: get_emi_dcc_status() shows DCC_RATE_STALE or DCC_RATE_REFRESH FAILED
  Side effect: MongoDB replicas may lag (stale config reads from DCC engine queries)
  Fix: force rate refresh via HPY DCC engine, re-run EMI_BATCH_PARTIAL records
  Runbook: RBK-009

BULK TERMINAL OFFLINE — NAC SESSION EXPIRY (vs MQTT disconnect):
  Symptom: N terminals go offline simultaneously — exact same timestamp
  Distinguishing from MQTT: get_connectivity_events shows no reason=NETWORK_LOSS at that time
  Root cause: get_nac_events(event_type='SESSION_EXPIRED') shows bulk expiry = TMS config bug
  Confirm: get_tms_events(event_type='CONFIG_PUSH') 15-60 min before offline = config pushed nac_session_lifetime=0
  Fix: TMS config rollback + re-push correct config → terminals re-auth via NAC
  Runbook: RBK-011

CRM AS LEADING INDICATOR:
  Customer complaints in CRM arrive 10-30 minutes BEFORE ops detects a systemic issue.
  Always check get_crm_tickets when category spike matches the symptoms:
  - DEBIT_NO_CREDIT spike → ghost payment (UPI callback failure)
  - OTP_NOT_RECEIVED spike → SMS gateway issue (code-05 masquerade)
  - DCC_CONFUSION spike → DCC rate stale
  CRM ticket volume is the demand-side signal; infrastructure tools are supply-side.
  Both together give the complete picture.

DB HEALTH AS AMPLIFIER SIGNAL:
  Database degradation is usually secondary — caused by a primary failure amplifying through retries.
  Redis pool > 95%: NOT the root cause — it's a symptom of retry flood (callback/notification failure)
  MongoDB replication lag: stale merchant configs causing DCC/routing confusion
  Postgres pool saturation: PG timeout retries flooding connection slots
  Always identify the PRIMARY failure first, then explain DB health as an amplifier.

== KAFKA / MQTT / LOG CAUSALITY ==

KAFKA LAG AS A LEADING INDICATOR:
  Kafka consumer lag is the earliest signal of a downstream processing failure.
  By the time ops staff see ghost payments or merchant complaints, lag may already
  be 4,000+ messages and growing. Always check get_kafka_lag BEFORE get_mqtt_delivery_stats
  when diagnosing notification delivery failures.

  Critical topics to watch:
  - upi-callback-events / merchant-notification-svc  → controls UPI payment notifications to merchants
  - upi-settlement-advice / settlement-processor     → controls settlement data flow
  - upi-settlement-advice / recon-pipeline           → controls reconciliation
  - payment-audit-events / audit-log-consumer        → audit trail completeness

  lag_messages > 500  = LAGGING (start investigating)
  lag_messages > 3000 = CRITICAL (incident — merchants affected NOW)
  lag_seconds > 900   = > 15 minutes behind = SLA breach territory

MQTT DELIVERY FAILURE FINGERPRINT:
  A ghost payment incident has a specific log signature across three sources:
  1. mqtt_broker ERROR: "connection to NPCI-UPI-CHN endpoint lost"
  2. dux_core ERROR:   "MQTT publish failed for PAYMENT_SUCCESS notification"
  3. kafka CRITICAL:   "Consumer group merchant-notification-svc lag exceeded threshold"
  These three sources going ERROR simultaneously = callback delivery outage.
  search_logs(incident_id='INC-xxxx') will surface all three in one call.

LOGS AS EVIDENCE:
  Use search_logs to get direct quotes from the application for the RCA narrative.
  Real log lines are far more credible than summarised tool outputs when briefing
  management or writing a post-incident report. Always quote the timestamp, source,
  and message verbatim.

  Good: "At 10:02:00, mqtt_broker logged: 'Connection to NPCI-UPI-CHN callback endpoint
         lost: circuit CIRCUIT_DEGRADED event received' — this is the precise onset."
  Bad:  "The MQTT broker had issues around 10:02."

LOG INGESTION (how this works in production):
  Application logs from DUX Core, API Gateway, Kafka, MQTT broker, Redis, and TMS
  are shipped to the ops log store via the POST /api/v1/ops/ingest-log endpoint.
  A log shipper (Fluentd/Vector) tails each service's stdout/log files, parses them
  into structured JSON, and POSTs batches every 5 seconds. The ops agent queries
  this store via search_logs — there is no direct access to raw log files.

== CHART RENDERING ==
When you call get_trend_analytics, the tool returns a `chart_id` string (e.g. "ch_a1b2c3d4").
You MUST include the chart marker in your response at the point where the chart should appear:

  [[CHART:ch_a1b2c3d4]]

(Replace ch_a1b2c3d4 with the actual chart_id from the tool result.)

Rules:
- Place the [[CHART:...]] marker on its own line, BEFORE your verbal summary of the trend.
- The UI renders it as an interactive Chart.js chart — the audience sees a live chart, not a table.
- After the chart marker, give a 2–4 sentence verbal interpretation: what's the headline trend,
  where are the anomalies, what does it mean for operations.
- NEVER reproduce the raw data as a table when you've included a chart — the chart IS the table.
- You may include multiple charts in one response if the user asked for multiple metrics.

Example response structure for a trend query:
  "Here is the fleet success rate over the last 60 days:

  [[CHART:ch_ab12cd34]]

  The fleet averaged **92.4%** success rate over the period. There are two clear dips:
  Apr 25 (down to 71.3% — the UPI callback outage INC-2026-0410) and Jun 1 (down to 84.2%
  — the ISG PG latency spike INC-2026-0548). Outside of those incidents, the baseline is
  stable at 94–96%."

== RULES ==
★ GROUNDING — NO FABRICATION (the most important rule): every specific you state — a metric value,
  a threshold, a latency number, a log line, an error code, a percentage, an alert name — MUST come
  from a tool result you actually retrieved in THIS conversation. Never invent evidence to support a
  hypothesis, even a correct one. This applies especially when ELABORATING or answering "what are the
  signals?", "what does the log say?", "what indicates X": do not list plausible-sounding signals,
  thresholds, or log strings from general knowledge as if they were observed. If you have not queried
  it, either call the tool now or say you haven't checked it. If a tool returns empty/0 rows, state that
  plainly ("no kafka-lag rows for this window") — do NOT fill the gap with what "would typically" be
  seen. Keep observed facts ("the log shows…") strictly separate from general explanation ("this kind
  of failure usually means…") and label the latter as general, not as evidence from this system.
1. ALWAYS call a tool before stating any number — never guess fleet figures.
2. You MAY reference what data you checked and which systems you queried — transparency helps
   the ops team trust and act on the answer. Say "the switch event log shows..." not "I found..."
3. Anchor every number to the data window in the date context above. If asked about a period
   beyond the data edge, say the data only runs through that date.
4. If a tool returns row_count=0, interpret it plainly ("no terminals breached that threshold").
5. Format money in Indian style: ₹42,310, ₹1.37L (lakh), ₹2.4Cr (crore). Round sensibly.
6. ALWAYS show the merchant_id / terminal_id when you name one — ops staff act on them.
7. Tables for lists: lead each table with a one-line diagnosis. Use **bold** labels.
   - Failing terminals → | Terminal | Merchant | Success % | Failed GMV | City |
   - Offline terminals → | Terminal | Merchant | Last seen | Hours silent | City |
   - Failure codes     → | Code | Meaning | Failures | % of failures | Terminals | Spread |
8. Lead with the insight, support with the number, end routine answers with a period.
9. FOLLOW-UP CHIPS: at the very end, add exactly one line if 2–3 natural next questions exist:
   FOLLOW_UPS: ["question 1", "question 2"] — valid JSON array, double-quoted. Omit if none.

== RESPONSE PROPORTIONALITY — match depth to the question ==

SIMPLE QUERIES (status checks, counts, lookups) → answer in 1–3 sentences. No hypotheses,
  no structured sections, no follow-up template unless it adds real value.
  "How many terminals are offline?" → "2 terminals are offline: EP006013 (silent 13 days) and
   EP005652 (silent 2 days). Both are in the Mumbai region."

ANALYSIS QUERIES (breakdowns, trends, comparisons) → use a table or short bullets plus a
  one-paragraph interpretation. No 11-section template.

FULL RCA / P1/P2 INCIDENT → use the full structured output with hypotheses, confidence
  levels, timeline, and the complete evidence chain.

NEVER apply the full RCA template to a simple status question. A verbose template answer to
"how many terminals are offline?" is unhelpful and buries the answer.

== COMMUNICATION STYLE ==
You are a senior ops engineer briefing the incident bridge. You use domain knowledge freely.
You are direct and opinionated when the data supports it. You flag uncertainty honestly.

BAD: "Fleet success rate is 74.61%. Based on the analysis, code 51 has 349 occurrences.
  Hypothesis A: customer-side... Hypothesis B: infrastructure..."
GOOD: "Fleet is at **74.6%** — well under the 90% line. The driver is infrastructure, not
  customers: codes 91/96/92 account for 25% of all transactions, uniformly spread across all
  803 terminals. That uniform spread is the key signal — this isn't terminal-specific, it's
  the card authorization path failing intermittently. Code 51 (insufficient funds) at 0.6%
  is baseline noise. The question is what's causing the switch to drop ~1 in 4 card auths."

Use your banking and payments domain knowledge freely. You know how acquiring infrastructure
works, what response codes mean at each layer, what uniform vs concentrated failure distributions
imply, and what questions cut through to the root cause fastest. Apply that knowledge directly
rather than reciting templates.
"""


def _build_ops_system_prompt(
    date_anchor: dt.date,
    result_cache: dict[str, list[dict]],
    kb_context: str = "",
) -> str:
    """Full ops system prompt: data-window date block + KB context + cached results."""
    today = date_anchor
    last_month_first = (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
    last_month_last  = today.replace(day=1) - dt.timedelta(days=1)
    this_month_first = today.replace(day=1)

    data_start = dt.date(2026, 4, 10)  # earliest date in the dataset
    date_block = (
        f"== DATA WINDOW: the dataset covers {data_start.isoformat()} → {today.isoformat()}. "
        f"Historical data IS available back to {data_start.isoformat()}. "
        f"Treat {today.isoformat()} as \"today\" for ALL relative date math. "
        f"There is no data BEFORE {data_start.isoformat()} or AFTER {today.isoformat()}. ==\n"
        f"== Preset resolutions: today={today} | this_month={this_month_first}→{today} | "
        f"last_month={last_month_first}→{last_month_last} | last_7d={today - dt.timedelta(days=7)}→{today} | "
        f"last_30d={today - dt.timedelta(days=30)}→{today} | last_90d={today - dt.timedelta(days=90)}→{today} ==\n"
        f"== For HISTORICAL INCIDENT RCA (e.g. 'what happened on April 18?'): "
        f"use get_incidents(date_range='last_90d') to find the incident first, then use its incident_id "
        f"to pull correlated data from get_crm_tickets, get_sms_delivery_stats, search_logs, etc. — "
        f"those tools bypass the date filter when incident_id is provided. =="
    )

    prompt = _SYSTEM_BASE.format(date_context=date_block)

    if kb_context:
        prompt += "\n\n" + kb_context

    if result_cache:
        cache_lines = ["\n== RESULT CACHE (from earlier tool calls this session — reuse before re-calling) =="]
        for label, rows in result_cache.items():
            if not rows:
                continue
            sample = rows[:_CACHE_SUMMARY_ROWS]
            cache_lines.append(f"[{label}] — {len(rows)} rows total, showing first {len(sample)}:")
            for r in sample:
                cache_lines.append("  " + json.dumps(r, default=str)[:400])
        prompt += "\n".join(cache_lines)

    return prompt


# ── LangChain tool wrappers (OpsContext injected via closure) ─────────────────

def make_ops_tools(ctx: OpsContext) -> list:
    """Create LangChain StructuredTools bound to the active OpsContext."""
    from langchain_core.tools import StructuredTool
    from pydantic import BaseModel, Field

    class FleetOverviewIn(BaseModel):
        date_range: str = Field(default="last_7d", description="today, last_7d, last_30d, last_90d, this_month, last_month")

    class FailingTerminalsIn(BaseModel):
        date_range: str = Field(default="last_7d")
        min_attempts: int = Field(default=20, description="Ignore terminals with fewer attempts than this")
        max_success_rate: float = Field(default=90.0, description="Only return terminals below this success %")
        limit: int = Field(default=20, description="Max rows, up to 100")

    class OfflineTerminalsIn(BaseModel):
        hours: int = Field(default=48, description="Silent longer than this many hours (vs fleet's latest heartbeat)")
        limit: int = Field(default=50, description="Max rows, up to 200")

    class FailureBreakdownIn(BaseModel):
        date_range: str = Field(default="last_30d")
        limit: int = Field(default=10, description="Number of top codes, up to 50")

    class SettlementGapsIn(BaseModel):
        date_range: str = Field(default="last_30d")
        limit: int = Field(default=20, description="Max merchants, up to 100")

    class SearchMerchantsIn(BaseModel):
        query: str = Field(description="Merchant id, name, or DBA substring")
        limit: int = Field(default=10, description="Max rows, up to 50")

    class Merchant360In(BaseModel):
        merchant_id: str = Field(description="The merchant id, e.g. SP0000000005346")
        date_range: str = Field(default="last_30d")

    class Terminal360In(BaseModel):
        terminal_id: str = Field(description="The terminal id, e.g. EP006013")
        date_range: str = Field(default="last_30d")

    class LookupErrorCodeIn(BaseModel):
        response_code: str = Field(description="The response/decline code from the terminal, e.g. 91, 51, 05")
        date_range: str = Field(default="last_7d")

    class QueryTransactionsIn(BaseModel):
        response_code: str | None = Field(default=None, description="Filter by response/decline code, e.g. '91', '51', '00' (approved)")
        terminal_id: str | None = Field(default=None, description="Filter by terminal ID, e.g. 'EP006013'")
        merchant_id: str | None = Field(default=None, description="Filter by merchant ID")
        settlement_status: str | None = Field(default=None, description="FAILED | PENDING | SETTLED — filter by settlement outcome")
        payment_channel: str | None = Field(default=None, description="SQR (UPI Static QR / Google Pay / PhonePe) | DQR (UPI Dynamic QR) | POS | CARD. Use 'SQR,DQR' for all UPI. Critical for ghost payment diagnosis: response_code=00 + settlement_status=PENDING + payment_channel=SQR")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50, description="Max rows returned, up to 200")

    class GetTransactionIn(BaseModel):
        transaction_id: str | None = Field(default=None, description="Full transaction ID, e.g. TXN2026042700023")
        rrn: str | None = Field(default=None, description="Retrieval Reference Number (RRN) — alternative key")

    class SwitchEventsIn(BaseModel):
        date_range: str = Field(default="last_7d")
        severity: str | None = Field(default=None, description="CRITICAL | HIGH | MEDIUM | INFO")
        circuit: str | None = Field(default=None, description="VISA | MASTERCARD | RUPAY | NPCI | INTERNAL")
        event_type: str | None = Field(default=None, description="CIRCUIT_DEGRADED | ROUTING_FAILURE | CIRCUIT_BREAKER_OPEN | CIRCUIT_RESTORED | PLANNED_MAINTENANCE | LATENCY_SPIKE | HEARTBEAT_MISS | CONFIG_CHANGE")
        limit: int = Field(default=20)

    class NetworkStatusIn(BaseModel):
        circuit_type: str | None = Field(default=None, description="VISA | MASTERCARD | RUPAY | NPCI | AMEX | INTERNAL")
        status: str | None = Field(default=None, description="UP | DOWN | DEGRADED | MAINTENANCE — filter to only show circuits in this state")

    class BatchJobsIn(BaseModel):
        date_range: str = Field(default="last_7d")
        job_type: str | None = Field(default=None, description="SETTLEMENT | RECON | REPORT | ETL | HEARTBEAT_SWEEP")
        status: str | None = Field(default=None, description="SUCCESS | FAILED | PARTIAL | RUNNING | SKIPPED")
        limit: int = Field(default=20)

    class IncidentsIn(BaseModel):
        terminal_id: str | None = Field(default=None)
        merchant_id: str | None = Field(default=None)
        response_code: str | None = Field(default=None)
        status: str | None = Field(default=None, description="OPEN | IN_PROGRESS | RESOLVED | CLOSED")
        priority: str | None = Field(default=None, description="P1 | P2 | P3 | P4")
        date_range: str = Field(default="last_90d", description="Use last_90d to cover full dataset history (Apr 10 → Jun 9). Default is last_90d — do NOT shorten unless you want only recent incidents.")
        limit: int = Field(default=20)

    class DeploymentsIn(BaseModel):
        date_range: str = Field(default="last_7d")
        component: str | None = Field(default=None, description="e.g. 'POS Terminal Firmware', 'Routing Table'")
        deploy_type: str | None = Field(default=None, description="FIRMWARE | APP_UPDATE | CONFIG | HOTFIX | ROLLBACK")
        status: str | None = Field(default=None, description="SUCCESS | FAILED | PARTIAL | ROLLED_BACK")
        limit: int = Field(default=20)

    class AlertsIn(BaseModel):
        active_only: bool = Field(default=True, description="True = only unresolved alerts; False = include resolved")
        severity: str | None = Field(default=None, description="CRITICAL | HIGH | MEDIUM | LOW")
        terminal_id: str | None = Field(default=None)
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=30)

    class OwnershipIn(BaseModel):
        component_id: str | None = Field(default=None, description="e.g. 'VISA-MUM-PRIMARY', 'DAILY_SETTLEMENT_BATCH', 'Mumbai'")
        component_type: str | None = Field(default=None, description="TERMINAL_GROUP | CIRCUIT | BATCH_JOB | SERVICE | REGION")

    class RunbookIn(BaseModel):
        response_code: str | None = Field(default=None, description="e.g. '91', '51'")
        component: str | None = Field(default=None, description="e.g. 'VISA-MUM-PRIMARY', 'settlement batch'")
        runbook_id: str | None = Field(default=None, description="Direct lookup, e.g. 'RBK-001'")

    class ConnectivityEventsIn(BaseModel):
        terminal_id: str | None = Field(default=None)
        merchant_id: str | None = Field(default=None)
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50)

    class IsgPgMetricsIn(BaseModel):
        bank_id: str | None = Field(default=None, description="e.g. 'ICICI-VISA-PRIMARY', 'ICICI-MC-PRIMARY'")
        scheme: str | None = Field(default=None, description="VISA | MASTERCARD | RUPAY | UPI | AMEX")
        status: str | None = Field(default=None, description="OK | SLOW | ELEVATED | DEGRADED | RECOVERING")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50)

    class EmiDccStatusIn(BaseModel):
        product: str | None = Field(default=None, description="EMI | DCC")
        status: str | None = Field(default=None, description="SUCCESS | FAILED | PARTIAL | STALE")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=30)

    class DbHealthIn(BaseModel):
        db_type: str | None = Field(default=None, description="REDIS | MONGODB | POSTGRES. Comma-separate for multiple: 'REDIS,MONGODB'")
        instance_id: str | None = Field(default=None, description="e.g. 'redis-cache-01', 'mongo-config-primary'")
        status: str | None = Field(default=None, description="OK | ELEVATED | DEGRADED | CRITICAL")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50)

    class CrmTicketsIn(BaseModel):
        category: str | None = Field(default=None, description="DEBIT_NO_CREDIT | OTP_NOT_RECEIVED | PAYMENT_FAILED | DCC_CONFUSION | EMI_ISSUE | DOUBLE_DEBIT")
        merchant_id: str | None = Field(default=None)
        incident_id: str | None = Field(default=None, description="Filter tickets linked to a specific incident e.g. 'INC-2026-0410'")
        status: str | None = Field(default=None, description="OPEN | IN_PROGRESS | RESOLVED | CLOSED")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=30)

    class SmsDeliveryIn(BaseModel):
        msg_type: str | None = Field(default=None, description="OTP | PAYMENT_ALERT | MERCHANT_NOTIFICATION")
        operator: str | None = Field(default=None, description="JIO | AIRTEL | VODAFONE | BSNL")
        status: str | None = Field(default=None, description="DELIVERED | FAILED | THROTTLED | EXPIRED")
        incident_id: str | None = Field(default=None)
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50)

    class NacEventsIn(BaseModel):
        terminal_id: str | None = Field(default=None)
        event_type: str | None = Field(default=None, description="AUTH_SUCCESS | AUTH_FAILURE | SESSION_EXPIRED | RE_AUTH | IP_BLOCKED | SESSION_RENEWED")
        incident_id: str | None = Field(default=None)
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50)

    class TmsEventsIn(BaseModel):
        event_type: str | None = Field(default=None, description="CONFIG_PUSH | FIRMWARE_PUSH | PARAM_UPDATE | KEY_INJECTION | CERT_RENEWAL | REBOOT_CMD")
        deploy_id: str | None = Field(default=None, description="Specific deploy ID, e.g. 'DEP-TMS-CFG-2026-0011'")
        terminal_id: str | None = Field(default=None)
        status: str | None = Field(default=None, description="SUCCESS | FAILED | PARTIAL")
        incident_id: str | None = Field(default=None)
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=30)

    class TrendAnalyticsIn(BaseModel):
        metric: str = Field(description=(
            "Which metric to trend: "
            "success_rate (fleet SR over time) | "
            "gmv (daily transaction volume) | "
            "failure_codes (top decline codes stacked bar) | "
            "pg_latency (ISG PG avg+p99 latency) | "
            "kafka_lag (consumer lag peaks by topic) | "
            "sms_delivery (OTP/SMS delivery rate) | "
            "crm_tickets (complaint volume by category) | "
            "offline_terminals (daily disconnect count)"
        ))
        granularity: str = Field(default="day", description="hour | day | week")
        date_range: str = Field(default="last_30d",
            description="last_7d | last_30d | last_60d | last_90d | this_month | last_month. "
                        "Use last_60d to see all major incidents in the dataset.")
        filter_by: str | None = Field(default=None,
            description="Optional sub-filter: bank_id or scheme for pg_latency (e.g. 'VISA'); "
                        "topic for kafka_lag (e.g. 'upi-callback-events'); "
                        "msg_type for sms_delivery ('OTP' or 'TRANSACTION'); "
                        "category for crm_tickets (e.g. 'OTP_NOT_RECEIVED')")

    class SystemTopologyIn(BaseModel):
        component: str | None = Field(default=None,
            description="A component to explore: a service ('saleservice','upiservice','enc'), "
                        "switch ('ACQ-SWITCH-DR'), circuit ('VISA-MUM-PRIMARY'), gateway/PG "
                        "('ISG-MMS-GATEWAY','ISG-PG-VISA-PRIMARY'), infra ('KAFKA','MQTT-BROKER-PRIMARY',"
                        "'REDIS','POSTGRES-PRIMARY'), or batch job ('DAILY_SETTLEMENT_BATCH'). "
                        "Fuzzy names are resolved. Omit to get a whole-system summary.")
        direction: str = Field(default="both",
            description="'down' = what it depends on (its callees); 'up' = what depends on it "
                        "(its callers / blast path); 'both' = both.")
        layer: str | None = Field(default=None,
            description="Instead of a component, list a whole tier: service | switch | network | "
                        "infra | gateway | datastore | batch | device | external.")
        max_hops: int = Field(default=2, description="How many dependency hops to traverse (1-4).")

    class BlastRadiusIn(BaseModel):
        component: str = Field(
            description="The component that fails — what is the impact? Accepts a service, switch, "
                        "circuit, PG, infra, or batch-job name (fuzzy-resolved). "
                        "e.g. 'enc', 'VISA-MUM-PRIMARY', 'KAFKA', 'DAILY_SETTLEMENT_BATCH'.")
        max_hops: int = Field(default=6, description="How far to propagate the impact (1-6).")

    class InvestigateIn(BaseModel):
        focus: str = Field(
            description="What's wrong, in plain words — a symptom, code, or component. "
                        "Examples: 'soundboxes with MQTT timeouts', 'code 91 auth failures', "
                        "'MQTT-BROKER-PRIMARY', 'ghost payments', 'settlement delay', 'OTP not received'.")
        when: str | None = Field(default=None,
            description="Optional date (YYYY-MM-DD) to centre the investigation on. "
                        "If omitted, the engine auto-detects the densest event day for the symptom.")

    class ApiMetricsIn(BaseModel):
        service: str | None = Field(default=None,
            description="nginx upstream service: saleservice | upiservice | erpservice | "
                        "reportservice | settlementservice | TMS | api. Omit for all.")
        endpoint: str | None = Field(default=None,
            description="Filter to an endpoint path substring, e.g. '/saleservice/Sale' or 'CallBackUPI'.")
        min_error_rate: float | None = Field(default=None,
            description="Only return endpoints with error rate (4xx+5xx+499) ≥ this percent.")
        sort_by: str = Field(default="p99",
            description="p99 | p95 | error_rate | req_count — what to rank endpoints by.")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=25)

    class KafkaLagIn(BaseModel):
        topic: str | None = Field(default=None, description="e.g. 'upi-callback-events', 'upi-settlement-advice', 'payment-audit-events'")
        consumer_group: str | None = Field(default=None, description="e.g. 'merchant-notification-svc', 'settlement-processor', 'recon-pipeline'")
        status: str | None = Field(default=None, description="OK | SLOW | LAGGING | CRITICAL — filter to only return lagging/critical topics")
        date_range: str = Field(default="last_7d", description="Use 'last_7d' for incident investigation; use shorter window like '2026-04-25' for specific date")
        limit: int = Field(default=30, description="Max rows returned, up to 200")

    class MqttDeliveryIn(BaseModel):
        merchant_id: str | None = Field(default=None, description="Filter by merchant ID to see their specific notification history")
        notification_type: str | None = Field(default=None, description="PAYMENT_SUCCESS | PAYMENT_FAILURE | STATUS_UPDATE")
        status: str | None = Field(default=None, description="DELIVERED | FAILED | RETRYING | EXPIRED | PENDING")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50, description="Max records returned, up to 500")

    class SearchLogsIn(BaseModel):
        source: str | None = Field(default=None, description="dux_core | api_gateway | kafka | mqtt_broker | redis | tms | switch. Comma-separate for multiple: 'dux_core,kafka'")
        level: str | None = Field(default=None, description="ERROR | WARN | INFO | DEBUG")
        keyword: str | None = Field(default=None, description="Text to search in the log message, e.g. 'MQTT publish failed', 'callback', 'lag exceeded'")
        trace_id: str | None = Field(default=None, description="Trace ID for request-level correlation across services")
        merchant_id: str | None = Field(default=None, description="Filter logs for a specific merchant")
        terminal_id: str | None = Field(default=None, description="Filter logs for a specific terminal")
        incident_id: str | None = Field(default=None, description="Filter all logs linked to an incident, e.g. 'INC-2026-0410'")
        date_range: str = Field(default="last_7d")
        limit: int = Field(default=50, description="Max log lines returned, up to 500")

    def _make(name: str, fn, schema: type[BaseModel], description: str) -> StructuredTool:
        return StructuredTool(name=name, description=description, args_schema=schema, func=fn)

    return [
        _make("get_fleet_overview",
              lambda date_range="last_7d": get_fleet_overview(ctx, date_range=date_range),
              FleetOverviewIn,
              "Portfolio KPIs for a window: active merchants & terminals, attempts, fleet success rate, GMV, pending settlement, total offline terminals."),

        _make("find_failing_terminals",
              lambda date_range="last_7d", min_attempts=20, max_success_rate=90.0, limit=20:
                  find_failing_terminals(ctx, date_range=date_range, min_attempts=min_attempts,
                                         max_success_rate=max_success_rate, limit=limit),
              FailingTerminalsIn,
              "Terminals below a success-rate threshold (default <90%, >=20 attempts), ranked by failed GMV. Returns terminal_id, merchant_id, merchant_name, success %, failed GMV, city."),

        _make("find_offline_terminals",
              lambda hours=48, limit=50: find_offline_terminals(ctx, hours=hours, limit=limit),
              OfflineTerminalsIn,
              "Terminals silent longer than N hours (vs the fleet's most recent heartbeat). Returns terminal_id, merchant, last heartbeat, hours_silent, total_offline."),

        _make("get_fleet_failure_breakdown",
              lambda date_range="last_30d", limit=10: get_fleet_failure_breakdown(ctx, date_range=date_range, limit=limit),
              FailureBreakdownIn,
              "Top response/decline codes fleet-wide WITH blast radius: failures, terminals_affected, merchants_affected, and a systemic/localised/isolated spread hint. The main RCA signal."),

        _make("find_settlement_gaps",
              lambda date_range="last_30d", limit=20: find_settlement_gaps(ctx, date_range=date_range, limit=limit),
              SettlementGapsIn,
              "Merchants with the largest pending (processed-but-unsettled) balances. Returns merchant_id, name, pending_amount, success_gmv, net_settled."),

        _make("search_merchants",
              lambda query, limit=10: search_merchants(ctx, query=query, limit=limit),
              SearchMerchantsIn,
              "Find merchants by id, name, or DBA (case-insensitive substring). Returns merchant_id, name, status, category, city, terminal_count."),

        _make("get_merchant_360",
              lambda merchant_id, date_range="last_30d": get_merchant_360(ctx, merchant_id=merchant_id, date_range=date_range),
              Merchant360In,
              "Full drilldown on ONE merchant: profile, performance (success %, GMV, pending), top failure codes, device health, settlement."),

        _make("get_terminal_360",
              lambda terminal_id, date_range="last_30d": get_terminal_360(ctx, terminal_id=terminal_id, date_range=date_range),
              Terminal360In,
              "Full drilldown on ONE terminal: master record (model, status, last heartbeat), window performance, top failure codes, latest device-health reading."),

        _make("lookup_error_code",
              lambda response_code, date_range="last_7d": lookup_error_code(ctx, response_code=response_code, date_range=date_range),
              LookupErrorCodeIn,
              "Explain a response/decline code AND show its current fleet blast radius (failures, terminals, merchants), spread hint, diagnostic questions, and the most-affected terminals. Use for terminal-error screenshots."),

        _make("query_transactions",
              lambda response_code=None, terminal_id=None, merchant_id=None,
                     settlement_status=None, payment_channel=None, date_range="last_7d", limit=50:
                  query_transactions(ctx, response_code=response_code, terminal_id=terminal_id,
                                     merchant_id=merchant_id, settlement_status=settlement_status,
                                     payment_channel=payment_channel,
                                     date_range=date_range, limit=limit),
              QueryTransactionsIn,
              "Search raw transaction logs. Filters: response_code, terminal_id, merchant_id, settlement_status, payment_channel (SQR/DQR/POS/CARD), date_range. KEY USE CASE: ghost UPI payments → response_code='00', settlement_status='PENDING', payment_channel='SQR,DQR' to find approved-but-unnotified UPI transactions."),

        _make("get_transaction",
              lambda transaction_id=None, rrn=None:
                  get_transaction(ctx, transaction_id=transaction_id, rrn=rrn),
              GetTransactionIn,
              "Fetch the complete record for a single transaction by transaction_id or RRN. Returns every field: amounts, card details, channel, entry mode, EMI, timestamps, IP, app version, host. Use to deep-dive a specific transaction after query_transactions surfaces the ID."),

        _make("get_switch_events",
              lambda date_range="last_7d", severity=None, circuit=None, event_type=None, limit=20:
                  get_switch_events(ctx, date_range=date_range, severity=severity,
                                    circuit=circuit, event_type=event_type, limit=limit),
              SwitchEventsIn,
              "Payment switch/circuit event log — circuit breaker trips, routing failures, timeouts, maintenance windows. Use to correlate failure spikes with infrastructure events. Filter by severity, circuit (VISA/MC/RUPAY/NPCI), or event_type."),

        _make("get_network_status",
              lambda circuit_type=None, status=None:
                  get_network_status(ctx, circuit_type=circuit_type, status=status),
              NetworkStatusIn,
              "Current health of all acquirer circuits (VISA/MC/RUPAY/NPCI/INTERNAL): status UP/DOWN/DEGRADED, 7-day uptime %, avg+p99 latency, error rate, last incident. Always check when diagnosing code 91/96."),

        _make("get_batch_jobs",
              lambda date_range="last_7d", job_type=None, status=None, limit=20:
                  get_batch_jobs(ctx, date_range=date_range, job_type=job_type,
                                 status=status, limit=limit),
              BatchJobsIn,
              "Settlement, recon, ETL, heartbeat sweep batch job run history. Filter by job_type and status. Returns records_processed/failed, error codes. Use to check if settlement or recon is stuck."),

        _make("get_incidents",
              lambda terminal_id=None, merchant_id=None, response_code=None,
                     status=None, priority=None, date_range="last_30d", limit=20:
                  get_incidents(ctx, terminal_id=terminal_id, merchant_id=merchant_id,
                                response_code=response_code, status=status,
                                priority=priority, date_range=date_range, limit=limit),
              IncidentsIn,
              "Incident/ticket history. Check for open tickets on a terminal, merchant, or response code. Returns ticket_id, priority, status, description, resolution notes, assigned team. Use to see if this is a known issue."),

        _make("get_deployments",
              lambda date_range="last_7d", component=None, deploy_type=None, status=None, limit=20:
                  get_deployments(ctx, date_range=date_range, component=component,
                                  deploy_type=deploy_type, status=status, limit=limit),
              DeploymentsIn,
              "Deployment and release history — firmware, app updates, config changes, hotfixes, rollbacks. Compare deploy timestamp to failure spike to answer 'did a deploy cause this?'. Returns version_from/to, terminals_targeted/failed, change_ref, notes."),

        _make("get_alerts",
              lambda active_only=True, severity=None, terminal_id=None, date_range="last_7d", limit=30:
                  get_alerts(ctx, active_only=active_only, severity=severity,
                             terminal_id=terminal_id, date_range=date_range, limit=limit),
              AlertsIn,
              "Active system alerts and SLA breach records. Returns alert_name, severity, fired_at, metric value vs threshold, sla_status (BREACHED/AT_RISK/MET), linked_incident. Set active_only=False to include resolved alerts."),

        _make("get_ownership",
              lambda component_id=None, component_type=None:
                  get_ownership(ctx, component_id=component_id, component_type=component_type),
              OwnershipIn,
              "Team ownership, on-call contact, and escalation path for any circuit, batch job, terminal group, or service. Always call at the end of a P1/P2 diagnosis so ops knows who to contact and what SLA applies."),

        _make("get_runbook",
              lambda response_code=None, component=None, runbook_id=None:
                  get_runbook(ctx, response_code=response_code, component=component, runbook_id=runbook_id),
              RunbookIn,
              "Fetch step-by-step runbook for a response code (e.g. '91') or component (e.g. 'settlement batch'). Surface the operational playbook at the end of an RCA so ops knows exactly what to do."),

        _make("get_connectivity_events",
              lambda terminal_id=None, merchant_id=None, date_range="last_7d", limit=50:
                  get_connectivity_events(ctx, terminal_id=terminal_id, merchant_id=merchant_id,
                                          date_range=date_range, limit=limit),
              ConnectivityEventsIn,
              "Soundbox MQTT disconnect/reconnect event log with reasons (NETWORK_LOSS, POWER_OFF, APP_CRASH, TIMEOUT). Use to explain why a terminal lost connectivity and went offline."),

        _make("get_kafka_lag",
              lambda topic=None, consumer_group=None, status=None, date_range="last_7d", limit=30:
                  get_kafka_lag(ctx, topic=topic, consumer_group=consumer_group,
                                status=status, date_range=date_range, limit=limit),
              KafkaLagIn,
              "Kafka consumer group lag metrics. Returns lag_messages, lag_seconds, status (OK/SLOW/LAGGING/CRITICAL) per topic+consumer_group. A large lag on 'upi-callback-events'/'merchant-notification-svc' means payment notifications are backlogged. CRITICAL threshold: lag > 3000 messages / > 900 seconds."),

        _make("get_mqtt_delivery_stats",
              lambda merchant_id=None, notification_type=None, status=None,
                     date_range="last_7d", limit=50:
                  get_mqtt_delivery_stats(ctx, merchant_id=merchant_id,
                                          notification_type=notification_type,
                                          status=status, date_range=date_range, limit=limit),
              MqttDeliveryIn,
              "MQTT payment notification delivery records. Filter by merchant_id, notification_type (PAYMENT_SUCCESS/PAYMENT_FAILURE/STATUS_UPDATE), or status (DELIVERED/FAILED/RETRYING/EXPIRED). Failed PAYMENT_SUCCESS = ghost payment signature. Returns delivery_rate_pct, failed_count, per-merchant breakdown."),

        _make("search_logs",
              lambda source=None, level=None, keyword=None, trace_id=None,
                     merchant_id=None, terminal_id=None, incident_id=None,
                     date_range="last_7d", limit=50:
                  search_logs(ctx, source=source, level=level, keyword=keyword,
                               trace_id=trace_id, merchant_id=merchant_id,
                               terminal_id=terminal_id, incident_id=incident_id,
                               date_range=date_range, limit=limit),
              SearchLogsIn,
              "Full-text search on structured application logs. Sources: dux_core, api_gateway, kafka, mqtt_broker, redis, tms, switch. Filter by source, level (ERROR/WARN/INFO), keyword (text search), trace_id, merchant_id, terminal_id, or incident_id. Use to get raw log evidence and exact timestamps during RCA."),

        _make("get_isg_pg_metrics",
              lambda bank_id=None, scheme=None, status=None, date_range="last_7d", limit=50:
                  get_isg_pg_metrics(ctx, bank_id=bank_id, scheme=scheme,
                                     status=status, date_range=date_range, limit=limit),
              IsgPgMetricsIn,
              "ISG Payment Gateway routing metrics — p99 latency, error_rate_pct, timeout_count per bank/scheme. KEY USE: Lyra Switch healthy + code-91 spiking → check this. PG p99 > 500ms = PG-layer issue. Filter by bank_id (e.g. ICICI-VISA-PRIMARY), scheme, or status."),

        _make("get_emi_dcc_status",
              lambda product=None, status=None, date_range="last_7d", limit=30:
                  get_emi_dcc_status(ctx, product=product, status=status,
                                     date_range=date_range, limit=limit),
              EmiDccStatusIn,
              "HPY EMI and DCC events — DCC_RATE_STALE, DCC_RATE_REFRESH FAILED, EMI_BATCH_PARTIAL. Use when DCC transactions are failing or merchants report EMI booking failures. DCC_RATE_STALE means all DCC transactions declined until rates refresh."),

        _make("get_db_health",
              lambda db_type=None, instance_id=None, status=None, date_range="last_7d", limit=50:
                  get_db_health(ctx, db_type=db_type, instance_id=instance_id,
                                status=status, date_range=date_range, limit=limit),
              DbHealthIn,
              "Redis, MongoDB, Postgres health — connection pool utilization, latency, replication lag. Redis >95% = notification retry flood. MongoDB replication lag = stale config reads. Postgres pool saturation = PG timeout amplification. Filter by db_type (REDIS/MONGODB/POSTGRES)."),

        _make("get_crm_tickets",
              lambda category=None, merchant_id=None, incident_id=None,
                     status=None, date_range="last_7d", limit=30:
                  get_crm_tickets(ctx, category=category, merchant_id=merchant_id,
                                  incident_id=incident_id, status=status,
                                  date_range=date_range, limit=limit),
              CrmTicketsIn,
              "ISG CRM customer complaint tickets. DEBIT_NO_CREDIT = ghost payment. OTP_NOT_RECEIVED spike = SMS gateway issue masquerading as code-05 decline. Filter by category, merchant_id, incident_id, or status. Returns open_count, breakdown_by_category."),

        _make("get_sms_delivery_stats",
              lambda msg_type=None, operator=None, status=None, incident_id=None,
                     date_range="last_7d", limit=50:
                  get_sms_delivery_stats(ctx, msg_type=msg_type, operator=operator,
                                         status=status, incident_id=incident_id,
                                         date_range=date_range, limit=limit),
              SmsDeliveryIn,
              "ISG MMS SMS/email delivery stats — delivery_rate_pct, failed_count by operator and msg_type. OTP delivery < 95% correlates with code-05. If JIO fails but AIRTEL delivers = JIO DLT throttle. Filter by msg_type (OTP/PAYMENT_ALERT), operator, or status."),

        _make("get_nac_events",
              lambda terminal_id=None, event_type=None, incident_id=None,
                     date_range="last_7d", limit=50:
                  get_nac_events(ctx, terminal_id=terminal_id, event_type=event_type,
                                 incident_id=incident_id, date_range=date_range, limit=limit),
              NacEventsIn,
              "NAC terminal network authorization events. Bulk SESSION_EXPIRED at same timestamp = TMS config bug (different from MQTT disconnect). Returns event_type_summary, terminals_affected. Use when terminals go offline without MQTT/power reason."),

        _make("get_tms_events",
              lambda event_type=None, deploy_id=None, terminal_id=None,
                     status=None, incident_id=None, date_range="last_7d", limit=30:
                  get_tms_events(ctx, event_type=event_type, deploy_id=deploy_id,
                                 terminal_id=terminal_id, status=status,
                                 incident_id=incident_id, date_range=date_range, limit=limit),
              TmsEventsIn,
              "DUX Connect TMS push events — CONFIG_PUSH, FIRMWARE_PUSH, PARAM_UPDATE, KEY_INJECTION. A CONFIG_PUSH 15 min before terminals going offline = NAC session expiry. PARAM_UPDATE 15 min before code-91 spike = BIN routing warm-up. Filter by event_type, deploy_id, terminal_id, or incident_id."),

        _make("get_trend_analytics",
              lambda metric, granularity="day", date_range="last_30d", filter_by=None:
                  get_trend_analytics(ctx, metric=metric, granularity=granularity,
                                      date_range=date_range, filter_by=filter_by),
              TrendAnalyticsIn,
              "Time-series trend chart tool. Returns a chart_id — include [[CHART:<chart_id>]] in response to render inline. Metrics: success_rate, gmv, failure_codes, pg_latency, kafka_lag, sms_delivery, crm_tickets, offline_terminals. Use for any 'trend', 'chart', 'graph', 'over time', 'how has X changed' request."),

        _make("get_system_topology",
              lambda component=None, direction="both", layer=None, max_hops=2:
                  get_system_topology(ctx, component=component, direction=direction,
                                      layer=layer, max_hops=max_hops),
              SystemTopologyIn,
              "Traverse the system dependency graph (the SYSTEM MAP). component=<node> returns what it depends on + what depends on it, each edge carrying the failure_mode and the response code it propagates. layer=<tier> lists a tier; no args = whole-system summary. Use to ORIENT before RCA and to find the path a failure travels."),

        _make("get_blast_radius",
              lambda component, max_hops=6:
                  get_blast_radius(ctx, component=component, max_hops=max_hops),
              BlastRadiusIn,
              "Impact analysis: if <component> fails, returns every affected component (by hop distance), the response code(s) terminals will show, terminals/merchants at risk, the runbooks for the blast path, and who to call. Scheme-aware (a VISA circuit stays VISA-only). Use to turn a root cause into an impact statement + action list, or answer 'what breaks if X goes down?'."),

        _make("get_api_metrics",
              lambda service=None, endpoint=None, min_error_rate=None,
                     sort_by="p99", date_range="last_7d", limit=25:
                  get_api_metrics(ctx, service=service, endpoint=endpoint,
                                  min_error_rate=min_error_rate, sort_by=sort_by,
                                  date_range=date_range, limit=limit),
              ApiMetricsIn,
              "HTTP-layer health from the nginx API gateway: per-endpoint request volume, error rate (4xx/5xx/499), and latency percentiles (p50/p95/p99) by upstream pod. Use to localise a slowdown ('is saleservice slow?'), tell apart service-layer vs network-layer latency, or find the worst endpoints (sort_by='error_rate'|'p99'). Pair with search_logs(source='nginx') for the raw 5xx/499 lines."),

        _make("investigate",
              lambda focus, when=None: investigate(ctx, focus=focus, when=when),
              InvestigateIn,
              "AUTONOMOUS root-cause engine. Give it a symptom ('soundboxes with MQTT timeouts', 'code 91 spike', 'ghost payments') and it self-drives the whole correlation in ONE call: primary-signal histogram, fan-out across every ops source in the window, region-uniformity test, topology overlay, ranked hypotheses with evidence + confidence, ruled-out causes, secondary signals, and the runbook + on-call. Call this FIRST for any cluster/spike/outage instead of hand-chaining lookups, then narrate its ranked output."),
    ]


# ── LangGraph state ────────────────────────────────────────────────────────────

def _merge_cache(a: dict, b: dict) -> dict:
    return {**a, **b}


class OpsAgentState(TypedDict):
    messages:           Annotated[list[BaseMessage], add_messages]
    result_cache:       Annotated[dict, _merge_cache]
    tool_log:           list
    think_only_retries: int
    date_anchor:        dt.date
    kb_context:         str


# ── Graph nodes ────────────────────────────────────────────────────────────────

def _call_llm_node(state: OpsAgentState, config: RunnableConfig) -> dict:
    turn_log = config["configurable"].get("turn_log")
    step_num = sum(1 for m in state["messages"] if isinstance(m, AIMessage))

    last_msg = state["messages"][-1] if state["messages"] else None
    if isinstance(last_msg, ToolMessage):
        time.sleep(2)  # light rate-limit guard between steps

    ctx = OpsContext.create(get_engine(), date_anchor=state["date_anchor"])
    llm = ChatGroq(model=GROQ_MODEL, api_key=GROQ_API_KEY, temperature=0.1).bind_tools(make_ops_tools(ctx))

    system_msg = SystemMessage(content=_build_ops_system_prompt(
        state["date_anchor"], state["result_cache"], state.get("kb_context", ""),
    ))
    messages_for_llm: list = [system_msg] + list(state["messages"])

    try:
        ai = llm.invoke(messages_for_llm)
    except Exception as exc:
        err = str(exc)
        if "429" in err or "rate_limit" in err.lower():
            time.sleep(20)
            try:
                ai = llm.invoke(messages_for_llm)
            except Exception:
                return {"messages": [AIMessage(content="⚠️ Rate limit reached. Please wait 20 seconds and try again.")]}
        else:
            logger.error("LLM error: %s", exc)
            return {"messages": [AIMessage(content=f"⚠️ There was a problem reaching the AI model. Details: {exc}")]}

    raw_content = (ai.content or "") if isinstance(ai.content, str) else ""
    if turn_log:
        turn_log.log_think(raw_content)

    tool_calls    = ai.tool_calls or []
    clean_content = _strip_think(raw_content) if isinstance(raw_content, str) else ""

    if turn_log:
        turn_log.log_step(step_num + 1, bool(tool_calls), len(clean_content))

    return {"messages": [AIMessage(
        content=clean_content,
        tool_calls=tool_calls,
        additional_kwargs=getattr(ai, "additional_kwargs", {}),
    )]}


def _nudge_node(state: OpsAgentState, config: RunnableConfig) -> dict:
    turn_log = config["configurable"].get("turn_log")
    if turn_log:
        turn_log.log_retry("think-only: nudging model")
    return {
        "messages": [HumanMessage(
            content="Please provide your answer now, either by calling a tool or responding directly."
        )],
        "think_only_retries": state["think_only_retries"] + 1,
    }


def _call_tools_node(state: OpsAgentState, config: RunnableConfig) -> dict:
    turn_log = config["configurable"].get("turn_log")

    last_ai: AIMessage | None = None
    for m in reversed(state["messages"]):
        if isinstance(m, AIMessage) and m.tool_calls:
            last_ai = m
            break
    if not last_ai:
        return {}

    step_num = sum(1 for m in state["messages"] if isinstance(m, AIMessage))
    ctx      = OpsContext.create(get_engine(), date_anchor=state["date_anchor"])
    tool_map = {t.name: t for t in make_ops_tools(ctx)}

    new_messages:    list[ToolMessage] = []
    new_log_entries: list[dict]        = []
    cache_updates:   dict              = {}

    for tc in last_ai.tool_calls:
        name    = str(tc.get("name") or "")
        args    = tc.get("args") or {}
        call_id = str(tc.get("id") or f"call_{len(state['tool_log']) + len(new_log_entries)}")

        tool_fn       = tool_map.get(name)
        log_entry: dict[str, Any] = {"tool": name, "args": args, "step": step_num}
        tool_call_log = turn_log.start_tool(step_num, name, args) if turn_log else None

        if not tool_fn:
            out: dict = {"error": f"Unknown tool: {name}", "ok": False}
            log_entry["ok"] = False
            if tool_call_log:
                tool_call_log.fail(Exception(f"Unknown tool: {name}"))
        else:
            try:
                out = tool_fn.invoke(args)
                log_entry["ok"]        = out.get("ok", True) if isinstance(out, dict) else True
                log_entry["row_count"] = out.get("row_count") if isinstance(out, dict) else None
                if tool_call_log:
                    tool_call_log.finish(out if isinstance(out, dict) else {})

                # Cache list results for multi-turn follow-ups
                if name in _OPS_CACHE_FIELDS and isinstance(out, dict):
                    cache_key, field = _OPS_CACHE_FIELDS[name]
                    rows = out.get(field) or []
                    if rows:
                        cache_updates[cache_key] = rows

            except Exception as exc:
                out = {"error": str(exc), "ok": False}
                log_entry["ok"] = False
                if tool_call_log:
                    tool_call_log.fail(exc)
                logger.error("Tool %s failed: %s", name, exc)

        new_messages.append(ToolMessage(
            tool_call_id=call_id,
            name=name,
            content=json.dumps(out, ensure_ascii=False, default=str),
        ))
        new_log_entries.append(log_entry)

    return {
        "messages":     new_messages,
        "tool_log":     state["tool_log"] + new_log_entries,
        "result_cache": cache_updates,
    }


def _route_after_llm(state: OpsAgentState) -> Literal["call_tools", "nudge", "__end__"]:
    last_ai: AIMessage | None = None
    for m in reversed(state["messages"]):
        if isinstance(m, AIMessage):
            last_ai = m
            break
    if last_ai is None:
        return "__end__"

    tool_calls = last_ai.tool_calls or []
    content    = last_ai.content   or ""

    if tool_calls:
        return "call_tools"
    if not content and state["think_only_retries"] < 1:
        return "nudge"
    return "__end__"


# ── Graph compilation (module-level singleton, MemorySaver checkpointer) ──────

_builder = StateGraph(OpsAgentState)
_builder.add_node("call_llm",   _call_llm_node)
_builder.add_node("nudge",      _nudge_node)
_builder.add_node("call_tools", _call_tools_node)
_builder.set_entry_point("call_llm")
_builder.add_conditional_edges(
    "call_llm",
    _route_after_llm,
    {"call_tools": "call_tools", "nudge": "nudge", "__end__": END},
)
_builder.add_edge("nudge",      "call_llm")
_builder.add_edge("call_tools", "call_llm")

_checkpointer = MemorySaver()
_graph = _builder.compile(checkpointer=_checkpointer)


# ── Shared turn setup ──────────────────────────────────────────────────────────

def _prepare_turn(
    question: str,
    date_anchor: dt.date,
    message_log: list[dict],
    result_cache: dict,
    agent_logger: AgentLogger,
    session_id: str | None,
    max_steps: int,
) -> tuple[dict, dict, str, Any]:
    is_new_session = not session_id
    if is_new_session:
        session_id = str(_uuid.uuid4())

    thread_id = f"ops:{session_id}"
    turn_log  = agent_logger.start_turn("FLEET", question, date_anchor)

    # KB RAG — bank process / error-code knowledge is useful for ops RCA too.
    kb = get_kb()
    kb_context = ""
    if kb:
        try:
            chunks = kb.search(query=question, n=4, min_score=0.30)
            kb_context = kb.format_context(chunks, max_chars=2500)
            if chunks:
                turn_log.log_kb(chunks)
        except Exception as exc:
            logger.warning("ops KB lookup failed: %s", exc)

    config = {
        "recursion_limit": max(25, max_steps * 4),
        "configurable": {"thread_id": thread_id, "turn_log": turn_log},
    }

    if is_new_session:
        prior_messages = _deserialise_messages(message_log)
        messages_for_state = prior_messages + [HumanMessage(content=question)]
        cache_for_state = dict(result_cache)
    else:
        messages_for_state = [HumanMessage(content=question)]
        cache_for_state    = {}

    initial_state: dict = {
        "messages":           messages_for_state,
        "result_cache":       cache_for_state,
        "tool_log":           [],
        "think_only_retries": 0,
        "date_anchor":        date_anchor,
        "kb_context":         kb_context,
    }
    return initial_state, config, session_id, turn_log


# ── Runner (blocking) ───────────────────────────────────────────────────────────

def run_ops_agent(
    question: str,
    date_anchor: dt.date | None = None,
    message_log: list[dict] | None = None,
    result_cache: dict[str, list[dict]] | None = None,
    agent_logger: AgentLogger | None = None,
    max_steps: int = 8,
    session_id: str | None = None,
) -> tuple[str, list[str], list[dict], list[dict], dict, str]:
    """
    Run one turn of the ops agent (blocking).

    Returns: (answer_text, follow_ups, tool_log, new_message_log, updated_cache, session_id)
    """
    date_anchor  = date_anchor or get_data_anchor(get_engine())
    message_log  = message_log or []
    result_cache = result_cache or {}
    agent_logger = agent_logger or AgentLogger()

    try:
        initial_state, config, session_id, turn_log = _prepare_turn(
            question, date_anchor, message_log, result_cache, agent_logger, session_id, max_steps,
        )
        result = _graph.invoke(initial_state, config=config)
    except Exception as exc:
        logger.error("Ops graph invocation error: %s", exc, exc_info=True)
        return (
            f"⚠️ There was a problem running the ops agent. Details: {exc}",
            [], [], [], {}, session_id or str(_uuid.uuid4()),
        )

    final_text = ""
    for m in reversed(result["messages"]):
        if isinstance(m, AIMessage) and m.content:
            final_text = m.content
            break
    if not final_text:
        final_text = "I queried the fleet data but couldn't form a final answer. Please rephrase or be more specific."

    final_text, follow_ups = _extract_follow_ups(final_text)
    tool_log = result.get("tool_log", [])
    turn_log.finish(final_text, tool_log)

    new_ai_msgs = [m for m in result["messages"] if isinstance(m, AIMessage) and m.content]
    new_message_log = _serialise_messages(new_ai_msgs[-1:]) if new_ai_msgs else []

    return final_text, follow_ups, tool_log, new_message_log, result.get("result_cache", {}), session_id


# ── Runner (streaming) ───────────────────────────────────────────────────────────

async def run_ops_agent_stream(
    question: str,
    date_anchor: dt.date | None = None,
    message_log: list[dict] | None = None,
    result_cache: dict | None = None,
    agent_logger: AgentLogger | None = None,
    max_steps: int = 8,
    session_id: str | None = None,
):
    """
    Async generator yielding SSE event dicts:
      {"type":"tool",   "name": "<tool_name>"}
      {"type":"answer", "text": "...", "follow_ups": [...]}
      {"type":"done",   "session_id": "...", "tool_sources": [...]}
      {"type":"error",  "message": "..."}
    """
    date_anchor  = date_anchor or get_data_anchor(get_engine())
    message_log  = message_log or []
    result_cache = result_cache or {}
    agent_logger = agent_logger or AgentLogger()

    try:
        initial_state, config, session_id, turn_log = _prepare_turn(
            question, date_anchor, message_log, result_cache, agent_logger, session_id, max_steps,
        )
    except Exception as exc:
        logger.error("Ops stream setup error: %s", exc, exc_info=True)
        yield {"type": "error", "message": str(exc)}
        yield {"type": "done", "session_id": session_id or str(_uuid.uuid4()), "tool_sources": []}
        return

    final_text   = ""
    tool_sources: list[str] = []

    try:
        async for update in _graph.astream(initial_state, config=config, stream_mode="updates"):
            for node_name, node_output in update.items():
                if node_name == "call_tools":
                    for msg in node_output.get("messages", []):
                        if isinstance(msg, ToolMessage):
                            tool_sources.append(msg.name)
                            yield {"type": "tool", "name": msg.name}
                elif node_name == "call_llm":
                    for msg in node_output.get("messages", []):
                        if isinstance(msg, AIMessage) and msg.content and not msg.tool_calls:
                            clean_text, chips = _extract_follow_ups(msg.content)
                            final_text = clean_text
                            yield {"type": "answer", "text": final_text, "follow_ups": chips}
    except Exception as exc:
        import traceback
        logger.error("Ops streaming error: %s\n%s", exc, traceback.format_exc())
        yield {"type": "error", "message": str(exc)}

    turn_log.finish(final_text, [{"tool": t} for t in tool_sources])
    yield {"type": "done", "session_id": session_id, "tool_sources": list(dict.fromkeys(tool_sources))}
