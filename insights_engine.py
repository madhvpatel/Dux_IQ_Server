"""
insights_engine.py — Proactive Insights Engine for DUX IQ

Three card families:
  ALERT   — rule-based KPI warnings (no LLM)
  PAYOUT  — settlement/cashflow signals (no LLM)
  PRODUCT — RM advisory cards via rm_advisory_engine.run_rm_advisory()

RM Advisory pipeline (replaces old product intelligence agent):
  1. _build_merchant_brief()    — compact snapshot from SignalBundle
  2. _build_narrative_signals() — plain-English facts the RM LLM can quote verbatim
  3. run_rm_advisory()          — KB retrieval + LLM call + validation (in rm_advisory_engine)
  Returns up to 3 cards covering informed / supported / sold_to intents.

Acquirer-fault guardrail:
  Codes 06/92/96 are acquirer infrastructure errors. If >50% of failures
  originate from these, success-rate ALERT cards are suppressed so the
  acquiring bank is not implicated in merchant-facing messaging.

Terminal output:
  generate_insights() prints a one-line summary to stdout on every call so the
  Streamlit terminal shows card counts without needing to open the browser.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Literal

logger = logging.getLogger("duxiq.insights")

_ACQUIRER_INFRA_CODES = frozenset({"06", "92", "96"})
_TYPE_ORDER = {"ALERT": 0, "PAYOUT": 1, "PRODUCT": 2}
_SEV_ORDER  = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}

# Minimum data threshold for product intelligence to run
_MIN_ATTEMPTS_30D = 10
_MIN_GMV_30D      = 500.0   # INR


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class InsightCard:
    card_type: Literal["ALERT", "PAYOUT", "PRODUCT"]
    severity: Literal["HIGH", "MEDIUM", "LOW"]
    title: str
    body: str
    metric_snapshot: dict[str, Any] = field(default_factory=dict)
    cta_label: str = "Ask DUX IQ"
    cta_question: str = ""
    impact_rupees: float | None = None
    confidence: float | None = None
    product_name: str | None = None
    source: str = ""
    # Carries extra metadata from rm_advisory_engine cards (id, lane, card_intent, actions, drivers, icon)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class SignalBundle:
    merchant_id: str
    date_anchor: dt.date

    # 30d baseline
    attempts_30d: float | None = None
    success_gmv_30d: float | None = None
    success_rate_30d: float | None = None
    avg_ticket: float | None = None
    upi_share_pct: float | None = None
    card_share_pct: float | None = None
    credit_card_share_pct: float | None = None
    visa_mc_share_pct: float | None = None
    rupay_share_pct: float | None = None
    terminal_count: int | None = None
    settlement_lag_hours: float | None = None
    net_settlement_30d: float | None = None

    # 7d recent
    success_rate_7d: float | None = None
    success_gmv_7d: float | None = None
    pending_settlement_amount: float | None = None

    # Device (7d)
    device_uptime_pct: float | None = None
    disconnection_count: int | None = None
    last_heartbeat: str | None = None

    # Failure analysis (7d)
    top_failure_codes: list[dict] = field(default_factory=list)

    # MoM comparison (prev 30d window)
    success_gmv_prev_30d: float | None = None

    # Chargebacks / refunds (90d window)
    open_chargebacks: int | None = None
    overdue_chargebacks: int | None = None
    due_soon_chargebacks: int | None = None
    chargebacks_amount: float | None = None
    open_refunds: int | None = None

    # Reconciliation (60d window)
    recon_gap_days: int | None = None
    recon_unreconciled_amount: float | None = None
    recon_missing_settlement_days: int | None = None

    # Credit pre-qualification
    credit_tier: str | None = None          # "strong" | "good" | "building" | None
    credit_product: str | None = None       # recommended product name
    credit_reason: str | None = None        # recommended product reason

    # Merchant identity
    merchant_name: str = ""
    merchant_category: str = ""
    business_city: str = ""
    nature_of_business: str = ""


# ---------------------------------------------------------------------------
# Signal gathering
# ---------------------------------------------------------------------------

def gather_signals(ctx: Any) -> SignalBundle:
    """
    Fetch all signals concurrently. Individual metric failures are non-fatal.
    """
    from tool_layer import _run_metric, _resolve_date_range, get_merchant_profile, get_device_health

    anchor = ctx.date_anchor or dt.date.today()
    d1_30, d2 = _resolve_date_range("last_30d", anchor=anchor)
    d1_7,  _  = _resolve_date_range("last_7d",  anchor=anchor)
    # Previous 30-day window for MoM comparison
    d2_prev30 = str(dt.date.fromisoformat(d1_30) - dt.timedelta(days=1))
    d1_prev30 = str(dt.date.fromisoformat(d1_30) - dt.timedelta(days=30))
    logger.info("gather_signals: merchant=%s  30d=%s→%s  7d=%s→%s  prev30d=%s→%s",
                ctx.merchant_id, d1_30, d2, d1_7, d2, d1_prev30, d2_prev30)

    metric_tasks = [
        ("attempts_30d",              "attempts",               d1_30,    d2),
        ("success_gmv_30d",           "success_gmv",            d1_30,    d2),
        ("success_rate_30d",          "success_rate",           d1_30,    d2),
        ("avg_ticket",                "avg_ticket_size",        d1_30,    d2),
        ("upi_share_pct",             "upi_share",              d1_30,    d2),
        ("card_share_pct",            "card_share",             d1_30,    d2),
        ("credit_card_share_pct",     "credit_card_share_pct",  d1_30,    d2),
        ("visa_mc_share_pct",         "visa_mc_share_pct",      d1_30,    d2),
        ("rupay_share_pct",           "rupay_share_pct",        d1_30,    d2),
        ("terminal_count",            "terminal_count",         d1_30,    d2),
        ("settlement_lag_hours",      "settlement_lag",         d1_30,    d2),
        ("net_settlement_30d",        "net_settlement",         d1_30,    d2),
        ("success_rate_7d",           "success_rate",           d1_7,     d2),
        ("success_gmv_7d",            "success_gmv",            d1_7,     d2),
        ("pending_settlement_amount", "pending_settlement",     d1_7,     d2),
        ("success_gmv_prev_30d",      "success_gmv",            d1_prev30, d2_prev30),
    ]

    def _fetch(attr: str, metric_id: str, d1: str, d2: str) -> tuple[str, Any]:
        try:
            r = _run_metric(ctx, metric_id, d1=d1, d2=d2)
            v = r.get("value")
            val = float(v) if v is not None else None
            logger.debug("  signal %-30s = %s", attr, val)
            return attr, val
        except Exception as exc:
            logger.warning("  signal %-30s FAILED: %s", attr, exc)
            return attr, None

    t0 = time.perf_counter()
    results: dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(_fetch, *t): t[0] for t in metric_tasks}
        for f in as_completed(futures):
            attr, val = f.result()
            results[attr] = val
    logger.info(
        "gather_signals: %d metric(s) fetched in %.0fms — %d returned None",
        len(results),
        (time.perf_counter() - t0) * 1000,
        sum(1 for v in results.values() if v is None),
    )

    bundle = SignalBundle(
        merchant_id=ctx.merchant_id,
        date_anchor=anchor,
        **{k: results.get(k) for k in results},
    )

    try:
        fail_result = _run_metric(ctx, "top_failure_codes", d1=d1_7, d2=d2)
        bundle.top_failure_codes = fail_result.get("rows", [])[:5]
        logger.debug("gather_signals: top_failure_codes=%s", bundle.top_failure_codes)
    except Exception as exc:
        logger.warning("gather_signals: top_failure_codes failed: %s", exc)

    try:
        dh = get_device_health(ctx, date_range="last_7d")
        bundle.device_uptime_pct   = dh.get("uptime_pct")
        bundle.disconnection_count = dh.get("disconnections")
        # last_heartbeat may be surfaced inside the device health response
        bundle.last_heartbeat = dh.get("last_heartbeat") or dh.get("last_heart_beat")
        logger.info("gather_signals: device uptime=%.1f%%  disconnections=%s  last_heartbeat=%s",
                    bundle.device_uptime_pct or 0, bundle.disconnection_count, bundle.last_heartbeat)
    except Exception as exc:
        logger.warning("gather_signals: device_health failed: %s", exc)

    # Fetch last_heartbeat from tid_master directly if not already set by device_health
    if not bundle.last_heartbeat:
        try:
            lhb_result = _run_metric(ctx, "last_heartbeat", d1=d1_30, d2=d2)
            val = lhb_result.get("value")
            if val is not None:
                bundle.last_heartbeat = str(val)
                logger.debug("gather_signals: last_heartbeat (direct) = %s", bundle.last_heartbeat)
        except Exception as exc:
            logger.warning("gather_signals: last_heartbeat metric failed: %s", exc)

    try:
        profile = get_merchant_profile(ctx)
        bundle.merchant_name      = profile.get("name", "")
        cat = profile.get("category") or {}
        bundle.merchant_category  = cat.get("description", "")
        bundle.business_city      = profile.get("city", "")
        bundle.nature_of_business = profile.get("business_type", "")
        logger.info("gather_signals: merchant=%r  category=%r  city=%r",
                    bundle.merchant_name, bundle.merchant_category, bundle.business_city)
    except Exception as exc:
        logger.warning("gather_signals: get_merchant_profile failed: %s", exc)

    # Chargeback / refund signals (90-day window)
    try:
        from sqlalchemy import text as _sqla_text
        d1_90 = str(anchor - dt.timedelta(days=90))
        with ctx.engine.connect() as conn:
            cb_agg = conn.execute(_sqla_text("""
                SELECT
                    COUNT(*) FILTER (WHERE resolution_outcome IS NULL)                 AS open_count,
                    COUNT(*) FILTER (WHERE resolution_outcome IS NULL
                                      AND response_due_date < CURRENT_DATE)            AS overdue_count,
                    COUNT(*) FILTER (WHERE resolution_outcome IS NULL
                                      AND response_due_date BETWEEN CURRENT_DATE
                                          AND CURRENT_DATE + INTERVAL '3 days')        AS due_soon_count,
                    COALESCE(SUM(chargeback_amount), 0)                                AS cb_amount
                FROM chargebacks
                WHERE mid = :mid AND filed_date >= :d1
            """), {"mid": ctx.merchant_id, "d1": d1_90}).mappings().one()
            bundle.open_chargebacks    = int(cb_agg["open_count"]    or 0)
            bundle.overdue_chargebacks = int(cb_agg["overdue_count"] or 0)
            bundle.due_soon_chargebacks = int(cb_agg["due_soon_count"] or 0)
            bundle.chargebacks_amount  = float(cb_agg["cb_amount"]   or 0)
            logger.info("gather_signals: chargebacks open=%d overdue=%d due_soon=%d amount=%.0f",
                        bundle.open_chargebacks, bundle.overdue_chargebacks,
                        bundle.due_soon_chargebacks, bundle.chargebacks_amount)

            rf_count = conn.execute(_sqla_text("""
                SELECT COUNT(*) FROM refunds
                WHERE mid = :mid AND refund_status = 'PENDING' AND refund_date >= :d1
            """), {"mid": ctx.merchant_id, "d1": d1_90}).scalar()
            bundle.open_refunds = int(rf_count or 0)
    except Exception as exc:
        logger.warning("gather_signals: chargebacks/refunds failed: %s", exc)

    # Reconciliation signals (60-day window)
    try:
        from tool_layer import get_reconciliation_report as _recon
        recon = _recon(ctx, days=60)
        if recon.get("ok"):
            sm = recon.get("summary", {})
            bundle.recon_gap_days                = sm.get("gap_days", 0)
            bundle.recon_unreconciled_amount     = sm.get("unreconciled_amount", 0.0)
            bundle.recon_missing_settlement_days = sm.get("settlement_missing", 0)
            logger.info("gather_signals: reconciliation gap_days=%d unreconciled=%.0f",
                        bundle.recon_gap_days or 0, bundle.recon_unreconciled_amount or 0)
    except Exception as exc:
        logger.warning("gather_signals: reconciliation failed: %s", exc)

    # Credit pre-qualification signals
    try:
        from tool_layer import get_credit_prequal as _prequal
        prequal = _prequal(ctx)
        if prequal.get("ok"):
            bundle.credit_tier    = prequal.get("tier")
            bundle.credit_product = prequal.get("recommended_product")
            bundle.credit_reason  = prequal.get("recommended_product_reason")
            logger.info("gather_signals: credit_tier=%s  product=%s",
                        bundle.credit_tier, bundle.credit_product)
    except Exception as exc:
        logger.warning("gather_signals: credit_prequal failed: %s", exc)

    logger.info(
        "gather_signals SUMMARY — attempts_30d=%s  gmv_30d=%s  sr_7d=%s%%  "
        "upi=%s%%  card=%s%%  pending=%s  lag=%.0fh  terminals=%s",
        bundle.attempts_30d, bundle.success_gmv_30d,
        f"{bundle.success_rate_7d:.1f}" if bundle.success_rate_7d is not None else "n/a",
        f"{bundle.upi_share_pct:.0f}" if bundle.upi_share_pct is not None else "n/a",
        f"{bundle.card_share_pct:.0f}" if bundle.card_share_pct is not None else "n/a",
        bundle.pending_settlement_amount,
        bundle.settlement_lag_hours or 0,
        bundle.terminal_count,
    )
    return bundle


# ---------------------------------------------------------------------------
# Acquirer guardrail
# ---------------------------------------------------------------------------

def _acquirer_dominated(top_failure_codes: list[dict]) -> bool:
    """Return True if >50% of sampled failures are acquirer infrastructure codes."""
    if not top_failure_codes:
        return False
    total    = sum(int(r.get("failure_count") or 0) for r in top_failure_codes)
    acquirer = sum(
        int(r.get("failure_count") or 0)
        for r in top_failure_codes
        if str(r.get("response_code", "")).strip() in _ACQUIRER_INFRA_CODES
    )
    dominated = total > 0 and (acquirer / total) > 0.50
    if dominated:
        logger.info(
            "acquirer_guardrail FIRED — %d/%d failures are acquirer infra codes — "
            "success-rate ALERT suppressed",
            acquirer, total,
        )
    else:
        logger.debug("acquirer_guardrail: %d/%d acquirer failures — below threshold", acquirer, total)
    return dominated


# ---------------------------------------------------------------------------
# Rule-based alerts (no LLM)
# ---------------------------------------------------------------------------

def _fmt_inr(amount: float) -> str:
    if amount >= 100_000:
        return f"₹{amount / 100_000:.1f}L"
    return f"₹{amount:,.0f}"


def _rule_alerts(bundle: SignalBundle) -> list[InsightCard]:
    logger.info(
        "rule_alerts: sr_7d=%s%%  uptime=%s%%  pending=%s  lag=%sh",
        f"{bundle.success_rate_7d:.1f}" if bundle.success_rate_7d is not None else "n/a",
        f"{bundle.device_uptime_pct:.0f}" if bundle.device_uptime_pct is not None else "n/a",
        bundle.pending_settlement_amount,
        f"{bundle.settlement_lag_hours:.0f}" if bundle.settlement_lag_hours is not None else "n/a",
    )
    cards: list[InsightCard] = []

    sr_7d = bundle.success_rate_7d
    if sr_7d is not None and float(sr_7d) < 90:
        if not _acquirer_dominated(bundle.top_failure_codes):
            severity = "HIGH" if float(sr_7d) < 75 else "MEDIUM"
            cards.append(InsightCard(
                card_type="ALERT",
                severity=severity,
                title=f"Transaction success rate at {sr_7d:.1f}% this week",
                body=(
                    f"Your success rate over the last 7 days is {sr_7d:.1f}%, "
                    "below the recommended 90% threshold. "
                    "Common causes include issuer declines, expired cards, "
                    "or PIN failures — all addressable on the customer's end."
                ),
                metric_snapshot={"success_rate_7d": sr_7d},
                cta_label="See failure analysis",
                cta_question="Why are my transactions failing? Show the top failure codes this week.",
                source="rule_engine",
            ))

    uptime = bundle.device_uptime_pct
    if uptime is not None and float(uptime) < 80:
        severity  = "HIGH" if float(uptime) < 50 else "MEDIUM"
        discon    = bundle.disconnection_count
        discon_str = f" with {discon} disconnect events" if discon else ""
        cards.append(InsightCard(
            card_type="ALERT",
            severity=severity,
            title=f"Soundbox online {uptime:.0f}% of the time this week",
            body=(
                f"Your device was active {uptime:.0f}% of the time{discon_str}. "
                "Offline periods delay audio payment confirmations. "
                "Check power supply, Wi-Fi/SIM connectivity, and try restarting the device."
            ),
            metric_snapshot={"device_uptime_pct": uptime, "disconnections": discon},
            cta_label="Check device health",
            cta_question="What is my soundbox health? How many times did my device disconnect this week?",
            source="rule_engine",
        ))

    pending = bundle.pending_settlement_amount
    if pending is not None and float(pending) > 10_000:
        severity = "HIGH" if float(pending) > 100_000 else "MEDIUM"
        cards.append(InsightCard(
            card_type="PAYOUT",
            severity=severity,
            title=f"{_fmt_inr(float(pending))} awaiting settlement credit",
            body=(
                f"You have {_fmt_inr(float(pending))} in transactions processed "
                "but not yet credited to your account. "
                "Review your settlement timeline or contact your relationship manager if this persists."
            ),
            metric_snapshot={"pending_settlement_amount": pending},
            cta_label="View settlement details",
            cta_question="What is my pending settlement amount? When will it be credited?",
            impact_rupees=float(pending),
            source="rule_engine",
        ))

    lag = bundle.settlement_lag_hours
    if lag is not None and float(lag) > 48:
        severity = "HIGH" if float(lag) > 72 else "MEDIUM"
        cards.append(InsightCard(
            card_type="PAYOUT",
            severity=severity,
            title=f"Settlements averaging {lag:.0f} hours",
            body=(
                f"Your settlements are taking {lag:.0f} hours on average "
                "from transaction to credit. "
                "Faster settlement products may reduce the gap between sale and cash receipt."
            ),
            metric_snapshot={"settlement_lag_hours": lag},
            cta_label="Review settlement timeline",
            cta_question="How long does my settlement take? What is my average settlement lag?",
            source="rule_engine",
        ))

    # Stale heartbeat alert: device not seen for > 48 hours
    heartbeat = bundle.last_heartbeat
    if heartbeat:
        try:
            lhb_dt = dt.datetime.fromisoformat(str(heartbeat).replace("Z", "+00:00"))
            if lhb_dt.tzinfo is None:
                lhb_dt = lhb_dt.replace(tzinfo=dt.timezone.utc)
            hours_since = (dt.datetime.now(tz=dt.timezone.utc) - lhb_dt).total_seconds() / 3600
            if hours_since > 48:
                severity = "HIGH" if hours_since > 72 else "MEDIUM"
                time_str = f"{hours_since / 24:.0f} days" if hours_since >= 48 else f"{hours_since:.0f} hours"
                cards.append(InsightCard(
                    card_type="ALERT",
                    severity=severity,
                    title=f"Device not seen online for {time_str}",
                    body=(
                        f"Your terminal last checked in {time_str} ago. "
                        "No heartbeat means the device may be offline, unplugged, or disconnected from the network. "
                        "Check power supply, Wi-Fi/SIM signal, and try restarting the soundbox."
                    ),
                    metric_snapshot={"last_heartbeat": heartbeat, "hours_since_heartbeat": round(hours_since, 1)},
                    cta_label="Check device health",
                    cta_question="What is my soundbox health? When was my device last online?",
                    source="rule_engine",
                ))
        except (ValueError, TypeError) as exc:
            logger.debug("rule_alerts: could not parse last_heartbeat=%r: %s", heartbeat, exc)

    # MoM GMV drop alert: current 30d vs previous 30d
    gmv_30d = bundle.success_gmv_30d
    gmv_prev = bundle.success_gmv_prev_30d
    if gmv_30d is not None and gmv_prev is not None and float(gmv_prev) > 0:
        pct_change = (float(gmv_30d) - float(gmv_prev)) / float(gmv_prev) * 100
        if pct_change < -30:
            severity = "HIGH" if pct_change < -50 else "MEDIUM"
            cards.append(InsightCard(
                card_type="ALERT",
                severity=severity,
                title=f"GMV dropped {abs(pct_change):.0f}% vs previous month",
                body=(
                    f"Your GMV this month ({_fmt_inr(float(gmv_30d))}) is "
                    f"{abs(pct_change):.0f}% lower than the previous 30 days ({_fmt_inr(float(gmv_prev))}). "
                    "Review recent failure trends, device health, and footfall."
                ),
                metric_snapshot={
                    "success_gmv_30d": gmv_30d,
                    "success_gmv_prev_30d": gmv_prev,
                    "mom_pct_change": round(pct_change, 1),
                },
                cta_label="Investigate GMV drop",
                cta_question=(
                    "Why has my GMV dropped? Show me my failure analysis and "
                    "transaction trend for the last 30 days."
                ),
                source="rule_engine",
            ))

    # Chargeback due / overdue alerts
    open_cb    = bundle.open_chargebacks
    overdue_cb = bundle.overdue_chargebacks
    due_soon   = bundle.due_soon_chargebacks
    cb_amount  = bundle.chargebacks_amount or 0.0

    if overdue_cb and overdue_cb > 0:
        cards.append(InsightCard(
            card_type="ALERT",
            severity="HIGH",
            title=f"{overdue_cb} chargeback{'s' if overdue_cb > 1 else ''} past due",
            body=(
                f"You have {overdue_cb} open chargeback{'s' if overdue_cb > 1 else ''} "
                "that missed the response deadline. Overdue chargebacks are typically auto-resolved "
                "against the merchant — contact your acquirer immediately to submit evidence or request an extension."
            ),
            metric_snapshot={"overdue_chargebacks": overdue_cb, "chargebacks_amount": cb_amount},
            cta_label="View chargebacks",
            cta_question="Show my open chargebacks. Which ones are overdue?",
            impact_rupees=cb_amount if cb_amount > 0 else None,
            source="rule_engine",
        ))
    elif due_soon and due_soon > 0:
        cards.append(InsightCard(
            card_type="ALERT",
            severity="MEDIUM",
            title=f"{due_soon} chargeback response{'s' if due_soon > 1 else ''} due in 3 days",
            body=(
                f"You have {due_soon} chargeback{'s' if due_soon > 1 else ''} with a response deadline "
                "within the next 3 days. Gather your transaction receipts and submit evidence now to "
                "avoid a default judgment."
            ),
            metric_snapshot={"due_soon_chargebacks": due_soon, "open_chargebacks": open_cb},
            cta_label="View chargebacks",
            cta_question="Show my chargebacks due soon. What evidence should I submit?",
            source="rule_engine",
        ))
    elif open_cb and open_cb > 0 and cb_amount > 10_000:
        cards.append(InsightCard(
            card_type="ALERT",
            severity="MEDIUM",
            title=f"{_fmt_inr(cb_amount)} in open chargebacks",
            body=(
                f"You have {open_cb} open chargeback{'s' if open_cb > 1 else ''} totalling "
                f"{_fmt_inr(cb_amount)}. Review your response deadlines and ensure you have "
                "submitted the required transaction evidence."
            ),
            metric_snapshot={"open_chargebacks": open_cb, "chargebacks_amount": cb_amount},
            cta_label="View chargebacks",
            cta_question=f"Show my {open_cb} open chargebacks and their deadlines.",
            impact_rupees=cb_amount,
            source="rule_engine",
        ))

    # Pending refunds alert
    open_refunds = bundle.open_refunds
    if open_refunds and open_refunds > 3:
        cards.append(InsightCard(
            card_type="PAYOUT",
            severity="LOW",
            title=f"{open_refunds} pending refund requests",
            body=(
                f"You have {open_refunds} refund requests in pending status. "
                "Pending refunds that stay unprocessed for more than 5-7 business days "
                "can convert to chargebacks — process or respond to them promptly."
            ),
            metric_snapshot={"open_refunds": open_refunds},
            cta_label="Review refunds",
            cta_question="Show my pending refunds.",
            source="rule_engine",
        ))

    # Reconciliation gap alert
    recon_amount = bundle.recon_unreconciled_amount or 0
    recon_days   = bundle.recon_missing_settlement_days or 0
    if recon_amount > 500 or recon_days >= 3:
        severity = "HIGH" if recon_amount > 10000 else "MEDIUM"
        cards.append(InsightCard(
            card_type="PAYOUT",
            severity=severity,
            title=f"₹{int(recon_amount):,} in unsettled transactions",
            body=(
                f"{recon_days} day{'s' if recon_days != 1 else ''} of transactions "
                f"totalling ₹{int(recon_amount):,} have no corresponding settlement record "
                "in the last 60 days. These funds may be stuck in the settlement pipeline. "
                "Run a reconciliation check to identify the affected terminal and dates."
            ),
            metric_snapshot={
                "unreconciled_amount": recon_amount,
                "missing_settlement_days": recon_days,
            },
            cta_label="Run reconciliation",
            cta_question="Show me my reconciliation report — which transactions are missing settlements?",
            source="rule_engine",
        ))

    # Credit pre-qualification nudge (PRODUCT card — only for strong or good tier)
    credit_tier    = bundle.credit_tier
    credit_product = bundle.credit_product
    credit_reason  = bundle.credit_reason
    if credit_tier in ("strong", "good") and credit_product and credit_reason:
        if credit_tier == "strong":
            title    = f"You may qualify for {credit_product} — up to ₹25L"
            severity = "LOW"
            cta_q    = "Am I eligible for ICICI Merchant OD? What are the requirements?"
        else:
            title    = f"Working capital options worth exploring"
            severity = "LOW"
            cta_q    = "What working capital products is ICICI offering for merchants like me?"

        cards.append(InsightCard(
            card_type="PRODUCT",
            severity=severity,
            title=title,
            body=credit_reason,
            metric_snapshot={"credit_tier": credit_tier, "recommended_product": credit_product},
            cta_label="Tell me more",
            cta_question=cta_q,
            product_name=credit_product,
            source="rule_engine",
        ))

    logger.info("rule_alerts: %d card(s) fired — %s", len(cards), [c.card_type for c in cards])
    return cards


# ---------------------------------------------------------------------------
# RM Advisory bridge
# ---------------------------------------------------------------------------

def _build_merchant_brief(bundle: SignalBundle) -> dict:
    """
    Assemble a compact merchant snapshot from the SignalBundle.
    Includes transaction, settlement, and chargeback-proxy context.
    Returns a dict with a `has_sufficient_data` flag.
    """
    attempts = float(bundle.attempts_30d or 0)
    gmv      = float(bundle.success_gmv_30d or 0)

    brief: dict[str, Any] = {
        # Identity
        "merchant_name":    bundle.merchant_name or bundle.merchant_id,
        "category":         bundle.merchant_category,
        "city":             bundle.business_city,
        "business_type":    bundle.nature_of_business,

        # Volume signals
        "attempts_30d":       attempts,
        "success_gmv_30d_inr": gmv,
        "success_rate_7d_pct": bundle.success_rate_7d,
        "success_rate_30d_pct": bundle.success_rate_30d,
        "avg_ticket_inr":     bundle.avg_ticket,

        # Payment mix
        "upi_share_pct":           bundle.upi_share_pct,
        "card_share_pct":          bundle.card_share_pct,
        "credit_card_share_pct":   bundle.credit_card_share_pct,
        "visa_mc_share_pct":       bundle.visa_mc_share_pct,
        "rupay_share_pct":         bundle.rupay_share_pct,

        # Settlement
        "net_settlement_30d_inr":  bundle.net_settlement_30d,
        "pending_settlement_inr":  bundle.pending_settlement_amount,
        "settlement_lag_hours":    bundle.settlement_lag_hours,

        # Infrastructure
        "terminal_count":  bundle.terminal_count,

        # Chargeback context — no dedicated chargebacks table in this schema;
        # reversal and refund signals serve as the proxy for dispute volume.
        "chargeback_data": "not_available_proxy_via_reversals",
    }

    pending = float(bundle.pending_settlement_amount or 0)
    # High pending settlement (>₹50K) is itself a strong signal — serve RM advisory
    # even if the merchant has fewer than _MIN_ATTEMPTS_30D transactions this period.
    brief["has_sufficient_data"] = (
        (attempts >= _MIN_ATTEMPTS_30D and gmv >= _MIN_GMV_30D)
        or pending > 50_000
    )
    return brief


def _build_narrative_signals(brief: dict) -> list[str]:
    """
    Convert the merchant brief into plain-English facts for the LLM.
    Each fact is one sentence the model can quote directly in card body text.
    """
    facts: list[str] = []

    gmv = brief.get("success_gmv_30d_inr")
    if gmv:
        facts.append(f"The merchant collected {_fmt_inr(float(gmv))} in successful transactions over the last 30 days.")

    sr7 = brief.get("success_rate_7d_pct")
    if sr7 is not None:
        facts.append(f"The 7-day success rate is {sr7:.1f}%.")

    avg = brief.get("avg_ticket_inr")
    if avg:
        facts.append(f"The average successful transaction value is {_fmt_inr(float(avg))}.")

    upi = brief.get("upi_share_pct")
    card = brief.get("card_share_pct")
    if upi is not None and card is not None:
        facts.append(f"Payment mix: {upi:.0f}% UPI, {card:.0f}% card.")

    cc = brief.get("credit_card_share_pct")
    if cc is not None:
        facts.append(f"Of card transactions, {cc:.0f}% are credit card.")

    rupay = brief.get("rupay_share_pct")
    if rupay is not None:
        facts.append(f"RuPay accounts for {rupay:.0f}% of card transactions.")

    pending = brief.get("pending_settlement_inr")
    if pending and float(pending) > 0:
        facts.append(f"{_fmt_inr(float(pending))} is pending settlement credit.")

    lag = brief.get("settlement_lag_hours")
    if lag:
        facts.append(f"Average settlement lag is {lag:.0f} hours.")

    net = brief.get("net_settlement_30d_inr")
    if net:
        facts.append(f"Net settled amount (30 days) is {_fmt_inr(float(net))}.")

    terms = brief.get("terminal_count")
    if terms:
        facts.append(f"The merchant has {terms} active terminal(s).")

    cat = brief.get("category")
    city = brief.get("city")
    if cat or city:
        loc = f" in {city}" if city else ""
        cat_str = f"{cat} merchant" if cat else "merchant"
        facts.append(f"This is a {cat_str}{loc}.")

    return facts


def _run_rm_advisory_cards(
    bundle: SignalBundle,
    kb: Any,
    groq_api_key: str,
    groq_model: str,
) -> list[InsightCard]:
    """
    Call rm_advisory_engine.run_rm_advisory() and convert results to InsightCards.
    RM cards carry richer metadata (id, lane, card_intent, actions, drivers, icon)
    in the InsightCard.extra field for the API layer to consume.
    Returns [] if data is insufficient or the RM engine fails.
    """
    from rm_advisory_engine import run_rm_advisory

    brief     = _build_merchant_brief(bundle)
    logger.info(
        "_run_rm_advisory_cards: sufficient_data=%s  attempts=%s  gmv=%s",
        brief.get("has_sufficient_data"),
        brief.get("attempts_30d"),
        brief.get("success_gmv_30d_inr"),
    )
    if not brief.get("has_sufficient_data"):
        logger.info(
            "RM advisory skipped for %s — below data threshold (min %d attempts, ₹%.0f GMV)",
            bundle.merchant_id, _MIN_ATTEMPTS_30D, _MIN_GMV_30D,
        )
        return []

    narrative = _build_narrative_signals(brief)
    logger.info("_run_rm_advisory_cards: %d narrative signal(s) built", len(narrative))
    logger.debug("narrative signals:\n%s", "\n".join(f"  • {s}" for s in narrative))

    rm_cards  = run_rm_advisory(brief, narrative, kb, groq_api_key, groq_model)
    logger.info("_run_rm_advisory_cards: run_rm_advisory returned %d card(s)", len(rm_cards))

    out: list[InsightCard] = []
    for rc in rm_cards:
        # Map RM card_intent → severity for sort ordering
        intent = rc.get("card_intent", "informed")
        severity: Literal["HIGH", "MEDIUM", "LOW"] = (
            "HIGH"   if intent == "sold_to"  else
            "MEDIUM" if intent == "supported" else
            "LOW"
        )

        # Pull first action as the CTA question for the rule-engine path
        actions    = rc.get("actions") or []
        cta_q      = actions[0] if actions else ""
        rm_type    = rc.get("type", "info")
        card_type_map = {"warning": "ALERT"}  # only warning RM cards bubble up as ALERT
        card_type: Literal["ALERT", "PAYOUT", "PRODUCT"] = card_type_map.get(rm_type, "PRODUCT")

        logger.info(
            "  → InsightCard: type=%s sev=%s intent=%s lane=%s title=%r",
            card_type, severity, intent, rc.get("lane", "growth"), rc.get("title", "")[:60],
        )
        out.append(InsightCard(
            card_type=card_type,
            severity=severity,
            title=rc.get("title", ""),
            body=rc.get("body", ""),
            confidence=rc.get("confidence"),
            impact_rupees=rc.get("impact_rupees"),
            cta_label="Ask DUX IQ",
            cta_question=cta_q,
            product_name=None,
            metric_snapshot={},
            source="rm_advisory_engine",
            extra={
                "id":          rc.get("id", ""),
                "lane":        rc.get("lane", "growth"),
                "card_intent": intent,
                "actions":     actions,
                "drivers":     rc.get("drivers") or [],
                "icon":        rc.get("icon", "💡"),
            },
        ))

    return out


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------

def get_signal_brief(ctx: Any) -> tuple[SignalBundle, list[InsightCard]]:
    """
    Fast signal scan — no LLM call.
    Runs gather_signals() + rule_alerts() only (skips RM advisory).
    Used for session-start briefing and system-prompt signal injection.
    Returns (bundle, alert_and_payout_cards).
    """
    bundle = gather_signals(ctx)
    cards  = _rule_alerts(bundle)
    return bundle, cards


def generate_insights(
    ctx: Any,
    groq_api_key: str,
    groq_model: str,
    kb: Any = None,
) -> list[InsightCard]:
    """
    Full pipeline: gather signals → rule alerts → product intelligence agent.
    Prints a one-line summary to stdout (visible in the Streamlit terminal).
    Returns cards sorted HIGH→LOW, ALERT→PAYOUT→PRODUCT.
    """
    logger.info("generate_insights START — merchant=%s  model=%s", ctx.merchant_id, groq_model)
    t_start = time.perf_counter()

    t0 = time.perf_counter()
    bundle = gather_signals(ctx)
    logger.info("generate_insights: gather_signals done in %.0fms", (time.perf_counter() - t0) * 1000)

    t0 = time.perf_counter()
    alert_cards   = _rule_alerts(bundle)
    logger.info("generate_insights: rule_alerts done in %.0fms — %d card(s)", (time.perf_counter() - t0) * 1000, len(alert_cards))

    t0 = time.perf_counter()
    product_cards = _run_rm_advisory_cards(bundle, kb, groq_api_key, groq_model)
    logger.info("generate_insights: rm_advisory done in %.0fms — %d card(s)", (time.perf_counter() - t0) * 1000, len(product_cards))

    all_cards = alert_cards + product_cards
    all_cards.sort(key=lambda c: (
        _TYPE_ORDER.get(c.card_type, 9),
        _SEV_ORDER.get(c.severity, 9),
    ))

    n_alert   = sum(1 for c in all_cards if c.card_type == "ALERT")
    n_payout  = sum(1 for c in all_cards if c.card_type == "PAYOUT")
    n_product = sum(1 for c in all_cards if c.card_type == "PRODUCT")
    total_ms  = (time.perf_counter() - t_start) * 1000

    logger.info(
        "generate_insights DONE — %d card(s) in %.0fms "
        "— alert=%d payout=%d product=%d  [%s]",
        len(all_cards), total_ms, n_alert, n_payout, n_product, ctx.merchant_id,
    )
    print(
        f"[DUX IQ Insights] {len(all_cards)} card(s) in {total_ms:.0f}ms "
        f"— {n_alert} alert · {n_payout} payout · {n_product} product"
        f"  [{bundle.merchant_id}]",
        flush=True,
    )

    return all_cards
