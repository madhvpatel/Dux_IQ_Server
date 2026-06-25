"""
metrics_layer.py — Named metric catalog for the DUX IQ merchant agent.

Every metric is a pre-validated, immutable SQL expression keyed by metric_id.
The LLM never writes SQL — it references metric_ids only.

Layer structure
---------------
  MetricDef         — defines a single named metric expression
  MetricGroup       — groups related metrics (e.g. "Transaction Performance")
  METRIC_REGISTRY   — flat dict[metric_id -> MetricDef] for O(1) lookup
  resolve_metric()  — public API: given metric_id, returns the MetricDef or raises

Supported tables (validated against new_db schema)
----------------------------------------------------
  transaction_trends          — daily aggregated KPIs per merchant+terminal
  settlement_details          — per-date settlement records with MDR/GST/net
  settlement_charges          — itemised fee rows (fee_type, fee_amount, GST)
  pos_transaction_details     — raw POS/card transactions
  response_code_error_details — response-code lookup with merchant tips
  soundbox_health_log         — periodic soundbox health pings
  soundbox_disconnectivity_log— MQTT disconnect events
  tid_master                  — terminal identity / last heartbeat
  tid_features_master         — feature flags per terminal
  tid_dsn_mapping             — TID ↔ device serial number mapping
  mid_master                  — merchant identity, limits, banking info
  dsn_master                  — device serial number registry

Security contract
-----------------
  - Every SQL expression uses :mid as the merchant_id placeholder.
  - The application layer ALWAYS injects :mid from the authenticated session.
  - The LLM is never given the SQL expression — it is given metric_id only.
  - Sensitive mid_master columns (bank_account_number, permanent_account_number,
    gst_number) are intentionally excluded.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


# ---------------------------------------------------------------------------
# Core types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class MetricDef:
    """A single named metric in the semantic layer."""

    # Unique identifier — what the LLM passes in tool calls
    id: str

    # Human-readable display name
    name: str

    # The SQL expression fragment (SELECT-list compatible).
    # Variables allowed: :mid (merchant), :d1/:d2 (date range), :tid (terminal).
    # For multi-value metrics (e.g. GROUP BY queries), sql_expr is a complete
    # SELECT template; sql_mode will be "group_by".
    sql_expr: str

    # Table(s) this metric reads from — used for query routing
    source_tables: tuple[str, ...]

    # "aggregate" → single value (SUM/AVG/COUNT); "group_by" → set of rows
    sql_mode: Literal["aggregate", "group_by", "latest_row"] = "aggregate"

    # Natural-language description for documentation and system prompts
    description: str = ""

    # Example merchant questions that map to this metric
    merchant_questions: tuple[str, ...] = field(default_factory=tuple)

    # Unit suffix for display (e.g. "₹", "%", "hours", "count")
    unit: str = ""

    # Optional notes visible in the UI layer (e.g. "parameterized GROUP BY")
    note: str = ""

    def __post_init__(self) -> None:
        if not self.id or not self.id.strip():
            raise ValueError("MetricDef.id must not be empty")
        if not self.sql_expr or not self.sql_expr.strip():
            raise ValueError(f"MetricDef {self.id!r}: sql_expr must not be empty")
        if not self.source_tables:
            raise ValueError(f"MetricDef {self.id!r}: source_tables must not be empty")


@dataclass(frozen=True)
class MetricGroup:
    """A logical grouping of related metrics (for UI / context selection)."""
    id: str
    label: str
    icon: str
    accent_color: str
    metrics: tuple[MetricDef, ...]


# ---------------------------------------------------------------------------
# Metric definitions — grouped by domain
# ---------------------------------------------------------------------------

# ── 1. Transaction Performance ───────────────────────────────────────────────

_TRANSACTIONS: tuple[MetricDef, ...] = (
    MetricDef(
        id="gmv",
        name="Gross Transaction Volume",
        sql_expr=(
            "SELECT SUM(total_txn_amount) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Total payment volume processed across all channels in the period.",
        merchant_questions=("How much did I collect today?", "What is my total volume this week?"),
    ),
    MetricDef(
        id="gross_amount",
        name="Gross Sales Amount",
        sql_expr=(
            "SELECT SUM(gross_amount) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Gross sales before any deductions (MDR, GST, charges).",
        merchant_questions=("What are my total gross sales?",),
    ),
    MetricDef(
        id="success_rate",
        name="Transaction Success Rate",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(success_txn_count)::numeric / NULLIF(SUM(total_txn_count), 0) * 100, 2"
            ") AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="%",
        description="Percentage of transactions that completed successfully.",
        merchant_questions=("Why are some payments failing?", "What is my success rate?"),
    ),
    MetricDef(
        id="success_txns",
        name="Successful Transactions Count",
        sql_expr=(
            "SELECT SUM(success_txn_count) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="count",
        description="Total number of successful transactions.",
        merchant_questions=("How many successful transactions did I have?",),
    ),
    MetricDef(
        id="fail_txns",
        name="Failed Transactions Count",
        sql_expr=(
            "SELECT SUM(failed_txn_count) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="count",
        description="Total number of failed transactions.",
        merchant_questions=("How many failed transactions did I have?",),
    ),
    MetricDef(
        id="refund_rate",
        name="Refund Rate",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(refund_txn_count)::numeric / NULLIF(SUM(success_txn_count), 0) * 100, 2"
            ") AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="%",
        description="Refunds as a percentage of successful transactions.",
        merchant_questions=("How many refunds did I give this month?",),
    ),
    MetricDef(
        id="avg_ticket_size",
        name="Avg Ticket Size",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(success_txn_amount) / NULLIF(SUM(success_txn_count), 0), 2"
            ") AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Average value per successful transaction.",
        merchant_questions=("What is my average sale amount?",),
    ),
    MetricDef(
        id="void_rate",
        name="Void Rate",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(void_txn_count)::numeric / NULLIF(SUM(total_txn_count), 0) * 100, 2"
            ") AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="%",
        description="Percentage of transactions that were voided.",
        merchant_questions=("How many transactions were cancelled?",),
    ),
    MetricDef(
        id="reversal_count",
        name="Reversal Count",
        sql_expr=(
            "SELECT SUM(reversal_count) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="count",
        description="Total reversals processed in the period.",
        merchant_questions=("Were there any reversals on my terminal?",),
    ),
    MetricDef(
        id="reversal_amount",
        name="Reversal Amount",
        sql_expr=(
            "SELECT SUM(reversal_amount) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Total monetary value of reversals in the period.",
        merchant_questions=("How much was reversed on my account?",),
    ),
    MetricDef(
        id="preauth_volume",
        name="Pre-Auth Volume",
        sql_expr=(
            "SELECT SUM(preauth_txn_count) AS count, "
            "SUM(preauth_txn_amount) AS amount "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="count",
        description="Number and value of pre-authorization transactions in the period.",
        merchant_questions=("How many pre-auth transactions happened?",),
    ),
    MetricDef(
        id="failed_gmv",
        name="Failed Transaction Value",
        sql_expr=(
            "SELECT SUM(failed_txn_amount) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Total monetary value lost to failed transactions — the revenue-at-risk number.",
        merchant_questions=(
            "How much money did I lose to failed transactions?",
            "What is my failed GMV?",
        ),
    ),
    MetricDef(
        id="void_amount",
        name="Voided Transaction Value",
        sql_expr=(
            "SELECT SUM(void_txn_amount) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Total monetary value of voided (cancelled) transactions.",
        merchant_questions=("How much was voided / cancelled?",),
    ),
)

# ── 2. Settlement & Fees ─────────────────────────────────────────────────────

_SETTLEMENT: tuple[MetricDef, ...] = (
    MetricDef(
        id="net_settlement",
        name="Net Settlement Amount",
        sql_expr=(
            "SELECT SUM(merchant_net_amount) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="₹",
        description="Amount credited to merchant after all deductions.",
        merchant_questions=("How much will I actually receive?", "What is my net payout?"),
    ),
    MetricDef(
        id="total_mdr",
        name="Total MDR Charged",
        sql_expr=(
            "SELECT SUM(merchant_discount_fee) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="₹",
        description="Total Merchant Discount Rate fees deducted.",
        merchant_questions=("How much am I paying in fees?",),
    ),
    MetricDef(
        id="gst_on_mdr",
        name="GST on MDR",
        sql_expr=(
            "SELECT SUM(mdr_igst + mdr_sgst + mdr_cgst + mdr_cess) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="₹",
        description="GST component of MDR charges (IGST + SGST + CGST + Cess).",
        merchant_questions=("What is the tax on my fees?",),
    ),
    MetricDef(
        id="pending_settlement",
        name="Pending Settlement",
        sql_expr=(
            "SELECT SUM(pending_settlement_amount) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Transactions processed but not yet credited to the merchant.",
        merchant_questions=("What amount is still pending?", "What amount is still pending credit?"),
    ),
    MetricDef(
        id="settlement_lag",
        name="Avg Settlement Lag (hours)",
        sql_expr=(
            "SELECT ROUND(AVG("
            "  EXTRACT(epoch FROM (settlement_time - statement_date::timestamp)) / 3600.0"
            ")::numeric, 1) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2 "
            "  AND settlement_time IS NOT NULL"
        ),
        source_tables=("settlement_details",),
        unit="hours",
        description="Average hours between transaction date and settlement credit.",
        merchant_questions=("How long does my money take to arrive?",),
    ),
    MetricDef(
        id="other_charges",
        name="Other Charges",
        sql_expr=(
            "SELECT SUM(other_charges) AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Non-MDR charges deducted (rental, service, etc.).",
        merchant_questions=("What other charges am I being deducted?",),
    ),
    MetricDef(
        id="bank_fee",
        name="Bank Fee",
        sql_expr=(
            "SELECT SUM(bank_fee) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="₹",
        description="Fee charged by the acquiring bank (excludes GST).",
        merchant_questions=("How much is the bank charging me?", "What is my bank fee?"),
    ),
    MetricDef(
        id="provider_fee",
        name="Payment Provider Fee",
        sql_expr=(
            "SELECT SUM(provider_discount_fee) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="₹",
        description="Fee charged by the payment gateway / acquirer (excludes GST).",
        merchant_questions=("What is the payment provider fee?",),
    ),
    MetricDef(
        id="surcharge_revenue",
        name="Surcharge Collected",
        sql_expr=(
            "SELECT SUM(surcharge_amount) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="₹",
        description="Surcharge amounts collected from customers — partially offsets MDR cost.",
        merchant_questions=("How much surcharge did I collect?", "Are surcharges offsetting my fees?"),
    ),
    MetricDef(
        id="mdr_share",
        name="Merchant MDR Share",
        sql_expr=(
            "SELECT SUM(mdr_share_amount) AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="₹",
        description="Merchant's portion of the MDR cost (after network/acquirer splits).",
        merchant_questions=("What is my share of the MDR cost?",),
    ),
    MetricDef(
        id="settlement_waterfall",
        name="Settlement Cost Waterfall",
        sql_expr=(
            "SELECT "
            "  SUM(sale_amount)            AS gross_sales, "
            "  SUM(merchant_discount_fee)  AS mdr, "
            "  SUM(bank_fee)               AS bank_fee, "
            "  SUM(provider_discount_fee)  AS provider_fee, "
            "  SUM(surcharge_amount)       AS surcharge_collected, "
            "  SUM(merchant_net_amount)    AS net_payout "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        sql_mode="group_by",
        unit="₹",
        description=(
            "Full settlement waterfall: gross → MDR → bank fee → provider fee + surcharge → net payout. "
            "Use this to answer 'where did my money go'."
        ),
        merchant_questions=(
            "Where is my money going?",
            "Break down all deductions from my settlement",
            "Why is my net payout lower than my sales?",
        ),
    ),
    MetricDef(
        id="settlement_charges_breakdown",
        name="Settlement Charge Breakdown",
        sql_expr=(
            "SELECT fee_type, "
            "  SUM(fee_amount) AS total_fee, "
            "  SUM(igst) AS total_igst, "
            "  SUM(sgst) AS total_sgst, "
            "  SUM(cgst) AS total_cgst, "
            "  SUM(fee_amount + igst + sgst + cgst) AS total_with_gst "
            "FROM settlement_charges "
            "WHERE merchant_id = :mid "
            "  AND fee_date BETWEEN :d1 AND :d2 "
            "GROUP BY fee_type "
            "ORDER BY total_fee DESC"
        ),
        source_tables=("settlement_charges",),
        sql_mode="group_by",
        unit="₹",
        description="Fee-type-wise breakdown of settlement charges with GST split.",
        merchant_questions=("Break down all fees charged to me",),
        note="GROUP BY query — returns one row per fee_type.",
    ),
)

# ── 3. Payment Channel Mix ───────────────────────────────────────────────────

_PAYMENT_MIX: tuple[MetricDef, ...] = (
    MetricDef(
        id="upi_share",
        name="UPI Transaction Share",
        sql_expr=(
            "SELECT ROUND("
            "  (SUM(sqr_txn_amount) + SUM(dqr_txn_amount))::numeric "
            "  / NULLIF(SUM(total_txn_amount), 0) * 100, 2"
            ") AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="%",
        description="Percentage of total volume through UPI (SQR + DQR combined).",
        merchant_questions=("How much of my business is UPI?",),
    ),
    MetricDef(
        id="card_share",
        name="Card Transaction Share",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(card_txn_amount)::numeric / NULLIF(SUM(total_txn_amount), 0) * 100, 2"
            ") AS value "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="%",
        description="Percentage of total volume through card payments.",
        merchant_questions=("Do more customers pay by card or UPI?",),
    ),
    MetricDef(
        id="sqr_volume",
        name="Static QR Volume",
        sql_expr=(
            "SELECT SUM(sqr_txn_count) AS txn_count, SUM(sqr_txn_amount) AS amount "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Count and value of Static QR (printed QR sticker) UPI transactions.",
        merchant_questions=("How many Static QR payments did I receive?", "What is my SQR volume?"),
    ),
    MetricDef(
        id="dqr_volume",
        name="Dynamic QR Volume",
        sql_expr=(
            "SELECT SUM(dqr_txn_count) AS txn_count, SUM(dqr_txn_amount) AS amount "
            "FROM transaction_trends "
            "WHERE merchant_id = :mid "
            "  AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        unit="₹",
        description="Count and value of Dynamic QR (per-transaction soundbox QR) UPI transactions.",
        merchant_questions=("How many Dynamic QR payments did I receive?", "What is my DQR volume?"),
    ),
    MetricDef(
        id="upi_qr_breakdown",
        name="UPI QR Type Breakdown (SQR vs DQR)",
        sql_expr=(
            "SELECT 'SQR' AS qr_type, "
            "  SUM(sqr_txn_count) AS txn_count, "
            "  SUM(sqr_txn_amount) AS total_amount, "
            "  ROUND(SUM(sqr_txn_amount) / NULLIF(SUM(sqr_txn_amount) + SUM(dqr_txn_amount), 0) * 100, 2) AS share_pct "
            "FROM transaction_trends WHERE merchant_id = :mid AND txn_date BETWEEN :d1 AND :d2 "
            "UNION ALL "
            "SELECT 'DQR', "
            "  SUM(dqr_txn_count), "
            "  SUM(dqr_txn_amount), "
            "  ROUND(SUM(dqr_txn_amount) / NULLIF(SUM(sqr_txn_amount) + SUM(dqr_txn_amount), 0) * 100, 2) "
            "FROM transaction_trends WHERE merchant_id = :mid AND txn_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("transaction_trends",),
        sql_mode="group_by",
        description="SQR vs DQR split showing count, amount, and share of UPI volume.",
        merchant_questions=(
            "What is the split between Static QR and Dynamic QR?",
            "How much of my UPI is from the soundbox vs printed QR?",
        ),
        note="GROUP BY query — returns two rows: SQR and DQR.",
    ),
    MetricDef(
        id="card_type_breakdown",
        name="Card Type Breakdown",
        sql_expr=(
            "SELECT card_type, "
            "  COUNT(*) AS txn_count, "
            "  SUM(amount) AS total_amount "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "  AND card_type IS NOT NULL "
            "GROUP BY card_type "
            "ORDER BY txn_count DESC"
        ),
        source_tables=("pos_transaction_details",),
        sql_mode="group_by",
        description="Split by card type (CREDIT/DEBIT/PREPAID).",
        merchant_questions=("Which card types do my customers use?",),
        note="GROUP BY query — returns one row per card type.",
    ),
    MetricDef(
        id="card_network_breakdown",
        name="Card Network Breakdown",
        sql_expr=(
            "SELECT card_type_identifier AS network, "
            "  COUNT(*) AS txn_count, "
            "  SUM(amount) AS total_amount "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "  AND card_type_identifier IS NOT NULL "
            "GROUP BY card_type_identifier "
            "ORDER BY txn_count DESC"
        ),
        source_tables=("pos_transaction_details",),
        sql_mode="group_by",
        description="Split by card network (Visa / Mastercard / RuPay / Amex).",
        merchant_questions=("Which card networks do my customers use?",),
        note="GROUP BY query — returns one row per network.",
    ),
    MetricDef(
        id="emi_volume",
        name="EMI Volume",
        sql_expr=(
            "SELECT COUNT(*) AS emi_count, SUM(amount) AS emi_amount "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "  AND emi_transaction_status IS NOT NULL"
        ),
        source_tables=("pos_transaction_details",),
        unit="₹",
        description="Count and value of EMI transactions in the period.",
        merchant_questions=("How much of my sales are on EMI?",),
    ),
    MetricDef(
        id="tip_volume",
        name="Tip Volume Collected",
        sql_expr=(
            "SELECT SUM(tip_amount) AS value "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "  AND tip_amount IS NOT NULL AND tip_amount > 0"
        ),
        source_tables=("pos_transaction_details",),
        unit="₹",
        description="Total tip amount collected across POS transactions.",
        merchant_questions=("How much tip did I collect?",),
    ),
)

# ── 4. Device & Soundbox Health ──────────────────────────────────────────────

_DEVICE: tuple[MetricDef, ...] = (
    MetricDef(
        id="device_uptime",
        name="Device Uptime",
        sql_expr=(
            "SELECT ROUND("
            "  COUNT(*) FILTER (WHERE device_on_off = 'ON')::numeric "
            "  / NULLIF(COUNT(*), 0) * 100, 2"
            ") AS value "
            "FROM soundbox_health_log "
            "WHERE merchant_id = :mid "
            "  AND p_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("soundbox_health_log",),
        unit="%",
        description="Percentage of heartbeat pings where device was ON.",
        merchant_questions=("Was my soundbox on all day?",),
    ),
    MetricDef(
        id="disconnection_count",
        name="Disconnection Events",
        sql_expr=(
            "SELECT COUNT(*) AS value "
            "FROM soundbox_disconnectivity_log "
            "WHERE merchant_id = :mid "
            "  AND p_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("soundbox_disconnectivity_log",),
        unit="count",
        description="Number of MQTT disconnect events for the merchant's devices.",
        merchant_questions=("Why did my soundbox go offline?", "How many times did my device disconnect?"),
    ),
    MetricDef(
        id="battery_health",
        name="Battery Health (Latest)",
        sql_expr=(
            "SELECT battery_health AS value, created_date "
            "FROM soundbox_health_log "
            "WHERE merchant_id = :mid "
            "ORDER BY created_date DESC "
            "LIMIT 1"
        ),
        source_tables=("soundbox_health_log",),
        sql_mode="latest_row",
        description="Most recent battery health reading from the device (text value e.g. 'Good', 'Poor').",
        merchant_questions=("Is my soundbox battery okay?",),
        note="Text column — fetched as the most recent row, not aggregated.",
    ),
    MetricDef(
        id="network_quality",
        name="Network Status (Most Common)",
        sql_expr=(
            "SELECT MODE() WITHIN GROUP (ORDER BY network_status) AS value "
            "FROM soundbox_health_log "
            "WHERE merchant_id = :mid "
            "  AND p_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("soundbox_health_log",),
        description="Most frequent network status value in the period.",
        merchant_questions=("Is my device connectivity stable?",),
    ),
    MetricDef(
        id="last_heartbeat",
        name="Last Heartbeat",
        sql_expr=(
            "SELECT MAX(last_heart_beat) AS value "
            "FROM tid_master "
            "WHERE merchant_id = :mid"
        ),
        source_tables=("tid_master",),
        sql_mode="latest_row",
        description="Timestamp of last successful device ping from tid_master.",
        merchant_questions=("When was my terminal last seen online?",),
    ),
    MetricDef(
        id="charging_status",
        name="Charging Status (Latest)",
        sql_expr=(
            "SELECT charging_status AS value, created_date "
            "FROM soundbox_health_log "
            "WHERE merchant_id = :mid "
            "ORDER BY created_date DESC "
            "LIMIT 1"
        ),
        source_tables=("soundbox_health_log",),
        sql_mode="latest_row",
        description="Current charging state of the device (e.g. CHARGING / NOT_CHARGING).",
        merchant_questions=("Is my soundbox charging?",),
        note="Fetched as the most recent row.",
    ),
    MetricDef(
        id="memory_status",
        name="Memory Status (Latest)",
        sql_expr=(
            "SELECT internal_memory, external_memory, created_date "
            "FROM soundbox_health_log "
            "WHERE merchant_id = :mid "
            "ORDER BY created_date DESC "
            "LIMIT 1"
        ),
        source_tables=("soundbox_health_log",),
        sql_mode="latest_row",
        description="Internal and external memory usage of the soundbox.",
        merchant_questions=("Is my soundbox running out of memory?",),
        note="Fetched as the most recent row.",
    ),
    MetricDef(
        id="app_version",
        name="App Version (Latest)",
        sql_expr=(
            "SELECT app_version AS value, created_date "
            "FROM soundbox_health_log "
            "WHERE merchant_id = :mid "
            "ORDER BY created_date DESC "
            "LIMIT 1"
        ),
        source_tables=("soundbox_health_log",),
        sql_mode="latest_row",
        description="Application version running on the soundbox.",
        merchant_questions=("What app version is my soundbox running?",),
        note="Fetched as the most recent row.",
    ),
)

# ── 5. Failure Analysis ──────────────────────────────────────────────────────

_FAILURES: tuple[MetricDef, ...] = (
    MetricDef(
        id="top_failure_codes",
        name="Top Failure Response Codes",
        sql_expr=(
            "SELECT ptd.response_code, "
            "  rc.response_description, "
            "  rc.response_detail, "
            "  rc.merchant_q_1 AS merchant_tip, "
            "  COUNT(*) AS failure_count, "
            "  MODE() WITHIN GROUP (ORDER BY UPPER(ptd.payment_channel)) AS dominant_channel "
            "FROM pos_transaction_details ptd "
            "LEFT JOIN response_code_error_details rc "
            "  ON ptd.response_code = rc.response_code "
            "WHERE ptd.merchant_id = :mid "
            "  AND ptd.response_code <> '00' "
            "  AND DATE(ptd.transaction_date) BETWEEN :d1 AND :d2 "
            "GROUP BY ptd.response_code, rc.response_description, rc.response_detail, rc.merchant_q_1 "
            "ORDER BY failure_count DESC "
            "LIMIT 5"
        ),
        source_tables=("pos_transaction_details", "response_code_error_details"),
        sql_mode="group_by",
        description="Top 5 error codes driving transaction failures, enriched with human-readable descriptions.",
        merchant_questions=("Why are transactions failing?",),
        note="JOIN with response_code_error_details for enriched descriptions.",
    ),
    MetricDef(
        id="failure_by_card_type",
        name="Failure Rate by Card Type",
        sql_expr=(
            "SELECT card_type, "
            "  COUNT(*) AS total, "
            "  COUNT(*) FILTER (WHERE response_code <> '00') AS failures, "
            "  ROUND("
            "    COUNT(*) FILTER (WHERE response_code <> '00')::numeric "
            "    / NULLIF(COUNT(*), 0) * 100, 2"
            "  ) AS failure_rate_pct "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND card_type IS NOT NULL "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "GROUP BY card_type "
            "ORDER BY failure_rate_pct DESC"
        ),
        source_tables=("pos_transaction_details",),
        sql_mode="group_by",
        description="Which card type (CREDIT/DEBIT/PREPAID) has the highest failure rate.",
        merchant_questions=("Do certain cards fail more than others?",),
        note="GROUP BY query — returns one row per card_type.",
    ),
    MetricDef(
        id="failure_trend",
        name="Failure Count Trend",
        sql_expr=(
            "SELECT DATE(transaction_date) AS txn_date, "
            "COUNT(*) FILTER (WHERE response_code <> '00') AS daily_failures "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "GROUP BY DATE(transaction_date) "
            "ORDER BY txn_date"
        ),
        source_tables=("pos_transaction_details",),
        sql_mode="group_by",
        description="Day-by-day failure count over the selected period.",
        merchant_questions=("Are failures getting worse over time?",),
        note="GROUP BY query — returns one row per date.",
    ),
)

# ── 6. Merchant Profile ──────────────────────────────────────────────────────

_MERCHANT_PROFILE: tuple[MetricDef, ...] = (
    MetricDef(
        id="merchant_name",
        name="Merchant Name",
        sql_expr=(
            "SELECT merchant_name, merchant_dba_name "
            "FROM mid_master "
            "WHERE merchant_id = :mid "
            "LIMIT 1"
        ),
        source_tables=("mid_master",),
        sql_mode="latest_row",
        description="Registered legal name and DBA (doing-business-as) name.",
        merchant_questions=("What name is registered for my account?",),
    ),
    MetricDef(
        id="merchant_category",
        name="Merchant Category",
        sql_expr=(
            "SELECT merchant_category_code, merchant_category_code_descr "
            "FROM mid_master "
            "WHERE merchant_id = :mid "
            "LIMIT 1"
        ),
        source_tables=("mid_master",),
        sql_mode="latest_row",
        description="MCC code and its human-readable description.",
        merchant_questions=("What business category am I classified under?",),
    ),
    MetricDef(
        id="merchant_limits",
        name="Transaction Limits",
        sql_expr=(
            "SELECT one_time_limit, daily_limit, monthly_limit "
            "FROM mid_master "
            "WHERE merchant_id = :mid "
            "LIMIT 1"
        ),
        source_tables=("mid_master",),
        sql_mode="latest_row",
        unit="₹",
        description="Per-transaction, daily, and monthly processing limits.",
        merchant_questions=("What are my transaction limits?",),
    ),
    MetricDef(
        id="merchant_bank_info",
        name="Settlement Bank",
        sql_expr=(
            "SELECT bank_name, ifsc, account_type "
            "FROM mid_master "
            "WHERE merchant_id = :mid "
            "LIMIT 1"
        ),
        source_tables=("mid_master",),
        sql_mode="latest_row",
        description=(
            "Bank where settlements are credited. "
            "account_number intentionally excluded for security."
        ),
        merchant_questions=("Which bank account does my settlement go to?",),
        note="bank_account_number and PAN are redacted — never returned to LLM.",
    ),
    MetricDef(
        id="merchant_status",
        name="Merchant Status",
        sql_expr=(
            "SELECT merchant_status, establishment_date, business_type "
            "FROM mid_master "
            "WHERE merchant_id = :mid "
            "LIMIT 1"
        ),
        source_tables=("mid_master",),
        sql_mode="latest_row",
        description="Active/inactive status, business type, and onboarding date.",
        merchant_questions=("Is my account active?", "When was I onboarded?"),
    ),
)

# ── 7. MDR & Tax Trends ──────────────────────────────────────────────────────

_MDR_TRENDS: tuple[MetricDef, ...] = (
    MetricDef(
        id="total_mdr_trend",
        name="MDR Trend (Daily)",
        sql_expr=(
            "SELECT payment_date AS txn_date, SUM(merchant_discount_fee) AS daily_mdr "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2 "
            "GROUP BY payment_date "
            "ORDER BY payment_date"
        ),
        source_tables=("settlement_details",),
        sql_mode="group_by",
        unit="₹",
        description="Day-by-day MDR deduction over the selected period.",
        merchant_questions=("Am I paying more fees now than before?", "Show me my MDR trend"),
        note="GROUP BY query — returns one row per date.",
    ),
    MetricDef(
        id="total_gst_trend",
        name="GST Trend (Daily)",
        sql_expr=(
            "SELECT payment_date AS txn_date, SUM(mdr_igst + mdr_sgst + mdr_cgst) AS daily_gst "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2 "
            "GROUP BY payment_date "
            "ORDER BY payment_date"
        ),
        source_tables=("settlement_details",),
        sql_mode="group_by",
        unit="₹",
        description="Day-by-day GST deduction over the selected period.",
        merchant_questions=("What is the trend of GST on my fees?",),
        note="GROUP BY query — returns one row per date.",
    ),
    MetricDef(
        id="net_settlement_trend",
        name="Net Settlement Trend (Daily)",
        sql_expr=(
            "SELECT payment_date AS txn_date, SUM(merchant_net_amount) AS daily_net "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2 "
            "GROUP BY payment_date "
            "ORDER BY payment_date"
        ),
        source_tables=("settlement_details",),
        sql_mode="group_by",
        unit="₹",
        description="Day-by-day net settlement payout trend.",
        merchant_questions=("What is the trend of my net payouts?",),
        note="GROUP BY query — returns one row per date.",
    ),
    MetricDef(
        id="effective_mdr_rate",
        name="Effective MDR Rate",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(merchant_discount_fee)::numeric / NULLIF(SUM(sale_amount), 0) * 100, 4"
            ") AS value "
            "FROM settlement_details "
            "WHERE merchant_id = :mid "
            "  AND payment_date BETWEEN :d1 AND :d2"
        ),
        source_tables=("settlement_details",),
        unit="%",
        description="Blended MDR percentage across all transaction types.",
        merchant_questions=("What is my effective fee rate?",),
    ),
)

# ── 8. Insights Signals (used by insights_engine, not surfaced to LLM) ────────

_INSIGHTS_SIGNALS: tuple[MetricDef, ...] = (
    MetricDef(
        id="attempts",
        name="Total Transaction Attempts",
        sql_expr=(
            "SELECT COUNT(*) AS value "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2"
        ),
        source_tables=("pos_transaction_details",),
        unit="count",
        description="Total transaction attempts (success + failed) in the period.",
        merchant_questions=("How many transactions did I attempt?",),
    ),
    MetricDef(
        id="success_gmv",
        name="Successful GMV",
        sql_expr=(
            "SELECT SUM(CASE WHEN response_code = '00' THEN amount ELSE 0 END) AS value "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2"
        ),
        source_tables=("pos_transaction_details",),
        unit="₹",
        description="Total amount from successful (response_code='00') transactions only.",
        merchant_questions=("What is my actual collected amount?",),
    ),
    MetricDef(
        id="terminal_count",
        name="Active Terminal Count",
        sql_expr=(
            "SELECT COUNT(*) AS value "
            "FROM tid_master "
            "WHERE merchant_id = :mid "
            "  AND terminal_status = 'ACTIVE'"
        ),
        source_tables=("tid_master",),
        unit="count",
        description="Number of active terminals registered for this merchant.",
        merchant_questions=("How many active terminals do I have?",),
    ),
    MetricDef(
        id="credit_card_share_pct",
        name="Credit Card Share (%)",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(CASE WHEN card_type = 'CREDIT' THEN 1 ELSE 0 END)::numeric / "
            "  NULLIF(COUNT(*), 0) * 100, 2"
            ") AS value "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "  AND payment_channel = 'CARD'"
        ),
        source_tables=("pos_transaction_details",),
        unit="%",
        description="Percentage of card transactions using credit cards.",
        merchant_questions=("What share of my card volume is credit?",),
    ),
    MetricDef(
        id="visa_mc_share_pct",
        name="Visa/Mastercard Share (%)",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(CASE WHEN card_type_identifier IN ('VISA', 'MASTERCARD', 'MC') THEN 1 ELSE 0 END)::numeric / "
            "  NULLIF(COUNT(*), 0) * 100, 2"
            ") AS value "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "  AND payment_channel = 'CARD'"
        ),
        source_tables=("pos_transaction_details",),
        unit="%",
        description="Percentage of card transactions on Visa or Mastercard networks.",
        merchant_questions=("How much of my card volume is Visa or Mastercard?",),
    ),
    MetricDef(
        id="rupay_share_pct",
        name="RuPay Share (%)",
        sql_expr=(
            "SELECT ROUND("
            "  SUM(CASE WHEN card_type_identifier = 'RUPAY' THEN 1 ELSE 0 END)::numeric / "
            "  NULLIF(COUNT(*), 0) * 100, 2"
            ") AS value "
            "FROM pos_transaction_details "
            "WHERE merchant_id = :mid "
            "  AND DATE(transaction_date) BETWEEN :d1 AND :d2 "
            "  AND payment_channel = 'CARD'"
        ),
        source_tables=("pos_transaction_details",),
        unit="%",
        description="Percentage of card transactions on the RuPay network.",
        merchant_questions=("What share of my card volume is RuPay?",),
    ),
)

# ---------------------------------------------------------------------------
# Assemble groups
# ---------------------------------------------------------------------------

METRIC_GROUPS: tuple[MetricGroup, ...] = (
    MetricGroup(
        id="transactions",
        label="Transaction Performance",
        icon="⚡",
        accent_color="#3b82f6",
        metrics=_TRANSACTIONS,
    ),
    MetricGroup(
        id="settlement",
        label="Settlement & Fees",
        icon="🏦",
        accent_color="#22c55e",
        metrics=_SETTLEMENT,
    ),
    MetricGroup(
        id="payment_mix",
        label="Payment Channel Mix",
        icon="📊",
        accent_color="#a855f7",
        metrics=_PAYMENT_MIX,
    ),
    MetricGroup(
        id="device_health",
        label="Device & Soundbox Health",
        icon="📡",
        accent_color="#f59e0b",
        metrics=_DEVICE,
    ),
    MetricGroup(
        id="failure_analysis",
        label="Failure Analysis",
        icon="🔍",
        accent_color="#ef4444",
        metrics=_FAILURES,
    ),
    MetricGroup(
        id="merchant_profile",
        label="Merchant Profile",
        icon="🏪",
        accent_color="#06b6d4",
        metrics=_MERCHANT_PROFILE,
    ),
    MetricGroup(
        id="mdr_tax_trends",
        label="MDR & Tax Trends",
        icon="📈",
        accent_color="#f97316",
        metrics=_MDR_TRENDS,
    ),
    MetricGroup(
        id="insights_signals",
        label="Insights Signals",
        icon="🔬",
        accent_color="#10b981",
        metrics=_INSIGHTS_SIGNALS,
    ),
)

# ---------------------------------------------------------------------------
# Flat registry — O(1) lookup by metric_id
# ---------------------------------------------------------------------------

METRIC_REGISTRY: dict[str, MetricDef] = {}

for _group in METRIC_GROUPS:
    for _metric in _group.metrics:
        if _metric.id in METRIC_REGISTRY:
            raise ValueError(
                f"Duplicate metric_id {_metric.id!r} in group {_group.id!r}"
            )
        METRIC_REGISTRY[_metric.id] = _metric


def resolve_metric(metric_id: str) -> MetricDef:
    """Return the MetricDef for metric_id, or raise KeyError."""
    metric = METRIC_REGISTRY.get(str(metric_id or "").strip())
    if metric is None:
        available = sorted(METRIC_REGISTRY.keys())
        raise KeyError(
            f"Unknown metric_id {metric_id!r}. "
            f"Available: {available}"
        )
    return metric


def list_metric_ids() -> list[str]:
    """Return all registered metric IDs (sorted)."""
    return sorted(METRIC_REGISTRY.keys())


def metrics_for_table(table_name: str) -> list[MetricDef]:
    """Return all metrics that read from a given table."""
    return [
        m for m in METRIC_REGISTRY.values()
        if table_name in m.source_tables
    ]
