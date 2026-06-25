"""
topology_seed.py — Seed the SYSTEM TOPOLOGY GRAPH for the DUX IQ Ops Agent.

This is what turns the agent from a *reporting* tool into a *system-aware* one.
Instead of only querying outcome tables, the agent can now traverse a directed
dependency graph: who calls whom, what breaks what, and how a failure propagates
from a card network all the way down to a single terminal.

Two tables:
  ops_topology_nodes  — every meaningful component (external callers, load
                        balancers, microservices, switch, circuits, infra).
  ops_topology_edges  — directed dependencies, each carrying the FAILURE
                        SEMANTICS: what response code propagates along it, what
                        the blast radius is, and which runbook addresses it.

DESIGN CONTRACT — identifiers join to the EXISTING ops tables
-------------------------------------------------------------
Every node_id / owner_ref / network_circuit / metrics_table below was authored
against the LIVE duxiq_local database (not the older seed scripts), so the agent
can chain:

    topology  →  ops_network_status   (circuit health)
              →  ops_ownership_map     (who to call)
              →  ops_runbooks          (what to do)
              →  ops_incidents         (has this happened before?)
              →  ops_isg_pg_metrics / ops_switch_events / ops_kafka_lag / ...

The access-log HTTP service names (saleservice, upiservice, erpservice, TMS,
enc …) are carried on each node as `http_service` + `upstream_ports`, so the
graph is the bridge between the raw API gateway log and the ops data model.

Run from project root:
    python Seed_scripts/topology_seed.py
"""
from __future__ import annotations

import os
from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/duxiq_local",
)
engine = create_engine(DATABASE_URL)


# ═══════════════════════════════════════════════════════════════════════════
# NODES
#   (node_id, display_name, layer, node_kind, http_service, lb_ports,
#    upstream_ports, pod_count, owner_ref, network_circuit, metrics_table,
#    criticality, notes)
#
#   layer:        external | device | gateway | service | switch | network |
#                 infra | datastore | batch
#   criticality:  TIER0 (fleet-wide payment stop if down)
#                 TIER1 (major degradation)
#                 TIER2 (localized / async impact)
#   owner_ref:    EXACT ops_ownership_map.component_id  (NULL if none)
#   network_circuit: EXACT ops_network_status.circuit_name (NULL if none)
#   metrics_table: ops_ table carrying live signal for this node (NULL if none)
# ═══════════════════════════════════════════════════════════════════════════

NODES = [
    # ── External callers & card networks ──────────────────────────────────
    ("NPCI",            "NPCI (UPI / RuPay network)",       "external", "card_network",  None,          None,   None,        None, None,                 "NPCI-UPI-MUM",        "ops_network_status",  "TIER0", "National Payments Corp. Authorises UPI + RuPay. Sends async UPI callbacks into LB-8444."),
    ("VISA-NET",        "VISA VisaNet",                     "external", "card_network",  None,          None,   None,        None, None,                 "VISA-MUM-PRIMARY",    "ops_network_status",  "TIER0", "Visa issuer/authorisation network. Reached via ISG-PG-VISA → ACQ-SWITCH → VISA circuits."),
    ("MASTERCARD-NET",  "Mastercard Banknet",               "external", "card_network",  None,          None,   None,        None, None,                 "MC-MUM-PRIMARY",      "ops_network_status",  "TIER0", "Mastercard authorisation network."),
    ("RUPAY-NET",       "RuPay (NPCI) network",             "external", "card_network",  None,          None,   None,        None, None,                 "RUPAY-MUM-PRIMARY",   "ops_network_status",  "TIER1", "RuPay card network, operated by NPCI."),
    ("AMEX-NET",        "American Express network",         "external", "card_network",  None,          None,   None,        None, None,                 "AMEX-MUM",            "ops_network_status",  "TIER2", "Amex direct authorisation."),
    ("MERCHANT-ERP",    "Merchant ERP systems",             "external", "ext_client",    "erpservice",  None,   None,        None, None,                 None,                  None,                  "TIER2", "External merchant ERP/billing systems polling txn status (/erpservice/ERP/CheckStatus). ~448K calls/day from merchant data centres."),
    ("SETTLEMENT-SFTP-BANK", "Bank settlement SFTP",        "external", "ext_endpoint",  None,          None,   None,        None, None,                 "SETTLEMENT-SFTP-BANK", "ops_network_status", "TIER1", "Bank file-transfer endpoint the settlement batch pushes credit files to."),

    # ── Device fleet ──────────────────────────────────────────────────────
    ("POS-FLEET",       "POS terminal fleet",               "device",   "terminal",      None,          None,   None,        None, "Mumbai Fleet",       None,                  "tid_master",          "TIER1", "Card + UPI POS terminals (okhttp client). Health in soundbox_health_log; txns in pos_transaction_details."),
    ("SOUNDBOX-FLEET",  "Soundbox fleet",                   "device",   "soundbox",      None,          None,   None,        None, "Mumbai Fleet",       None,                  "soundbox_health_log", "TIER2", "Audio payment-confirmation devices. Poll TMS for health; receive payment notifications over MQTT."),

    # ── API gateway / load balancers ──────────────────────────────────────
    ("LB-8443",         "API gateway — terminal-facing (8443)", "gateway", "load_balancer", "nginx",    "8443", None,        None, None,                 None,                  "ops_nginx_metrics",   "TIER0", "Nginx LB for terminal traffic: saleservice, upiservice, reportservice, TMS. ~2.7M req/day. HTTP metrics in ops_nginx_metrics; notable events in ops_logs(source=nginx)."),
    ("LB-8444",         "API gateway — callback-facing (8444)", "gateway", "load_balancer", "nginx",    "8444", None,        None, None,                 None,                  "ops_nginx_metrics",   "TIER0", "Nginx LB for inbound callbacks: NPCI UpiCallback + merchant ERP status. ~1.4M+ req/day."),
    ("LB-8447",         "API gateway — soundbox-facing (8447)", "gateway", "load_balancer", "nginx",    "8447", None,        None, None,                 None,                  "ops_nginx_metrics",   "TIER1", "Nginx LB for soundbox/TMS traffic: SBHealthStatus, SBDisConnectivityLog, notification acks."),
    ("LB-8449",         "API gateway — crypto-facing (8449)",   "gateway", "load_balancer", "nginx",    "8449", None,        None, None,                 None,                  "ops_nginx_metrics",   "TIER0", "Nginx LB fronting the encryption/HSM proxy (enc)."),

    # ── Application microservices ─────────────────────────────────────────
    ("saleservice",     "Sale service",                     "service",  "microservice",  "saleservice",      "8443", "8023,8024", 2,  "saleservice",        None,                  "pos_transaction_details", "TIER0", "Processes card + UPI sale auth. Encrypts PAN/PIN via enc, routes auth via ISG-MMS-GATEWAY."),
    ("upiservice",      "UPI service",                      "service",  "microservice",  "upiservice",       "8443,8444", "8011,8022", 2, "upiservice",         None,                  "ops_isg_pg_metrics",  "TIER0", "QR generation, UPI auth, and NPCI CallBackUPI handler. Produces to Kafka upi-callback-events."),
    ("erpservice",      "ERP integration service",          "service",  "microservice",  "erpservice",       "8444", "8011,8022", 2,  None,                 None,                  None,                  "TIER2", "Serves merchant ERP status checks. Shares pods with upiservice (8011/8022)."),
    ("reportservice",   "Report service",                   "service",  "microservice",  "reportservice",    "8443", "8015,8018", 2,  None,                 None,                  None,                  "TIER2", "Batch summaries, detail/receipt reports. Read-heavy on Postgres."),
    ("settlementservice","Settlement service",              "service",  "microservice",  "settlementservice","8443", "8019",      1,  "settlementservice",  None,                  "settlement_details",  "TIER1", "Online settlement endpoint; the heavy lifting is the DAILY_SETTLEMENT_BATCH job."),
    ("reversalservice", "Reversal service",                 "service",  "microservice",  "reversalservice",  "8443", "8020",      1,  None,                 None,                  None,                  "TIER1", "Handles auth reversals / voids."),
    ("enc",             "Encryption / HSM proxy",           "service",  "hsm_proxy",     "enc",              "8449", "9003",      None, "enc",               None,                  None,                  "TIER0", "PAN/PIN block encryption via HSM. HARD dependency for ALL card auth — if down, card sales fail instantly (no timeout)."),
    ("DUX-CONNECT-TMS", "DUX Connect TMS",                  "service",  "microservice",  "TMS",              "8443,8447", "8201,8202,8203,8204,8205,8211,8221,8222,8223", 8, "DUX-CONNECT-TMS", None, "ops_tms_events",      "TIER1", "Terminal Management System: soundbox health ingest, login/provisioning, firmware/config push."),
    ("soundboxmgmt",    "Soundbox management service",      "service",  "microservice",  "soundboxmanagementservice", "8447", "8015", 1, None,                 None,                  "ops_mqtt_delivery",   "TIER2", "Handles soundbox notification acknowledgements (SB_Notification_Ack)."),
    ("dux-core-api",    "DUX core API",                     "service",  "microservice",  "api",              "8443", "8231,8232,8233,8234,8235,8236", 6, None,           None,                  None,                  "TIER1", "Core API + APK/firmware CRC download. 6 pods."),
    ("ISG-MMS-GATEWAY", "ISG MMS gateway",                  "service",  "auth_gateway",  None,               None,   None,        None, "ISG-MMS-GATEWAY",    None,                  None,                  "TIER0", "Merchant-management switching gateway. All auth requests fan out from here to the per-scheme ISG payment gateways."),
    ("HPY-DCC-ENGINE",  "HPY DCC / EMI engine",             "service",  "microservice",  None,               None,   None,        None, "HPY-DCC-ENGINE",     None,                  "ops_emi_dcc_events",  "TIER2", "Dynamic Currency Conversion + EMI installment engine. Stale forex cache → DCC failures (RBK-009)."),

    # ── ISG payment-gateway endpoints (per scheme) ────────────────────────
    ("ISG-PG-VISA-PRIMARY",   "ISG PG — VISA primary",      "service",  "payment_gateway", None,            None,   None,        None, "ISG-PG-VISA-PRIMARY", None,                 "ops_isg_pg_metrics",  "TIER0", "ICICI-VISA-PRIMARY PG endpoint. p99 latency spike here → code-91 timeouts even when switch is healthy."),
    ("ISG-PG-VISA-SECONDARY", "ISG PG — VISA secondary",    "service",  "payment_gateway", None,            None,   None,        None, None,                  None,                  "ops_isg_pg_metrics",  "TIER1", "ICICI-VISA-SECONDARY PG endpoint — failover for VISA primary."),
    ("ISG-PG-MC-PRIMARY",     "ISG PG — Mastercard primary","service",  "payment_gateway", None,            None,   None,        None, None,                  None,                  "ops_isg_pg_metrics",  "TIER1", "ICICI-MC-PRIMARY PG endpoint."),
    ("ISG-PG-RUPAY-PRIMARY",  "ISG PG — RuPay primary",     "service",  "payment_gateway", None,            None,   None,        None, None,                  None,                  "ops_isg_pg_metrics",  "TIER1", "ICICI-RUPAY-PRIMARY PG endpoint."),
    ("ISG-PG-UPI-PRIMARY",    "ISG PG — UPI primary",       "service",  "payment_gateway", None,            None,   None,        None, None,                  None,                  "ops_isg_pg_metrics",  "TIER0", "ICICI-UPI-PRIMARY PG endpoint."),
    ("ISG-PG-AMEX-PRIMARY",   "ISG PG — Amex primary",      "service",  "payment_gateway", None,            None,   None,        None, None,                  None,                  "ops_isg_pg_metrics",  "TIER2", "ICICI-AMEX-PRIMARY PG endpoint."),

    # ── Acquiring switch ──────────────────────────────────────────────────
    ("ACQ-SWITCH-DR",   "Acquiring switch (Lyra)",          "switch",   "payment_switch", None,             None,   None,        None, "ACQ-SWITCH-DR",      "ACQ-SWITCH-DR",       "ops_switch_events",   "TIER0", "Core acquiring switch. Physical nodes: SWITCH-MUM-01/02, SWITCH-DEL-01/02, SWITCH-BLR-01, SWITCH-CHN-01/02, SWITCH-HYD-01, SWITCH-KOL-01. Makes routing decisions; holds circuit breakers per scheme."),

    # ── Card-scheme circuits (switch ↔ network) ───────────────────────────
    ("VISA-MUM-PRIMARY",   "VISA circuit — Mumbai primary",   "network", "circuit", None, None, None, None, "VISA-MUM-PRIMARY",  "VISA-MUM-PRIMARY",   "ops_network_status", "TIER0", "Primary VISA auth circuit (SWITCH-MUM-01). Degradation here is the classic code-91 source."),
    ("VISA-MUM-SECONDARY", "VISA circuit — Mumbai secondary", "network", "circuit", None, None, None, None, None,               "VISA-MUM-SECONDARY", "ops_network_status", "TIER1", "Secondary VISA circuit; carries failover/overflow traffic."),
    ("VISA-DEL-PRIMARY",   "VISA circuit — Delhi primary",    "network", "circuit", None, None, None, None, "VISA-DEL-PRIMARY",  "VISA-DEL-PRIMARY",   "ops_network_status", "TIER1", "Delhi VISA circuit (SWITCH-DEL-01)."),
    ("MC-BLR-PRIMARY",     "MC circuit — Bangalore primary",  "network", "circuit", None, None, None, None, "MC-BLR-PRIMARY",    "MC-BLR-PRIMARY",     "ops_network_status", "TIER1", "Mastercard Bangalore circuit (SWITCH-BLR-01)."),
    ("MC-MUM-PRIMARY",     "MC circuit — Mumbai primary",     "network", "circuit", None, None, None, None, None,                "MC-MUM-PRIMARY",     "ops_network_status", "TIER1", "Mastercard Mumbai circuit (no dedicated ownership row; see Switch Operations)."),
    ("RUPAY-MUM-PRIMARY",  "RuPay circuit — Mumbai primary",  "network", "circuit", None, None, None, None, "RUPAY-MUM-PRIMARY", "RUPAY-MUM-PRIMARY",  "ops_network_status", "TIER1", "RuPay Mumbai circuit (SWITCH-MUM-01)."),
    ("NPCI-UPI-CHN",       "NPCI UPI circuit — Chennai",      "network", "circuit", None, None, None, None, "NPCI-UPI-CHN",      "NPCI-UPI-CHN",       "ops_network_status", "TIER1", "NPCI UPI circuit (SWITCH-CHN-01/02)."),
    ("NPCI-UPI-MUM",       "NPCI UPI circuit — Mumbai",       "network", "circuit", None, None, None, None, None,               "NPCI-UPI-MUM",       "ops_network_status", "TIER1", "NPCI UPI circuit — Mumbai."),
    ("AMEX-MUM",           "Amex circuit — Mumbai",           "network", "circuit", None, None, None, None, None,               "AMEX-MUM",           "ops_network_status", "TIER2", "Amex Mumbai circuit."),

    # ── Messaging / infra ─────────────────────────────────────────────────
    ("KAFKA",           "Kafka event bus",                  "infra",    "message_queue", None,              None,   None,        None, "KAFKA",             None,                  "ops_kafka_lag",       "TIER1", "Async backbone. Topics: upi-callback-events, pos-txn-events, heartbeat-events, settlement-batch-results, upi-settlement-advice, payment-audit-events."),
    ("MQTT-BROKER-PRIMARY", "MQTT broker",                  "infra",    "message_broker", None,             None,   None,        None, "MQTT-BROKER-PRIMARY", "MQTT-BROKER-PRIMARY", "ops_mqtt_delivery",  "TIER1", "Delivers payment-confirmation notifications to soundboxes. Fed by merchant-notification-svc off Kafka."),
    ("REDIS",           "Redis cache / retry buffer",       "infra",    "cache",         None,              None,   None,        None, "REDIS",             None,                  "ops_db_health",       "TIER1", "Notification retry buffer + session cache. Pool exhaustion stalls the callback re-delivery loop."),
    ("SMS-GATEWAY",     "SMS / OTP gateway",                "infra",    "sms_gateway",   None,              None,   None,        None, "SMS-GATEWAY",       None,                  "ops_sms_delivery",    "TIER2", "Sends merchant OTP + incident SMS. Congestion → OTP delivery delays (RBK-010)."),
    ("NAC",             "Network Access Control",           "infra",    "nac",           None,              None,   None,        None, "NAC",               None,                  "ops_nac_events",      "TIER2", "Terminal network session control. Bulk session expiry → mass terminal re-auth (RBK-011)."),

    # ── Datastore ─────────────────────────────────────────────────────────
    ("POSTGRES-PRIMARY","PostgreSQL — primary",             "datastore","database",      None,              None,   None,        None, "POSTGRES-PRIMARY",  None,                  "ops_db_health",       "TIER0", "System of record: transactions, settlements, terminal/merchant master. Replica feeds reportservice reads."),

    # ── Batch jobs ────────────────────────────────────────────────────────
    ("DAILY_SETTLEMENT_BATCH", "Daily settlement batch",    "batch",    "batch_job",     None,              None,   None,        None, "DAILY_SETTLEMENT_BATCH", None,             "ops_batch_jobs",      "TIER1", "Runs 01:30 IST. Reads Postgres txns, computes MDR/GST, pushes credit file to bank SFTP. SLA: done by 05:00."),
    ("DAILY_RECON_PIPELINE",   "Daily recon pipeline",      "batch",    "batch_job",     None,              None,   None,        None, "DAILY_RECON_PIPELINE", None,               "ops_batch_jobs",      "TIER2", "Runs 03:00 IST. Matches switch records vs settlement. Consumes upi-settlement-advice."),
    ("CALLBACK_REDELIVERY_JOB","Callback re-delivery job",  "batch",    "batch_job",     None,              None,   None,        None, "CALLBACK_REDELIVERY_JOB", None,            "ops_batch_jobs",      "TIER2", "Re-drains stuck UPI callbacks after a Kafka/MQTT backlog (RBK-007 ghost-payment recovery)."),
    ("TERMINAL_HEARTBEAT_SWEEP","Terminal heartbeat sweep", "batch",    "batch_job",     None,              None,   None,        None, "TERMINAL_HEARTBEAT_SWEEP", None,           "ops_batch_jobs",      "TIER2", "Flags terminals with no heartbeat for field dispatch (RBK-005/RBK-008)."),
]


# ═══════════════════════════════════════════════════════════════════════════
# EDGES — directed dependencies with FAILURE SEMANTICS
#   (caller, callee, protocol, call_type, typical_volume, propagates_code,
#    failure_mode, blast_radius, runbook_ref)
#
#   Semantics:  caller DEPENDS ON callee.  If `callee` degrades, `caller` feels
#               the failure_mode.  Blast radius walks UP the caller chain.
#   propagates_code: the ISO-8583 response code that appears at the terminal
#                    when THIS edge breaks (NULL = hard failure / no code).
# ═══════════════════════════════════════════════════════════════════════════

EDGES = [
    # ── Card sale path ────────────────────────────────────────────────────
    ("POS-FLEET", "LB-8443", "HTTP", "sync", "~123K sales/day", None,
     "If LB-8443 is unreachable, terminals cannot reach any service — sales, reports, QR all fail.",
     "Entire terminal fleet on the affected LB.", None),
    ("LB-8443", "saleservice", "HTTP", "sync", "123K/day", None,
     "All saleservice pods down → no card/UPI sale processing.",
     "All card + UPI sales fleet-wide.", None),
    ("saleservice", "LB-8449", "HTTP", "sync", "per card txn", None,
     "Crypto LB (8449) unreachable → saleservice cannot reach the HSM → card auth fails.",
     "Every card transaction fleet-wide. UPI unaffected (no PAN).", None),
    ("LB-8449", "enc", "HTTP", "sync", "per card txn", None,
     "enc/HSM unreachable → PAN/PIN cannot be encrypted → card auth fails INSTANTLY (hard fail, not a timeout).",
     "Every card transaction fleet-wide. UPI unaffected (no PAN).", None),
    ("saleservice", "ISG-MMS-GATEWAY", "HTTP", "sync", "per auth", "91",
     "ISG-MMS-GATEWAY degraded → auth requests cannot be routed to any scheme PG → code-91 timeouts.",
     "All card + UPI authorisations.", "RBK-001"),
    ("saleservice", "HPY-DCC-ENGINE", "HTTP", "sync", "DCC/EMI txns only", None,
     "DCC engine stale/down → DCC + EMI transactions fail or fall back to base currency.",
     "International-card DCC + EMI transactions only.", "RBK-009"),
    ("ISG-MMS-GATEWAY", "ISG-PG-VISA-PRIMARY", "HTTP", "sync", "VISA auths", "91",
     "VISA PG p99 latency spike (>500ms) → auth timeouts surface as code-91 even if the switch is healthy.",
     "All VISA card transactions.", "RBK-001"),
    ("ISG-MMS-GATEWAY", "ISG-PG-VISA-SECONDARY", "HTTP", "sync", "VISA failover", "91",
     "VISA failover PG degraded → no headroom when primary is also stressed → code-91 with no fallback path.",
     "VISA transactions during a primary-PG failover.", "RBK-001"),
    ("ISG-PG-VISA-SECONDARY", "ACQ-SWITCH-DR", "TCP", "sync", "VISA failover", "91",
     "Switch routing failure on the failover path → VISA failover auth cannot reach the network → code-91.",
     "VISA failover traffic.", "RBK-002"),
    ("ISG-MMS-GATEWAY", "ISG-PG-MC-PRIMARY", "HTTP", "sync", "MC auths", "91",
     "Mastercard PG degraded → MC auth timeouts (code-91) or routing failures (code-05).",
     "All Mastercard transactions.", "RBK-006"),
    ("ISG-MMS-GATEWAY", "ISG-PG-RUPAY-PRIMARY", "HTTP", "sync", "RuPay auths", "91",
     "RuPay PG degraded → RuPay auth timeouts.",
     "All RuPay card transactions.", "RBK-001"),
    ("ISG-MMS-GATEWAY", "ISG-PG-AMEX-PRIMARY", "HTTP", "sync", "Amex auths", "91",
     "Amex PG degraded → Amex auth timeouts.",
     "Amex transactions only.", "RBK-001"),
    ("ISG-PG-VISA-PRIMARY", "ACQ-SWITCH-DR", "TCP", "sync", "VISA auths", "91",
     "Switch routing failure → PG cannot reach VISA circuit → code-91.",
     "All VISA (and any scheme on the same switch node).", "RBK-002"),
    ("ISG-PG-MC-PRIMARY", "ACQ-SWITCH-DR", "TCP", "sync", "MC auths", "91",
     "Switch routing failure → MC PG cannot reach the network → code-91.",
     "All Mastercard via switch.", "RBK-002"),
    ("ISG-PG-RUPAY-PRIMARY", "ACQ-SWITCH-DR", "TCP", "sync", "RuPay auths", "91",
     "Switch routing failure → RuPay PG cannot reach the network → code-91.",
     "All RuPay via switch.", "RBK-002"),
    ("ISG-PG-UPI-PRIMARY", "ACQ-SWITCH-DR", "TCP", "sync", "UPI auths", "91",
     "Switch routing failure → UPI PG cannot reach NPCI → code-91.",
     "All UPI via switch.", "RBK-002"),
    ("ISG-PG-AMEX-PRIMARY", "ACQ-SWITCH-DR", "TCP", "sync", "Amex auths", "91",
     "Switch routing failure → Amex PG cannot reach the network → code-91.",
     "All Amex via switch.", "RBK-002"),

    # ── Switch ↔ circuit ↔ network ────────────────────────────────────────
    ("ACQ-SWITCH-DR", "VISA-MUM-PRIMARY", "TCP", "sync", "VISA Mumbai", "91",
     "Circuit DEGRADED → auth requests to VISA host time out after 8s → circuit breaker opens → code-91 spike.",
     "All VISA card transactions routed through Mumbai (the classic INC-2026-0412 scenario).", "RBK-001,RBK-002"),
    ("ACQ-SWITCH-DR", "VISA-DEL-PRIMARY", "TCP", "sync", "VISA Delhi", "91",
     "Delhi VISA circuit degraded → auth timeouts → code-91.",
     "VISA transactions routed through Delhi.", "RBK-001,RBK-002"),
    ("ACQ-SWITCH-DR", "MC-BLR-PRIMARY", "TCP", "sync", "MC Bangalore", "05",
     "BIN routing conflict / circuit issue → code-05 'do not honour' or code-91.",
     "Mastercard transactions in the south region.", "RBK-006"),
    ("ACQ-SWITCH-DR", "MC-MUM-PRIMARY", "TCP", "sync", "MC Mumbai", "91",
     "Mumbai MC circuit degraded → auth timeouts → code-91.",
     "Mastercard Mumbai transactions.", "RBK-002"),
    ("ACQ-SWITCH-DR", "RUPAY-MUM-PRIMARY", "TCP", "sync", "RuPay Mumbai", "91",
     "Mumbai RuPay circuit degraded → auth timeouts → code-91.",
     "RuPay transactions via Mumbai.", "RBK-002"),
    ("ACQ-SWITCH-DR", "AMEX-MUM", "TCP", "sync", "Amex Mumbai", "91",
     "Mumbai Amex circuit degraded → auth timeouts → code-91.",
     "Amex transactions via Mumbai.", "RBK-002"),
    ("VISA-MUM-PRIMARY", "VISA-NET", "TCP", "sync", "VISA auths", "91",
     "VisaNet issuer-side outage → 'issuer inoperative' code-91 regardless of acquirer health.",
     "All VISA transactions for affected issuers.", "RBK-001"),
    ("VISA-DEL-PRIMARY", "VISA-NET", "TCP", "sync", None, "91",
     "VisaNet outage reached via the Delhi circuit → code-91.", "VISA via Delhi.", "RBK-001"),
    ("VISA-MUM-SECONDARY", "VISA-NET", "TCP", "sync", None, "91",
     "VisaNet outage reached via the Mumbai failover circuit → code-91.", "VISA failover.", "RBK-001"),
    ("MC-BLR-PRIMARY", "MASTERCARD-NET", "TCP", "sync", None, "91",
     "Banknet outage reached via Bangalore → code-91.", "MC via Bangalore.", "RBK-006"),
    ("MC-MUM-PRIMARY", "MASTERCARD-NET", "TCP", "sync", None, "91",
     "Banknet outage reached via Mumbai → code-91.", "MC via Mumbai.", "RBK-002"),
    ("RUPAY-MUM-PRIMARY", "RUPAY-NET", "TCP", "sync", None, "91",
     "RuPay network outage reached via Mumbai → code-91.", "RuPay via Mumbai.", "RBK-002"),
    ("AMEX-MUM", "AMEX-NET", "TCP", "sync", None, "91",
     "Amex network outage reached via Mumbai → code-91.", "Amex via Mumbai.", "RBK-002"),

    # ── UPI sale path ─────────────────────────────────────────────────────
    ("LB-8443", "upiservice", "HTTP", "sync", "274K QR/day", None,
     "upiservice down → no QR generation, no UPI auth.",
     "All UPI/QR transactions fleet-wide.", None),
    ("upiservice", "ISG-PG-UPI-PRIMARY", "HTTP", "sync", "UPI auths", "91",
     "UPI PG degraded → UPI auth timeouts.",
     "All UPI transactions.", "RBK-007"),
    ("ISG-PG-UPI-PRIMARY", "NPCI-UPI-MUM", "TCP", "sync", "UPI Mumbai", "91",
     "Mumbai NPCI UPI circuit degraded → UPI auth timeouts → code-91.",
     "UPI via NPCI Mumbai circuit.", "RBK-007"),
    ("ACQ-SWITCH-DR", "NPCI-UPI-CHN", "TCP", "sync", "UPI Chennai", "91",
     "NPCI UPI circuit degraded → QR payment success rate drops (INC-2026-0405).",
     "UPI transactions in the south region.", "RBK-007"),
    ("ACQ-SWITCH-DR", "NPCI-UPI-MUM", "TCP", "sync", "UPI Mumbai", "91",
     "Mumbai NPCI UPI circuit degraded → UPI auth timeouts.",
     "UPI transactions via Mumbai.", "RBK-007"),
    ("NPCI-UPI-CHN", "NPCI", "TCP", "sync", None, "91",
     "NPCI core outage reached via Chennai → UPI declines.", "UPI to NPCI (Chennai).", "RBK-007"),
    ("NPCI-UPI-MUM", "NPCI", "TCP", "sync", None, "91",
     "NPCI core outage reached via Mumbai → UPI declines.", "UPI to NPCI (Mumbai).", "RBK-007"),
    ("RUPAY-MUM-PRIMARY", "NPCI", "TCP", "sync", None, "91",
     "RuPay is NPCI-operated; NPCI outage → RuPay declines.", "RuPay is NPCI-operated.", None),

    # ── UPI callback / merchant-notification path (async) ─────────────────
    ("NPCI", "LB-8444", "HTTP", "async", "1.43M callbacks/day", None,
     "If LB-8444 is down, NPCI UPI callbacks are not received → payments succeed at NPCI but DUX never confirms them → 'ghost payments'.",
     "All UPI payment confirmations.", "RBK-007"),
    ("LB-8444", "upiservice", "HTTP", "async", "1.43M/day", None,
     "CallBackUPI handler unavailable → callbacks dropped → ghost payments.",
     "All UPI confirmations.", "RBK-007"),
    ("upiservice", "KAFKA", "Kafka", "async", "upi-callback-events", None,
     "Producing to Kafka fails or consumer merchant-notification-svc lags → notifications queue up.",
     "Merchant payment notifications (soundbox announcements) delayed.", "RBK-007"),
    ("KAFKA", "REDIS", "TCP", "async", "retry buffer", None,
     "Redis pool exhaustion → callback retries cannot buffer → re-delivery loop stalls, lag grows.",
     "UPI callback re-delivery; notification backlog.", "RBK-007"),
    ("KAFKA", "MQTT-BROKER-PRIMARY", "Kafka", "async", "merchant-notification-svc", None,
     "Kafka consumer lag > 1000 → MQTT broker receives notifications late → soundbox does not announce the payment.",
     "Soundbox payment-confirmation announcements; merchant 'payment not received' complaints.", "RBK-007"),
    ("MQTT-BROKER-PRIMARY", "SOUNDBOX-FLEET", "MQTT", "fire_and_forget", "per payment", None,
     "MQTT broker down → soundboxes never get the announcement even though the payment succeeded.",
     "All soundbox audio confirmations fleet-wide.", "RBK-007"),

    # ── Merchant ERP status path ──────────────────────────────────────────
    ("MERCHANT-ERP", "LB-8444", "HTTP", "sync", "448K/day", None,
     "ERP status endpoint slow/down → merchant back-office shows stale 'payment pending' even when settled.",
     "Merchant ERP/reconciliation systems.", None),
    ("LB-8444", "erpservice", "HTTP", "sync", "448K/day", None,
     "erpservice down → merchant ERPs cannot poll txn status.",
     "Merchant back-office integrations.", None),
    ("erpservice", "POSTGRES-PRIMARY", "TCP", "sync", "status reads", None,
     "DB read latency → ERP status checks slow/time out.",
     "ERP status polling.", None),

    # ── Soundbox health path ──────────────────────────────────────────────
    ("SOUNDBOX-FLEET", "LB-8447", "HTTP", "sync", "403K health/day", None,
     "LB-8447 down → soundboxes cannot report health or receive TMS config.",
     "Soundbox health visibility goes dark.", None),
    ("LB-8447", "DUX-CONNECT-TMS", "HTTP", "sync", "403K/day", None,
     "TMS down → SBHealthStatus + SBDisConnectivityLog not ingested → blind to device health; firmware/config pushes blocked.",
     "Fleet health monitoring + provisioning.", "RBK-011"),
    ("DUX-CONNECT-TMS", "KAFKA", "Kafka", "async", "heartbeat-events", None,
     "heartbeat-events consumer (device-health-svc) lag → soundbox_health_log goes stale.",
     "Device health dashboards lag reality.", None),
    ("LB-8447", "soundboxmgmt", "HTTP", "sync", "193K acks/day", None,
     "Notification-ack handler down → cannot confirm soundbox received notifications.",
     "Soundbox delivery confirmation.", None),
    ("DUX-CONNECT-TMS", "POS-FLEET", "HTTP", "async", "FIRMWARE/CONFIG push", None,
     "Bad firmware/config push → terminals may fail post-update (see ops_tms_events + ops_deployments).",
     "Terminals in the targeted push batch.", "RBK-011"),

    # ── NAC (network access control) session path ─────────────────────────
    ("NAC", "DUX-CONNECT-TMS", "internal", "async", "config sync", None,
     "A bad TMS CONFIG_PUSH propagates to NAC and triggers a bulk SESSION_EXPIRED across terminals.",
     "NAC terminal session state.", "RBK-011"),
    ("POS-FLEET", "NAC", "internal", "sync", "session auth", None,
     "NAC bulk SESSION_EXPIRED → terminals must re-authenticate and drop offline together "
     "(distinct from MQTT/power disconnect — different fix).",
     "Terminal fleet network sessions.", "RBK-011"),

    # ── Settlement / recon path ───────────────────────────────────────────
    ("DAILY_SETTLEMENT_BATCH", "POSTGRES-PRIMARY", "TCP", "batch", "nightly", None,
     "DB unavailable at 01:30 → settlement batch cannot read txns → batch FAILS → merchant credits delayed.",
     "All merchants expecting T+1 credit (the INC-2026-0413 pattern).", "RBK-003"),
    ("DAILY_SETTLEMENT_BATCH", "SETTLEMENT-SFTP-BANK", "SFTP", "batch", "nightly file", None,
     "Bank SFTP endpoint down → credit file not delivered → settlement stuck even if computed.",
     "All merchant settlements for the cycle.", "RBK-003"),
    ("DAILY_SETTLEMENT_BATCH", "KAFKA", "Kafka", "async", "settlement-batch-results", None,
     "settlement-batch-results not published → ops-notification-svc cannot alert on batch outcome.",
     "Settlement status notifications.", "RBK-003"),
    ("DAILY_RECON_PIPELINE", "POSTGRES-PRIMARY", "TCP", "batch", "nightly", None,
     "Recon job failure (ERR_MISMATCH_COUNT) → switch vs settlement records unmatched → funds held T+1.",
     "Unreconciled transactions (e.g. 47 VISA records in INC-2026-0413).", "RBK-004,RBK-005"),
    ("DAILY_RECON_PIPELINE", "KAFKA", "Kafka", "async", "upi-settlement-advice", None,
     "upi-settlement-advice consumer (recon-pipeline) lag → UPI settlement matching delayed.",
     "UPI settlement reconciliation.", "RBK-004"),
    ("CALLBACK_REDELIVERY_JOB", "KAFKA", "Kafka", "batch", "on backlog", None,
     "If this job does not run after a backlog, stuck UPI callbacks are never re-drained → permanent ghost payments.",
     "Stuck UPI payment confirmations.", "RBK-007"),
    ("TERMINAL_HEARTBEAT_SWEEP", "POSTGRES-PRIMARY", "TCP", "batch", "periodic", None,
     "Sweep not running → silent/offline terminals not flagged → field dispatch delayed (INC-2026-0408).",
     "Offline-terminal detection.", "RBK-005,RBK-008"),

    # ── Reporting path ────────────────────────────────────────────────────
    ("LB-8443", "reportservice", "HTTP", "sync", "batch/detail reports", None,
     "reportservice down → merchants cannot pull batch summaries / receipts on the terminal.",
     "On-terminal reporting.", None),
    ("reportservice", "POSTGRES-PRIMARY", "TCP", "sync", "read replica", None,
     "DB read latency → report endpoints slow/time out.",
     "Reporting reads.", None),

    # ── Reversal path ─────────────────────────────────────────────────────
    ("LB-8443", "reversalservice", "HTTP", "sync", "voids/reversals", None,
     "reversalservice down → auth reversals/voids cannot be processed → customer double-charge risk.",
     "Void/reversal transactions.", None),
    ("reversalservice", "ISG-MMS-GATEWAY", "HTTP", "sync", "reversal auths", None,
     "Cannot route reversal to scheme → reversal stuck → manual intervention.",
     "Reversal transactions.", None),

    # ── SMS / OTP path ────────────────────────────────────────────────────
    ("settlementservice", "SMS-GATEWAY", "HTTP", "async", "merchant alerts", None,
     "SMS gateway congestion → settlement/incident alerts + OTP delivery delayed.",
     "Merchant notifications + OTP-gated actions.", "RBK-010"),

    # ── DB replication ────────────────────────────────────────────────────
    ("dux-core-api", "POSTGRES-PRIMARY", "TCP", "sync", "core reads/writes", None,
     "DB primary down → core API writes fail; replica lag → stale reads.",
     "Core platform operations.", None),
    ("settlementservice", "POSTGRES-PRIMARY", "TCP", "sync", "settlement reads", None,
     "DB unavailable → online settlement endpoint fails.",
     "Settlement queries.", None),
]


def main() -> None:
    with engine.begin() as conn:
        # ── Tables ────────────────────────────────────────────────────────
        conn.execute(text("DROP TABLE IF EXISTS ops_topology_edges CASCADE"))
        conn.execute(text("DROP TABLE IF EXISTS ops_topology_nodes CASCADE"))

        conn.execute(text("""
            CREATE TABLE ops_topology_nodes (
                node_id         VARCHAR(60) PRIMARY KEY,
                display_name    TEXT NOT NULL,
                layer           VARCHAR(20) NOT NULL,
                node_kind       VARCHAR(40),
                http_service    VARCHAR(60),     -- access-log path prefix
                lb_ports        VARCHAR(40),
                upstream_ports  VARCHAR(120),
                pod_count       INT,
                owner_ref       VARCHAR(120),    -- ops_ownership_map.component_id
                network_circuit VARCHAR(80),     -- ops_network_status.circuit_name
                metrics_table   VARCHAR(60),     -- ops_ table with live signal
                criticality     VARCHAR(10),     -- TIER0 / TIER1 / TIER2
                path_group      VARCHAR(10),     -- scheme affinity (VISA/MC/RUPAY/UPI/AMEX);
                                                 -- NULL = shared/permeable hub
                notes           TEXT
            )
        """))
        conn.execute(text("CREATE INDEX idx_topo_nodes_layer ON ops_topology_nodes(layer)"))
        conn.execute(text("CREATE INDEX idx_topo_nodes_owner ON ops_topology_nodes(owner_ref)"))

        conn.execute(text("""
            CREATE TABLE ops_topology_edges (
                edge_id         SERIAL PRIMARY KEY,
                caller          VARCHAR(60) NOT NULL REFERENCES ops_topology_nodes(node_id),
                callee          VARCHAR(60) NOT NULL REFERENCES ops_topology_nodes(node_id),
                protocol        VARCHAR(20),
                call_type       VARCHAR(20),     -- sync/async/fire_and_forget/batch
                typical_volume  VARCHAR(60),
                propagates_code VARCHAR(10),     -- ISO response code on this edge
                failure_mode    TEXT NOT NULL,
                blast_radius    TEXT,
                runbook_ref     VARCHAR(40)      -- comma-sep RBK ids
            )
        """))
        conn.execute(text("CREATE INDEX idx_topo_edges_caller ON ops_topology_edges(caller)"))
        conn.execute(text("CREATE INDEX idx_topo_edges_callee ON ops_topology_edges(callee)"))
        conn.execute(text("CREATE INDEX idx_topo_edges_code ON ops_topology_edges(propagates_code)"))

        # ── Nodes ─────────────────────────────────────────────────────────
        # path_group gives each scheme-specific node (circuit / PG / network) an
        # affinity tag. Blast-radius propagation through a shared hub (the switch,
        # the MMS gateway) only continues along the originating scheme, so a VISA
        # circuit failure does NOT falsely cascade to MC / UPI / Amex.
        def _path_group(node_id: str) -> str | None:
            toks = node_id.upper().replace("_", "-").split("-")
            if "VISA" in toks:  return "VISA"
            if "MC" in toks or "MASTERCARD" in toks: return "MC"
            if "RUPAY" in toks: return "RUPAY"
            if "AMEX" in toks:  return "AMEX"
            if "UPI" in toks:   return "UPI"   # ISG-PG-UPI, NPCI-UPI-*
            return None                         # shared / permeable hub

        for n in NODES:
            d = dict(zip(
                ("id","dn","ly","kn","hs","lp","up","pc","ow","nc","mt","cr","no"), n))
            d["pg"] = _path_group(d["id"])
            conn.execute(text("""
                INSERT INTO ops_topology_nodes
                  (node_id,display_name,layer,node_kind,http_service,lb_ports,
                   upstream_ports,pod_count,owner_ref,network_circuit,metrics_table,
                   criticality,path_group,notes)
                VALUES (:id,:dn,:ly,:kn,:hs,:lp,:up,:pc,:ow,:nc,:mt,:cr,:pg,:no)
            """), d)
        print(f"✓ ops_topology_nodes: {len(NODES)} rows")

        # ── Edges (validate endpoints exist) ──────────────────────────────
        node_ids = {n[0] for n in NODES}
        bad = [(e[0], e[1]) for e in EDGES if e[0] not in node_ids or e[1] not in node_ids]
        if bad:
            raise SystemExit(f"✗ edges reference unknown nodes: {bad}")
        for e in EDGES:
            conn.execute(text("""
                INSERT INTO ops_topology_edges
                  (caller,callee,protocol,call_type,typical_volume,
                   propagates_code,failure_mode,blast_radius,runbook_ref)
                VALUES (:ca,:ce,:pr,:ct,:tv,:cd,:fm,:br,:rb)
            """), dict(zip(
                ("ca","ce","pr","ct","tv","cd","fm","br","rb"), e)))
        print(f"✓ ops_topology_edges: {len(EDGES)} rows")

        # ── Orphan check: every node must participate in at least one edge.
        # A node with no edges is invisible to get_system_topology / get_blast_radius,
        # which silently breaks any failure rule the SYSTEM MAP prompt advertises. ──
        orphans = conn.execute(text("""
            SELECT node_id FROM ops_topology_nodes n
            WHERE NOT EXISTS (SELECT 1 FROM ops_topology_edges e
                              WHERE e.caller = n.node_id OR e.callee = n.node_id)
            ORDER BY node_id
        """)).scalars().all()
        if orphans:
            raise SystemExit(f"✗ orphan nodes with no edges: {orphans}")
        print("✓ no orphan nodes — every node is reachable")

        # ── Ownership rows for the new services (so RCA → action chain works)
        # Services/infra referenced by node.owner_ref that don't yet exist in
        # ops_ownership_map. Idempotent: delete-then-insert by component_id.
        new_owners = [
            ("SERVICE", "saleservice",          "Platform Engineering", "platform@duxiq.in", "Kiran Rao",   "Platform On-Call", "Divya Singh (Head, Platform)", "CTO", "PLATINUM", "RBK-001",         "Card+UPI sale auth service. Pods on 8023/8024. Hard-depends on enc (HSM)."),
            ("SERVICE", "upiservice",           "Platform Engineering", "platform@duxiq.in", "Kiran Rao",   "Platform On-Call", "Divya Singh",                  "CTO", "PLATINUM", "RBK-007",         "UPI auth + NPCI CallBackUPI handler. Pods on 8011/8022."),
            ("SERVICE", "settlementservice",    "Settlement Operations","settlement@duxiq.in","Anjali Verma","Settlement On-Call","Deepak Kulkarni (Head, Ops)", "COO", "GOLD",     "RBK-003",         "Online settlement endpoint. Pod on 8019."),
            ("SERVICE", "enc",                  "Security Engineering", "secops@duxiq.in",   "Nikhil Bose", "SecOps On-Call",   "Divya Singh",                  "CTO", "PLATINUM", "RBK-001",         "HSM/PAN-PIN encryption proxy on 9003. TIER0 — card auth stops if down."),
            ("INFRA",   "KAFKA",                "Platform Engineering", "platform@duxiq.in", "Kiran Rao",   "Platform On-Call", "Divya Singh",                  "CTO", "PLATINUM", "RBK-007",         "Event bus. Watch consumer lag on merchant-notification-svc + recon-pipeline."),
            ("INFRA",   "MQTT-BROKER-PRIMARY",  "Platform Engineering", "platform@duxiq.in", "Kiran Rao",   "Platform On-Call", "Divya Singh",                  "CTO", "GOLD",     "RBK-007",         "Soundbox notification broker."),
            ("INFRA",   "REDIS",                "Platform Engineering", "platform@duxiq.in", "Kiran Rao",   "Platform On-Call", "Divya Singh",                  "CTO", "GOLD",     "RBK-007",         "Notification retry buffer + session cache."),
            ("INFRA",   "SMS-GATEWAY",          "Platform Engineering", "platform@duxiq.in", "Kiran Rao",   "Platform On-Call", "Divya Singh",                  "CTO", "SILVER",   "RBK-010",         "Merchant OTP/alert SMS gateway."),
            ("INFRA",   "NAC",                  "Network Operations",   "netops@duxiq.in",   "Rahul Sharma","NetOps On-Call",   "Vikram Mehta (Head, Network)", "CTO", "SILVER",   "RBK-011",         "Terminal network access control."),
            ("SWITCH",  "ACQ-SWITCH-DR",        "Switch Operations",    "switchops@duxiq.in","Kiran Rao",   "SwitchOps On-Call","Divya Singh (Head, Switch)",   "CTO", "PLATINUM", "RBK-001,RBK-002", "Core acquiring switch (Lyra). Routing + per-scheme circuit breakers."),
            ("DATASTORE","POSTGRES-PRIMARY",    "Platform Engineering", "platform@duxiq.in", "Kiran Rao",   "Platform On-Call", "Divya Singh",                  "CTO", "PLATINUM", "RBK-003,RBK-004", "System of record. TIER0."),
        ]
        owner_ids = tuple(o[1] for o in new_owners)
        conn.execute(text("DELETE FROM ops_ownership_map WHERE component_id IN :ids"),
                     {"ids": owner_ids})
        for o in new_owners:
            ctype, cid, tname, temail, pcon, oncall, esc1, esc2, sla, rbids, notes = o
            conn.execute(text("""
                INSERT INTO ops_ownership_map
                  (component_type,component_id,team_name,team_email,primary_contact,
                   oncall_contact,escalation_l1,escalation_l2,sla_tier,runbook_ids,notes)
                VALUES (:ct,:ci,:tn,:te,:pc,:oc,:e1,:e2,:sl,:rb,:no)
            """), {"ct":ctype,"ci":cid,"tn":tname,"te":temail,"pc":pcon,
                   "oc":oncall,"e1":esc1,"e2":esc2,"sl":sla,"rb":rbids,"no":notes})
        print(f"✓ ops_ownership_map: +{len(new_owners)} service/infra rows")

    print("\n✅ Topology graph seeded.")
    print(f"   {len(NODES)} nodes across "
          f"{len({n[2] for n in NODES})} layers, {len(EDGES)} dependency edges.")


if __name__ == "__main__":
    main()
