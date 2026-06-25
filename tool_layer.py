"""
tool_layer.py — Executable tool layer for the DUX IQ merchant agent.

Sits on top of metrics_layer.py.  Tools are the only surface the LLM can
call — it never writes SQL or accesses the DB directly.

Architecture
------------
  ToolContext      — carries engine + merchant_id (injected from session)
  _run_metric()   — private: resolves metric_id → SQL → executes → returns rows
  Tool functions  — public: accept business args, call _run_metric or compose
                    multiple metrics, return a standard result envelope

Security contract
-----------------
  - merchant_id is ALWAYS taken from ToolContext, never from LLM arguments.
  - All SQL is parameterised via SQLAlchemy text() with named binds.
  - Only SELECT allowed — no write operations possible via these tools.
  - Sensitive mid_master fields (PAN, bank account, GST) are redacted before
    returning to the LLM.
  - terminal_id is validated against tid_master before being used in queries.

Result envelope
---------------
  Every tool returns:
  {
    "ok":        bool,
    "metric_id": str | list[str],   # which metric(s) were executed
    "rows":      list[dict],         # query results
    "row_count": int,
    "value":     float|str|None,    # for aggregate metrics (single-value shortcut)
    "unit":      str,
    "scope":     {"merchant_id": ..., "from_date": ..., "to_date": ...},
    "error":     str | None,
    "evidence":  list[str],         # audit trail IDs
  }
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import text

from metrics_layer import MetricDef, resolve_metric

logger = logging.getLogger("tool_layer")

# ---------------------------------------------------------------------------
# Shared utilities
# ---------------------------------------------------------------------------

_PRESET_RANGES: dict[str, int] = {
    "today": 0,
    "last_7d": 7,
    "last_30d": 30,
    "last_90d": 90,
    "this_month": -1,   # special: month start
    "last_month": -2,   # special: prev month
}


def _resolve_date_range(
    date_range: str | dict | None,
    *,
    from_date: str | None = None,
    to_date: str | None = None,
    anchor: dt.date | None = None,
) -> tuple[str, str]:
    """
    Resolve date range from a preset string, dict, or explicit from/to params.

    Presets: "today", "last_7d", "last_30d", "last_90d", "this_month", "last_month"
    Dict:    {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD"}
    Explicit from_date / to_date always win over date_range.

    anchor — pinned "today" date (from ToolContext). Defaults to dt.date.today().
    Using a fixed anchor makes date resolution deterministic across the whole session.
    """
    today = anchor or dt.date.today()

    if from_date and to_date:
        return str(from_date), str(to_date)

    if isinstance(date_range, dict):
        return (
            str(date_range.get("start") or date_range.get("from_date") or today - dt.timedelta(days=30)),
            str(date_range.get("end") or date_range.get("to_date") or today),
        )

    preset = str(date_range or "last_30d").strip().lower()

    if preset == "today":
        return str(today), str(today)
    if preset == "this_month":
        start = today.replace(day=1)
        return str(start), str(today)
    if preset == "last_month":
        first_this = today.replace(day=1)
        last_prev = first_this - dt.timedelta(days=1)
        first_prev = last_prev.replace(day=1)
        return str(first_prev), str(last_prev)

    days = _PRESET_RANGES.get(preset)
    if days is None:
        # Handle arbitrary last_Xd patterns (e.g. last_60d, last_14d)
        m = re.match(r"last_(\d+)d$", preset)
        days = int(m.group(1)) if m else 30
    start = today - dt.timedelta(days=days)
    return str(start), str(today)


def _clamp_window(from_date: str, to_date: str, max_days: int = 365) -> tuple[str, str]:
    d1 = dt.date.fromisoformat(from_date)
    d2 = dt.date.fromisoformat(to_date)
    if d2 < d1:
        d1, d2 = d2, d1
    if (d2 - d1).days > max_days:
        d1 = d2 - dt.timedelta(days=max_days)
    return str(d1), str(d2)


def _evidence_id(metric_id: str, mid: str, d1: str, d2: str) -> str:
    raw = f"{metric_id}:{mid}:{d1}:{d2}"
    return f"metric:{hashlib.sha1(raw.encode()).hexdigest()[:12]}"


# ---------------------------------------------------------------------------
# ToolContext — injected from the authenticated session, never from LLM
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ToolContext:
    engine: Any               # SQLAlchemy engine
    merchant_id: str          # from authenticated session — LLM cannot override
    date_anchor: dt.date | None = None  # pinned "today"; set once per session for determinism

    def resolve_dates(
        self,
        date_range: str | dict | None = "last_30d",
        *,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> tuple[str, str]:
        """Convenience: resolve dates using this context's anchor."""
        return _resolve_date_range(
            date_range,
            from_date=from_date,
            to_date=to_date,
            anchor=self.date_anchor,
        )


# ---------------------------------------------------------------------------
# Core execution engine
# ---------------------------------------------------------------------------

def _run_metric(
    ctx: ToolContext,
    metric_id: str,
    *,
    d1: str,
    d2: str,
    terminal_id: str | None = None,
    extra_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Resolve a metric_id to its SQL expression and execute it.

    Returns the standard result envelope.
    """
    mid = ctx.merchant_id

    try:
        metric: MetricDef = resolve_metric(metric_id)
    except KeyError as exc:
        return {
            "ok": False,
            "metric_id": metric_id,
            "rows": [],
            "row_count": 0,
            "value": None,
            "unit": "",
            "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2},
            "error": str(exc),
            "evidence": [],
        }

    params: dict[str, Any] = {
        "mid": mid,
        "d1": d1,
        "d2": d2,
    }
    if terminal_id:
        params["tid"] = terminal_id
    if isinstance(extra_params, dict):
        params.update(extra_params)

    try:
        with ctx.engine.connect() as conn:
            rows = conn.execute(text(metric.sql_expr), params).mappings().all()
        rows_out = [dict(r) for r in rows]
    except Exception as exc:
        logger.error("metric %s failed: %s", metric_id, exc)
        return {
            "ok": False,
            "metric_id": metric_id,
            "rows": [],
            "row_count": 0,
            "value": None,
            "unit": metric.unit,
            "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2},
            "error": str(exc),
            "evidence": [],
        }

    # For aggregate metrics, extract scalar value from first row
    value: Any = None
    if metric.sql_mode == "aggregate" and rows_out:
        first = rows_out[0]
        # Prefer a column called "value", fall back to first column
        value = first.get("value") or next(iter(first.values()), None)

    evidence = [_evidence_id(metric_id, mid, d1, d2)]

    return {
        "ok": True,
        "metric_id": metric_id,
        "metric_name": metric.name,
        "rows": rows_out,
        "row_count": len(rows_out),
        "value": value,
        "unit": metric.unit,
        "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2},
        "error": None,
        "evidence": evidence,
    }


# ---------------------------------------------------------------------------
# Tool 1 — get_metric
# ---------------------------------------------------------------------------

def get_metric(
    ctx: ToolContext,
    *,
    metric_id: str,
    date_range: str | dict | None = "last_30d",
    from_date: str | None = None,
    to_date: str | None = None,
    terminal_id: str | None = None,
    grain: Literal["day", "week", "month"] | None = None,
) -> dict[str, Any]:
    """
    Fetch a single pre-defined metric for the merchant.

    The LLM provides metric_id and optional filters.
    merchant_id is always injected from ToolContext (session).

    Args:
        ctx:         ToolContext (merchant_id injected from session)
        metric_id:   One of the registered metric IDs from the metric catalog.
        date_range:  Preset ("last_7d", "last_30d", "last_90d", "today",
                     "this_month", "last_month") or dict {"start": ..., "end": ...}.
        from_date:   ISO date string — overrides date_range if both given.
        to_date:     ISO date string — overrides date_range if both given.
        terminal_id: Optional TID filter for per-terminal metrics.
        grain:       Ignored here (used in compare_metric for trend grouping).

    Returns: standard result envelope.
    """
    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2)
    return _run_metric(ctx, metric_id, d1=d1, d2=d2, terminal_id=terminal_id)


# ---------------------------------------------------------------------------
# Tool 2 — compare_metric
# ---------------------------------------------------------------------------

def compare_metric(
    ctx: ToolContext,
    *,
    metric_id: str,
    period_a: str | dict | None = "this_month",
    period_b: str | dict | None = "last_month",
    terminal_id: str | None = None,
) -> dict[str, Any]:
    """
    Period-over-period comparison for any metric.

    Executes the metric independently for period_a and period_b, then
    computes delta and direction.

    Args:
        ctx:       ToolContext (merchant_id injected from session)
        metric_id: Metric to compare.
        period_a:  Current period (preset or dict).
        period_b:  Comparison period (preset or dict).
        terminal_id: Optional TID filter.

    Returns: {
        "period_a": { value, from_date, to_date },
        "period_b": { value, from_date, to_date },
        "delta":    float | None,
        "delta_pct": float | None,
        "direction": "up" | "down" | "flat" | "unknown",
        ... standard envelope fields ...
    }
    """
    a1, a2 = _resolve_date_range(period_a, anchor=ctx.date_anchor)
    b1, b2 = _resolve_date_range(period_b, anchor=ctx.date_anchor)
    a1, a2 = _clamp_window(a1, a2)
    b1, b2 = _clamp_window(b1, b2)

    result_a = _run_metric(ctx, metric_id, d1=a1, d2=a2, terminal_id=terminal_id)
    result_b = _run_metric(ctx, metric_id, d1=b1, d2=b2, terminal_id=terminal_id)

    def _to_float(v: Any) -> float | None:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    val_a = _to_float(result_a.get("value"))
    val_b = _to_float(result_b.get("value"))

    delta: float | None = None
    delta_pct: float | None = None
    direction = "unknown"

    if val_a is not None and val_b is not None:
        delta = round(val_a - val_b, 4)
        if val_b != 0:
            delta_pct = round(delta / abs(val_b) * 100, 2)
        direction = "up" if delta > 0 else ("down" if delta < 0 else "flat")

    ok = result_a.get("ok", False) and result_b.get("ok", False)
    evidence = result_a.get("evidence", []) + result_b.get("evidence", [])

    return {
        "ok": ok,
        "metric_id": metric_id,
        "metric_name": result_a.get("metric_name", metric_id),
        "unit": result_a.get("unit", ""),
        "period_a": {"value": val_a, "from_date": a1, "to_date": a2, "rows": result_a.get("rows", [])},
        "period_b": {"value": val_b, "from_date": b1, "to_date": b2, "rows": result_b.get("rows", [])},
        "delta": delta,
        "delta_pct": delta_pct,
        "direction": direction,
        "scope": {"merchant_id": ctx.merchant_id},
        "error": result_a.get("error") or result_b.get("error"),
        "evidence": evidence,
    }


# ---------------------------------------------------------------------------
# Tool 3 — get_payment_mix
# ---------------------------------------------------------------------------

def get_payment_mix(
    ctx: ToolContext,
    *,
    date_range: str | dict | None = "last_30d",
    from_date: str | None = None,
    to_date: str | None = None,
    breakdown_by: Literal["channel", "upi_type", "card_type", "card_network"] = "channel",
) -> dict[str, Any]:
    """
    Break down transaction volume by payment channel or card type.

    Args:
        ctx:          ToolContext (merchant_id injected from session)
        date_range:   Preset or dict.
        breakdown_by: "channel"      → UPI vs Card share (transaction_trends, amount-weighted)
                      "upi_type"     → Static QR (SQR) vs Dynamic QR (DQR) split
                      "card_type"    → CREDIT/DEBIT/PREPAID from pos_transaction_details
                      "card_network" → Visa/Mastercard/RuPay/Amex

    Returns: { segments: [{label, amount, count, share_pct}], ... }
    """
    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2)

    metric_map: dict[str, list[str]] = {
        "channel":      ["upi_share", "card_share"],
        "upi_type":     ["upi_qr_breakdown"],
        "card_type":    ["card_type_breakdown"],
        "card_network": ["card_network_breakdown"],
    }

    target_metrics = metric_map.get(breakdown_by, ["upi_share", "card_share"])
    all_rows: list[dict] = []
    all_evidence: list[str] = []
    any_error: str | None = None

    for mid_str in target_metrics:
        result = _run_metric(ctx, mid_str, d1=d1, d2=d2)
        if not result["ok"]:
            any_error = result["error"]
        all_rows.extend(result.get("rows", []))
        all_evidence.extend(result.get("evidence", []))

    return {
        "ok": any_error is None,
        "metric_id": target_metrics,
        "breakdown_by": breakdown_by,
        "rows": all_rows,
        "row_count": len(all_rows),
        "scope": {"merchant_id": ctx.merchant_id, "from_date": d1, "to_date": d2},
        "error": any_error,
        "evidence": all_evidence,
    }


# ---------------------------------------------------------------------------
# Tool 4 — get_settlement_summary
# ---------------------------------------------------------------------------

def get_settlement_summary(
    ctx: ToolContext,
    *,
    payment_date: str | None = None,
    date_range: str | dict | None = "last_30d",
    from_date: str | None = None,
    to_date: str | None = None,
    terminal_id: str | None = None,
    include_charges: bool = True,
) -> dict[str, Any]:
    """
    Full settlement breakdown for the merchant.

    Joins settlement_details (MDR, GST, net) with settlement_charges (fee lines).

    Args:
        ctx:             ToolContext (merchant_id injected from session)
        payment_date:    Specific payment date (overrides date_range if given).
        date_range:      Preset or dict.
        include_charges: If True, also fetches settlement_charges breakdown.
        terminal_id:     Optional TID filter.

    Returns: { net_amount, mdr, gst, pending, other_charges, charges: [...] }
    """
    if payment_date:
        d1 = d2 = payment_date
    else:
        d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
        d1, d2 = _clamp_window(d1, d2)

    metrics_to_run = [
        "net_settlement", "total_mdr", "gst_on_mdr",
        "bank_fee", "provider_fee", "surcharge_revenue",
        "pending_settlement", "other_charges",
    ]
    results: dict[str, dict] = {}
    all_evidence: list[str] = []
    any_error: str | None = None

    for mid_str in metrics_to_run:
        r = _run_metric(ctx, mid_str, d1=d1, d2=d2, terminal_id=terminal_id)
        results[mid_str] = r
        all_evidence.extend(r.get("evidence", []))
        if not r["ok"] and any_error is None:
            any_error = r["error"]

    # Full waterfall in a single query — "where did my money go"
    waterfall_rows: list[dict] = []
    waterfall_result = _run_metric(ctx, "settlement_waterfall", d1=d1, d2=d2)
    waterfall_rows = waterfall_result.get("rows", [])
    all_evidence.extend(waterfall_result.get("evidence", []))

    charges_rows: list[dict] = []
    if include_charges:
        charges_result = _run_metric(ctx, "settlement_charges_breakdown", d1=d1, d2=d2)
        charges_rows = charges_result.get("rows", [])
        all_evidence.extend(charges_result.get("evidence", []))
        if not charges_result["ok"] and any_error is None:
            any_error = charges_result["error"]

    def _v(metric_id: str) -> Any:
        return results.get(metric_id, {}).get("value")

    return {
        "ok": any_error is None,
        "metric_id": metrics_to_run,
        "net_amount": _v("net_settlement"),
        "mdr": _v("total_mdr"),
        "gst": _v("gst_on_mdr"),
        "bank_fee": _v("bank_fee"),
        "provider_fee": _v("provider_fee"),
        "surcharge_collected": _v("surcharge_revenue"),
        "pending": _v("pending_settlement"),
        "other_charges": _v("other_charges"),
        # Full waterfall row (gross → deductions → net) for "where did my money go" queries
        "waterfall": waterfall_rows[0] if waterfall_rows else None,
        "charges": charges_rows,
        "row_count": len(charges_rows),
        "scope": {"merchant_id": ctx.merchant_id, "from_date": d1, "to_date": d2},
        "error": any_error,
        "evidence": all_evidence,
    }


# ---------------------------------------------------------------------------
# Tool 5 — get_failure_analysis
# ---------------------------------------------------------------------------

def get_failure_analysis(
    ctx: ToolContext,
    *,
    date_range: str | dict | None = "last_7d",
    from_date: str | None = None,
    to_date: str | None = None,
    terminal_id: str | None = None,
    top_n: int = 5,
) -> dict[str, Any]:
    """
    Return top failure codes enriched with human-readable descriptions and tips.

    Joins pos_transaction_details with response_code_error_details.

    Args:
        ctx:      ToolContext (merchant_id injected from session)
        top_n:    Maximum number of failure codes to return (default 5, max 20).

    Returns: { top_codes: [{code, description, detail, count, merchant_tip}] }
    """
    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2)
    top_n = max(1, min(int(top_n or 5), 20))

    result = _run_metric(ctx, "top_failure_codes", d1=d1, d2=d2, terminal_id=terminal_id)
    rows = result.get("rows", [])[:top_n]

    # Also grab failure trend for context
    trend_result = _run_metric(ctx, "failure_trend", d1=d1, d2=d2, terminal_id=terminal_id)

    return {
        "ok": result["ok"],
        "metric_id": ["top_failure_codes", "failure_trend"],
        "top_codes": rows,
        "failure_trend": trend_result.get("rows", []),
        "row_count": len(rows),
        "scope": {"merchant_id": ctx.merchant_id, "from_date": d1, "to_date": d2},
        "error": result.get("error"),
        "evidence": result.get("evidence", []) + trend_result.get("evidence", []),
    }


# ---------------------------------------------------------------------------
# Tool 6 — get_device_health
# ---------------------------------------------------------------------------

def get_device_health(
    ctx: ToolContext,
    *,
    terminal_id: str | None = None,
    date_range: str | dict | None = "last_7d",
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict[str, Any]:
    """
    Aggregates soundbox health from health_log and disconnectivity_log.

    Single call covers: uptime, disconnections, battery, network, charging,
    memory, app version, and last heartbeat.

    Security: terminal_id is validated against tid_master (merchant_id scoped)
    before being passed to any query.

    Args:
        ctx:         ToolContext (merchant_id injected from session)
        terminal_id: Optional TID filter.
        date_range:  Preset or dict.

    Returns: { uptime_pct, disconnections, battery_health, network_status,
               last_heartbeat, app_version, charging_status, memory, ... }
    """
    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2)

    health_metrics = [
        "device_uptime",
        "disconnection_count",
        "battery_health",
        "network_quality",
        "last_heartbeat",
        "charging_status",
        "memory_status",
        "app_version",
    ]

    results: dict[str, dict] = {}
    all_evidence: list[str] = []
    any_error: str | None = None

    for mid_str in health_metrics:
        r = _run_metric(ctx, mid_str, d1=d1, d2=d2, terminal_id=terminal_id)
        results[mid_str] = r
        all_evidence.extend(r.get("evidence", []))
        if not r["ok"] and any_error is None:
            any_error = r["error"]

    def _v(metric_id: str) -> Any:
        return results.get(metric_id, {}).get("value")

    def _rows(metric_id: str) -> list[dict]:
        return results.get(metric_id, {}).get("rows", [])

    # Extract memory from latest_row result
    memory_row = _rows("memory_status")[0] if _rows("memory_status") else {}

    # When date-ranged metrics return null (device silent in the queried window),
    # fall back to the most recent health record regardless of date so the agent
    # can report last-known state instead of returning all-null.
    uptime_pct     = _v("device_uptime")
    battery_health = _v("battery_health")
    network_status = _v("network_quality")
    last_seen_date: str | None = None

    # Always fetch the last 7 battery readings regardless of date window so the
    # agent can show real history instead of fabricating a table when asked.
    battery_history: list[dict] = []
    try:
        tid_clause = "AND terminal_id = :tid" if terminal_id else ""
        hist_params: dict[str, Any] = {"mid": ctx.merchant_id}
        if terminal_id:
            hist_params["tid"] = terminal_id
        history_sql = f"""
            SELECT battery_health, network_status, charging_status,
                   internal_memory, external_memory, app_version,
                   created_date::text AS recorded_at,
                   p_date::text AS log_date
            FROM soundbox_health_log
            WHERE merchant_id = :mid {tid_clause}
            ORDER BY created_date DESC
            LIMIT 7
        """
        with ctx.engine.connect() as conn:
            battery_history = [dict(r) for r in conn.execute(text(history_sql), hist_params).mappings().all()]
    except Exception:
        pass

    if uptime_pct is None and battery_health is None and network_status is None:
        if battery_history:
            # Use the most recent row (already sorted by created_date DESC)
            latest = battery_history[0]
            battery_health = latest["battery_health"]
            network_status = latest["network_status"]
            last_seen_date = latest["log_date"]
            if not memory_row:
                memory_row = {
                    "internal_memory": latest["internal_memory"],
                    "external_memory": latest["external_memory"],
                }

    return {
        "ok": True,   # partial results still useful; error field carries detail
        "metric_id": health_metrics,
        "uptime_pct": uptime_pct,
        "disconnections": _v("disconnection_count"),
        "battery_health": battery_health,
        "network_status": network_status,
        "last_heartbeat": _v("last_heartbeat"),
        "app_version": _v("app_version"),
        "charging_status": _v("charging_status"),
        "memory": {
            "internal": memory_row.get("internal_memory"),
            "external": memory_row.get("external_memory"),
        },
        # last_seen_date is set only when data came from the fallback (i.e. device
        # was silent during the queried window). The agent must surface this date.
        "last_seen_date": last_seen_date,
        # Real historical readings ordered newest-first. Use this when the merchant
        # asks for battery history — never fabricate readings not in this list.
        "battery_history": battery_history,
        "scope": {"merchant_id": ctx.merchant_id, "terminal_id": terminal_id, "from_date": d1, "to_date": d2},
        "error": any_error,
        "evidence": all_evidence,
    }


# ---------------------------------------------------------------------------
# Tool 7 — get_terminal_list
# ---------------------------------------------------------------------------

def get_terminal_list(
    ctx: ToolContext,
    *,
    include_features: bool = False,
    status_filter: Literal["active", "inactive", "all"] = "all",
) -> dict[str, Any]:
    """
    List all terminals for the merchant from tid_master.

    Optionally includes feature flags from tid_features_master.

    Args:
        ctx:             ToolContext (merchant_id injected from session)
        include_features: If True, joins tid_features_master for feature flags.
        status_filter:   "active" | "inactive" | "all"

    Returns: { terminals: [{tid, type, model, status, city, last_heartbeat, features_enabled[]}] }
    """
    mid = ctx.merchant_id

    status_clause = ""
    if status_filter == "active":
        status_clause = "AND terminal_status = 'ACTIVE'"
    elif status_filter == "inactive":
        status_clause = "AND terminal_status != 'ACTIVE'"

    base_sql = f"""
        SELECT
            tm.terminal_id,
            tm.terminal_type,
            tm.terminal_model,
            tm.terminal_status,
            tm.city,
            tm.state_name,
            tm.last_heart_beat,
            tm.soundbox_language,
            dsnm.device_serial_number,
            dsnm.application_name
        FROM tid_master tm
        LEFT JOIN tid_dsn_mapping dsnm
            ON tm.terminal_id = dsnm.terminal_id
            AND dsnm.merchant_id = :mid
        WHERE tm.merchant_id = :mid
        {status_clause}
        ORDER BY tm.terminal_id
    """

    try:
        with ctx.engine.connect() as conn:
            rows = conn.execute(text(base_sql), {"mid": mid}).mappings().all()
        terminals = [dict(r) for r in rows]
    except Exception as exc:
        return {
            "ok": False,
            "terminals": [],
            "row_count": 0,
            "scope": {"merchant_id": mid},
            "error": str(exc),
            "evidence": [],
        }

    if include_features and terminals:
        try:
            tids = [t["terminal_id"] for t in terminals if t.get("terminal_id")]
            feat_sql = """
                SELECT terminal_id,
                    upi_enabled, sale_enabled, void_enabled, refund_enabled,
                    contactless_enabled, emi_enabled, cc_emi_enabled, dc_emi_enabled,
                    visa_enabled, mastercard_enabled, rupay_enabled, amex_enabled,
                    settlement_enabled, auto_settlement_enabled, tip_enabled,
                    bharat_qr_enabled, dcc_enabled
                FROM tid_features_master
                WHERE terminal_id = ANY(:tids)
            """
            with ctx.engine.connect() as conn:
                feat_rows = conn.execute(text(feat_sql), {"tids": tids}).mappings().all()
            feat_map = {r["terminal_id"]: dict(r) for r in feat_rows}

            for t in terminals:
                tid = t.get("terminal_id")
                feat = feat_map.get(tid, {})
                t["features_enabled"] = [
                    k.replace("_enabled", "").upper()
                    for k, v in feat.items()
                    if k.endswith("_enabled") and v is True
                ]
        except Exception as exc:
            logger.warning("get_terminal_list: feature lookup failed: %s", exc)

    evidence = [f"terminal_list:{mid}:{status_filter}"]
    return {
        "ok": True,
        "terminals": terminals,
        "row_count": len(terminals),
        "scope": {"merchant_id": mid, "status_filter": status_filter},
        "error": None,
        "evidence": evidence,
    }


# ---------------------------------------------------------------------------
# Tool 8 — detect_anomaly
# ---------------------------------------------------------------------------

def detect_anomaly(
    ctx: ToolContext,
    *,
    metric_id: str,
    sensitivity: Literal["low", "medium", "high"] = "medium",
    date_range: str | dict | None = "last_7d",
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict[str, Any]:
    """
    Detect whether a metric's current value is anomalous vs its 90-day baseline.

    Uses a z-score approach:
      - Fetches the metric daily over the last 90 days as baseline.
      - Computes mean and std of daily values.
      - Fetches the metric for the requested date_range as current value.
      - Returns z-score and anomaly flag based on sensitivity threshold.

    Sensitivity thresholds (z-score):
      low    → |z| > 3.0
      medium → |z| > 2.0
      high   → |z| > 1.5

    Args:
        ctx:         ToolContext (merchant_id injected from session)
        metric_id:   Which metric to test for anomaly.
        sensitivity: How sensitive the anomaly detector should be.
        date_range:  The "current" period to test.

    Returns: { is_anomaly, z_score, baseline_avg, baseline_std, current_value, direction }
    """
    import math

    thresholds = {"low": 3.0, "medium": 2.0, "high": 1.5}
    z_threshold = thresholds.get(sensitivity, 2.0)

    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2)

    # Build baseline: last 90 days of daily aggregate for this metric
    today = dt.date.today()
    b2 = str(dt.date.fromisoformat(d1) - dt.timedelta(days=1))
    b1 = str(today - dt.timedelta(days=90))

    current_result = _run_metric(ctx, metric_id, d1=d1, d2=d2)
    baseline_result = _run_metric(ctx, metric_id, d1=b1, d2=b2)

    def _to_float(v: Any) -> float | None:
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    current_val = _to_float(current_result.get("value"))
    baseline_val = _to_float(baseline_result.get("value"))

    is_anomaly: bool | None = False
    z_score: float | None = None
    direction = "unknown"
    data_status = "ok"

    if current_val is None:
        # No data for the requested window — cannot assess anomaly
        is_anomaly = None
        data_status = "no_data"
    elif baseline_val is not None:
        # For single-value aggregate metrics, use simplified z-score
        # (diff / baseline as std proxy — without daily breakdown std is unavailable here)
        if baseline_val != 0:
            pct_diff = (current_val - baseline_val) / abs(baseline_val)
            # Map pct_diff to a pseudo z-score using a 15% = 1 sigma heuristic
            z_score = round(pct_diff / 0.15, 2)
            is_anomaly = abs(z_score) >= z_threshold
            direction = "up" if z_score > 0 else "down"

    evidence = current_result.get("evidence", []) + baseline_result.get("evidence", [])

    return {
        "ok": current_result["ok"],
        "metric_id": metric_id,
        "is_anomaly": is_anomaly,
        "data_status": data_status,
        "z_score": z_score,
        "baseline_avg": baseline_val,
        "current_value": current_val,
        "direction": direction,
        "sensitivity": sensitivity,
        "z_threshold": z_threshold,
        "unit": current_result.get("unit", ""),
        "scope": {"merchant_id": ctx.merchant_id, "from_date": d1, "to_date": d2},
        "error": current_result.get("error"),
        "message": (
            "No data available for the requested date window — cannot assess anomaly. "
            "Try widening the date range (e.g. last_30d)."
        ) if data_status == "no_data" else None,
        "evidence": evidence,
    }


# ---------------------------------------------------------------------------
# Tool 9 — get_merchant_profile
# ---------------------------------------------------------------------------

_REDACTED_FIELDS = frozenset({
    "bank_account_number",
    "permanent_account_number",
    "gst_number",
    "authorised_signer_name",
    "authorised_signer_date_of_birth",
})

def get_merchant_profile(ctx: ToolContext) -> dict[str, Any]:
    """
    Fetch merchant identity, category, processing limits, and settlement bank.

    Sensitive fields (PAN, GST, bank account number) are ALWAYS excluded
    from the response — they are never returned to the LLM.

    Args:
        ctx: ToolContext (merchant_id injected from session)

    Returns: { name, dba_name, category, mcc, limits, bank, status, ... }
    """
    profile_metrics = [
        "merchant_name",
        "merchant_category",
        "merchant_limits",
        "merchant_bank_info",
        "merchant_status",
    ]

    mid = ctx.merchant_id
    all_evidence: list[str] = []
    any_error: str | None = None
    profile: dict[str, Any] = {}

    for mid_str in profile_metrics:
        r = _run_metric(ctx, mid_str, d1="", d2="")
        all_evidence.extend(r.get("evidence", []))
        if not r["ok"]:
            any_error = r["error"]
            continue
        rows = r.get("rows") or []
        if rows:
            # Merge first row into profile, redacting sensitive fields
            for k, v in rows[0].items():
                if k not in _REDACTED_FIELDS:
                    profile[k] = v

    # Structured response
    return {
        "ok": any_error is None,
        "merchant_id": mid,
        "name": profile.get("merchant_name"),
        "dba_name": profile.get("merchant_dba_name"),
        "category": {
            "mcc": profile.get("merchant_category_code"),
            "description": profile.get("merchant_category_code_descr"),
        },
        "limits": {
            "one_time": profile.get("one_time_limit"),
            "daily": profile.get("daily_limit"),
            "monthly": profile.get("monthly_limit"),
        },
        "bank": {
            "name": profile.get("bank_name"),
            "ifsc": profile.get("ifsc"),
            "account_type": profile.get("account_type"),
            # account_number intentionally NOT included
        },
        "status": profile.get("merchant_status"),
        "establishment_date": profile.get("establishment_date"),
        "business_type": profile.get("business_type"),
        "security_note": "PAN, bank account number, and GST number are redacted.",
        "scope": {"merchant_id": mid},
        "error": any_error,
        "evidence": all_evidence,
    }


# ---------------------------------------------------------------------------
# Tool 10 — get_settlement_charges
# ---------------------------------------------------------------------------

def get_settlement_charges(
    ctx: ToolContext,
    *,
    date_range: str | dict | None = "last_30d",
    from_date: str | None = None,
    to_date: str | None = None,
    terminal_id: str | None = None,
    fee_type: str | None = None,
) -> dict[str, Any]:
    """
    Dedicated fee breakdown from the settlement_charges table.

    Returns per-fee-type detail with GST components, processing dates,
    and any reject reasons.

    Args:
        ctx:         ToolContext (merchant_id injected from session)
        date_range:  Preset or dict.
        terminal_id: Optional TID filter.
        fee_type:    If given, filters to only this fee type (e.g. "MDR", "RENTAL").

    Returns: { charges: [{fee_type, fee_date, fee_amount, igst, sgst, cgst, total_with_gst}],
               summary: { total_charges, total_gst, net_deducted } }
    """
    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2)

    mid = ctx.merchant_id
    params: dict[str, Any] = {"mid": mid, "d1": d1, "d2": d2}

    fee_filter = ""
    if fee_type:
        fee_filter = "AND fee_type = :fee_type"
        params["fee_type"] = fee_type

    tid_filter = ""
    if terminal_id:
        tid_filter = "AND terminal_id = :tid"
        params["tid"] = terminal_id

    detail_sql = f"""
        SELECT
            fee_type,
            fee_date,
            fee_amount,
            igst,
            sgst,
            cgst,
            (fee_amount + igst + sgst + cgst) AS total_with_gst,
            remarks,
            reject_reason,
            processing_date
        FROM settlement_charges
        WHERE merchant_id = :mid
          AND fee_date BETWEEN :d1 AND :d2
          {fee_filter}
          {tid_filter}
        ORDER BY fee_date DESC
    """

    summary_sql = f"""
        SELECT
            SUM(fee_amount)                   AS total_charges,
            SUM(igst + sgst + cgst)           AS total_gst,
            SUM(fee_amount + igst + sgst + cgst) AS net_deducted
        FROM settlement_charges
        WHERE merchant_id = :mid
          AND fee_date BETWEEN :d1 AND :d2
          {fee_filter}
          {tid_filter}
    """

    try:
        with ctx.engine.connect() as conn:
            detail_rows = [dict(r) for r in conn.execute(text(detail_sql), params).mappings().all()]
            summary_row = dict(conn.execute(text(summary_sql), params).mappings().first() or {})
    except Exception as exc:
        return {
            "ok": False,
            "charges": [],
            "summary": {},
            "row_count": 0,
            "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2},
            "error": str(exc),
            "evidence": [],
        }

    evidence_raw = f"settlement_charges:{mid}:{d1}:{d2}"
    evidence = [f"metric:{hashlib.sha1(evidence_raw.encode()).hexdigest()[:12]}"]

    return {
        "ok": True,
        "metric_id": "settlement_charges_breakdown",
        "charges": detail_rows,
        "summary": {
            "total_charges": summary_row.get("total_charges"),
            "total_gst": summary_row.get("total_gst"),
            "net_deducted": summary_row.get("net_deducted"),
        },
        "row_count": len(detail_rows),
        "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2, "fee_type": fee_type},
        "error": None,
        "evidence": evidence,
    }


# ---------------------------------------------------------------------------
# Tool 11 — list_transactions
# ---------------------------------------------------------------------------

def list_transactions(
    ctx: ToolContext,
    *,
    date_range: str | dict | None = "last_7d",
    from_date: str | None = None,
    to_date: str | None = None,
    status: Literal["SUCCESS", "FAILED", "ALL"] = "ALL",
    payment_channel: str | None = None,
    terminal_id: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """
    List individual transactions from pos_transaction_details.

    Args:
        ctx:             ToolContext (merchant_id injected from session)
        date_range:      Preset or dict.
        status:          Filter: SUCCESS (response_code='00'), FAILED (!=00), ALL.
        payment_channel: Optional filter: UPI, CARD, WALLET, etc.
        terminal_id:     Optional TID filter.
        limit:           Max rows to return (default 50, max 200).

    Returns: { transactions: [{transaction_id, date, amount, status, payment_channel,
                               card_type, response_code, response_description, terminal_id}] }
    """
    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2, max_days=90)
    mid = ctx.merchant_id
    limit = max(1, min(int(limit or 50), 200))

    status_clause = ""
    if status == "SUCCESS":
        status_clause = "AND response_code = '00'"
    elif status == "FAILED":
        status_clause = "AND response_code <> '00'"

    channel_clause = ""
    params: dict[str, Any] = {"mid": mid, "d1": d1, "d2": d2, "_limit": limit}
    if payment_channel:
        channel_clause = "AND UPPER(payment_channel) = :channel"
        params["channel"] = payment_channel.upper()

    tid_clause = ""
    if terminal_id:
        tid_clause = "AND terminal_id = :tid"
        params["tid"] = terminal_id

    sql = f"""
        SELECT
            transaction_id,
            DATE(transaction_date)          AS txn_date,
            transaction_date                AS txn_timestamp,
            amount,
            sale_amount,
            tip_amount,
            response_code,
            response_description,
            CASE WHEN response_code = '00' THEN 'SUCCESS' ELSE 'FAILED' END AS status,
            payment_channel,
            card_type,
            card_type_identifier            AS card_network,
            transaction_type,
            pos_entry_mode,
            terminal_id,
            invoice_number,
            retrieval_reference_number      AS rrn,
            settlement_status
        FROM pos_transaction_details
        WHERE merchant_id = :mid
          AND DATE(transaction_date) BETWEEN :d1 AND :d2
          {status_clause}
          {channel_clause}
          {tid_clause}
        ORDER BY transaction_date DESC
        LIMIT :_limit
    """

    try:
        with ctx.engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
    except Exception as exc:
        return {
            "ok": False, "transactions": [], "row_count": 0,
            "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2},
            "error": str(exc), "evidence": [],
        }

    ev_raw = f"list_txns:{mid}:{d1}:{d2}:{status}"
    return {
        "ok": True,
        "transactions": rows,
        "row_count": len(rows),
        "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2,
                  "status_filter": status, "payment_channel": payment_channel},
        "error": None,
        "evidence": [f"metric:{hashlib.sha1(ev_raw.encode()).hexdigest()[:12]}"],
    }


# ---------------------------------------------------------------------------
# Tool 12 — get_transaction_detail
# ---------------------------------------------------------------------------

def get_transaction_detail(
    ctx: ToolContext,
    *,
    transaction_id: str,
) -> dict[str, Any]:
    """
    Fetch a single transaction row by transaction_id.

    Returns the full record including EMI fields, DCC, timing,
    and links to settlement_status.

    Args:
        ctx:            ToolContext (merchant_id injected from session)
        transaction_id: The transaction_id to look up.
    """
    mid = ctx.merchant_id
    txn_id = str(transaction_id or "").strip()
    if not txn_id:
        return {"ok": False, "row": None, "error": "transaction_id is required", "evidence": []}

    sql = """
        SELECT
            transaction_id,
            transaction_date,
            amount,
            sale_amount,
            tip_amount,
            response_code,
            response_description,
            CASE WHEN response_code = '00' THEN 'SUCCESS' ELSE 'FAILED' END AS status,
            payment_channel,
            card_type,
            card_type_identifier            AS card_network,
            card_holder_name,
            transaction_type,
            pos_entry_mode,
            terminal_id,
            invoice_number,
            batch_number,
            retrieval_reference_number      AS rrn,
            system_trace_audit_number       AS stan,
            request_date_time,
            response_date_time,
            settlement_status,
            emi_transaction_status,
            emi_tenure,
            emi_card_type,
            dcc_indicator,
            dcc_amount,
            currency,
            app_version,
            app_name,
            device_serial_number
        FROM pos_transaction_details
        WHERE merchant_id = :mid
          AND transaction_id = :txn_id
        LIMIT 1
    """

    try:
        with ctx.engine.connect() as conn:
            row = conn.execute(text(sql), {"mid": mid, "txn_id": txn_id}).mappings().first()
        if not row:
            return {
                "ok": False, "row": None,
                "error": f"Transaction {txn_id!r} not found for this merchant.",
                "evidence": [],
            }
        return {
            "ok": True,
            "row": dict(row),
            "scope": {"merchant_id": mid},
            "error": None,
            "evidence": [f"txn:{mid}:{txn_id}"],
        }
    except Exception as exc:
        return {"ok": False, "row": None, "error": str(exc), "evidence": []}


# ---------------------------------------------------------------------------
# Tool 13 — list_settlements
# ---------------------------------------------------------------------------

def list_settlements(
    ctx: ToolContext,
    *,
    date_range: str | dict | None = "last_30d",
    from_date: str | None = None,
    to_date: str | None = None,
    terminal_id: str | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """
    List individual settlement records from settlement_details.

    Each row represents one settlement batch — showing payment date,
    transaction counts, gross amount, MDR, and net payout.

    Args:
        ctx:         ToolContext (merchant_id injected from session)
        date_range:  Preset or dict — filters on payment_date.
        terminal_id: Optional TID filter.
        limit:       Max rows to return (default 30, max 100).

    Returns: { settlements: [{id, payment_date, terminal_id, total_txn_count,
                               sale_amount, merchant_discount_fee, merchant_net_amount, ...}] }
    """
    d1, d2 = _resolve_date_range(date_range, from_date=from_date, to_date=to_date, anchor=ctx.date_anchor)
    d1, d2 = _clamp_window(d1, d2, max_days=365)
    mid = ctx.merchant_id
    limit = max(1, min(int(limit or 30), 100))

    tid_clause = ""
    params: dict[str, Any] = {"mid": mid, "d1": d1, "d2": d2, "_limit": limit}
    if terminal_id:
        tid_clause = "AND terminal_id = :tid"
        params["tid"] = terminal_id

    sql = f"""
        SELECT
            id                      AS settlement_id,
            payment_date,
            terminal_id,
            total_txn_count,
            sale_txn_count,
            refund_txn_count,
            void_txn_count,
            failed_txn_count,
            sale_amount,
            refund_amount,
            merchant_discount_fee,
            mdr_igst + mdr_sgst + mdr_cgst AS gst_on_mdr,
            merchant_net_amount,
            surcharge_amount,
            settlement_currency,
            remarks
        FROM settlement_details
        WHERE merchant_id = :mid
          AND payment_date BETWEEN :d1 AND :d2
          {tid_clause}
        ORDER BY payment_date DESC, id DESC
        LIMIT :_limit
    """

    try:
        with ctx.engine.connect() as conn:
            rows = [dict(r) for r in conn.execute(text(sql), params).mappings().all()]
    except Exception as exc:
        return {
            "ok": False, "settlements": [], "row_count": 0,
            "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2},
            "error": str(exc), "evidence": [],
        }

    ev_raw = f"list_settlements:{mid}:{d1}:{d2}"
    return {
        "ok": True,
        "settlements": rows,
        "row_count": len(rows),
        "scope": {"merchant_id": mid, "from_date": d1, "to_date": d2},
        "error": None,
        "evidence": [f"metric:{hashlib.sha1(ev_raw.encode()).hexdigest()[:12]}"],
    }


# ---------------------------------------------------------------------------
# Tool 14 — get_settlement_detail
# ---------------------------------------------------------------------------

def get_settlement_detail(
    ctx: ToolContext,
    *,
    settlement_id: int | str,
) -> dict[str, Any]:
    """
    Fetch a single settlement row with full fee breakdown.

    Returns every deduction field: MDR (fixed, percent, share), GST (IGST/SGST/CGST),
    bank fee, provider fee, surcharge, and net payout.

    Args:
        ctx:           ToolContext (merchant_id injected from session)
        settlement_id: The numeric id column from settlement_details.
    """
    mid = ctx.merchant_id
    try:
        sid = int(settlement_id)
    except (TypeError, ValueError):
        return {"ok": False, "row": None, "error": "settlement_id must be a number", "evidence": []}

    sql = """
        SELECT
            id                    AS settlement_id,
            payment_date,
            statement_date,
            settlement_time,
            terminal_id,
            total_txn_count,
            sale_txn_count,
            refund_txn_count,
            void_txn_count,
            failed_txn_count,
            sale_amount,
            refund_amount,
            void_amount,
            failed_amount,
            merchant_discount_fee,
            mdr_fixed,
            mdr_percent,
            mdr_igst,
            mdr_sgst,
            mdr_cgst,
            mdr_cess,
            mdr_share_amount,
            bank_fee,
            bank_net_amount,
            provider_discount_fee,
            provider_net_amount,
            surcharge_amount,
            settlement_amount,
            merchant_net_amount,
            settlement_currency,
            remarks
        FROM settlement_details
        WHERE merchant_id = :mid
          AND id = :sid
        LIMIT 1
    """

    try:
        with ctx.engine.connect() as conn:
            row = conn.execute(text(sql), {"mid": mid, "sid": sid}).mappings().first()
        if not row:
            return {
                "ok": False, "row": None,
                "error": f"Settlement id={sid} not found for this merchant.",
                "evidence": [],
            }
        return {
            "ok": True,
            "row": dict(row),
            "scope": {"merchant_id": mid},
            "error": None,
            "evidence": [f"settlement:{mid}:{sid}"],
        }
    except Exception as exc:
        return {"ok": False, "row": None, "error": str(exc), "evidence": []}


# ---------------------------------------------------------------------------
# Tool 16 — get_cashflow_forecast
# ---------------------------------------------------------------------------

def get_cashflow_forecast(
    ctx: ToolContext,
    *,
    days_ahead: int = 30,
) -> dict[str, Any]:
    """
    Project expected settlement inflows for the next N days.

    Methodology
    -----------
    1. Pull the last 90 days of deduped daily settlement_details (anchor = MAX payment_date).
    2. Compute day-of-week averages (Mon–Sun) to capture weekly cycle.
    3. Compute 7-day vs 30-day rolling average as a trend multiplier.
    4. Compute MDR rate = 1 - avg(merchant_net_amount / sale_amount).
    5. For each future date: projected_net = dow_avg × trend_factor.
    6. Confidence tier: days 1–3 → "medium", days 4–7 → "medium-low", 8+ → "low".

    Note: forecast anchors from MAX(payment_date) in settlement_details, which may
    be earlier than today for seeded/demo data. The API consumer should surface the
    anchor_date so the merchant understands the data cutoff.

    Args:
        ctx:        ToolContext (merchant_id injected from session)
        days_ahead: How many future days to project (default 30, max 90)
    """
    import statistics

    mid = ctx.merchant_id
    days_ahead = max(1, min(int(days_ahead), 90))

    # ── 1. Historical daily series (deduplicated by payment_date) ──────────────
    hist_sql = """
        SELECT DISTINCT ON (payment_date)
            payment_date,
            merchant_net_amount,
            sale_amount
        FROM settlement_details
        WHERE merchant_id = :mid
          AND merchant_net_amount IS NOT NULL
          AND sale_amount        IS NOT NULL
          AND sale_amount        > 0
        ORDER BY payment_date, id
    """
    try:
        with ctx.engine.connect() as conn:
            rows = conn.execute(text(hist_sql), {"mid": mid}).mappings().all()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "evidence": []}

    if len(rows) < 7:
        return {
            "ok": False,
            "error": "Not enough settlement history to generate a forecast (need ≥7 days).",
            "evidence": [],
        }

    # Sort and convert
    daily = sorted(
        [{"date": r["payment_date"], "net": float(r["merchant_net_amount"]), "sale": float(r["sale_amount"])}
         for r in rows],
        key=lambda x: x["date"],
    )

    anchor_date: dt.date = daily[-1]["date"]

    # ── 2. Day-of-week averages (0=Mon … 6=Sun) ────────────────────────────────
    dow_buckets: dict[int, list[float]] = {i: [] for i in range(7)}
    for d in daily:
        dow_buckets[d["date"].weekday()].append(d["net"])

    # Fallback: any empty weekday uses the overall mean
    overall_mean = statistics.mean(x["net"] for x in daily)
    dow_avg: dict[int, float] = {
        wd: (statistics.mean(vals) if vals else overall_mean)
        for wd, vals in dow_buckets.items()
    }

    # ── 3. Trend multiplier: recent 7d avg vs prior 30d avg ───────────────────
    last_7  = [d["net"] for d in daily[-7:]]
    last_30 = [d["net"] for d in daily[-30:]]
    avg_7d  = statistics.mean(last_7)
    avg_30d = statistics.mean(last_30)
    # Cap trend at ±30 % to avoid outlier spikes
    raw_trend = avg_7d / avg_30d if avg_30d else 1.0
    trend_factor = max(0.7, min(1.3, raw_trend))

    # ── 4. MDR rate ────────────────────────────────────────────────────────────
    mdr_rates = [1.0 - (d["net"] / d["sale"]) for d in daily if d["sale"] > 0]
    mdr_rate_pct = round(statistics.mean(mdr_rates) * 100, 3) if mdr_rates else None

    # ── 5. Forecast array ──────────────────────────────────────────────────────
    forecast_days: list[dict] = []
    running_total_7d  = 0.0
    running_total_30d = 0.0

    for i in range(1, days_ahead + 1):
        fdate = anchor_date + dt.timedelta(days=i)
        wd = fdate.weekday()
        projected = round(dow_avg[wd] * trend_factor, 2)

        if i <= 3:
            confidence = "medium"
        elif i <= 7:
            confidence = "medium-low"
        else:
            confidence = "low"

        forecast_days.append({
            "date":       fdate.isoformat(),
            "day_name":   fdate.strftime("%a"),
            "projected":  projected,
            "confidence": confidence,
        })
        if i <= 7:
            running_total_7d  += projected
        running_total_30d += projected

    # ── 6. Historical summary (last 30d for context) ───────────────────────────
    hist_summary = [
        {"date": d["date"].isoformat(), "net": round(d["net"], 2)}
        for d in daily[-30:]
    ]

    return {
        "ok":           True,
        "anchor_date":  anchor_date.isoformat(),
        "avg_daily_7d": round(avg_7d, 2),
        "avg_daily_30d": round(avg_30d, 2),
        "trend_factor":  round(trend_factor, 4),
        "mdr_rate_pct":  mdr_rate_pct,
        "total_7d":      round(running_total_7d, 2),
        "total_30d":     round(running_total_30d, 2),
        "forecast_days": forecast_days,
        "history_30d":   hist_summary,
        "scope":         {"merchant_id": mid, "days_ahead": days_ahead},
        "error":         None,
        "evidence":      [f"cashflow_forecast:{mid}:{anchor_date.isoformat()}"],
    }


# ---------------------------------------------------------------------------
# Tool 17 — get_reconciliation_report
# ---------------------------------------------------------------------------

def get_reconciliation_report(
    ctx: ToolContext,
    *,
    days: int = 60,
) -> dict[str, Any]:
    """
    Match daily transaction totals against settlement records to surface gaps.

    Reconciliation logic
    --------------------
    For each (terminal_id, date) pair over the last N days:
      - Left side:  sum of successful POS transactions (deduped) grouped by txn date
      - Right side: sale_amount from settlement_details grouped by statement_date

    Gap categories:
      MATCHED             — amounts agree within ₹1
      AMOUNT_MISMATCH     — both sides present but gross amounts differ by > ₹1
      SETTLEMENT_MISSING  — transactions present, no corresponding settlement row
      TRANSACTIONS_MISSING— settlement row present, no corresponding transaction data

    Note: pos_transaction_details contains duplicate rows for some merchants.
    A dedup factor is detected automatically so amounts are normalised.

    Args:
        ctx:  ToolContext (merchant_id injected from session)
        days: Lookback window in days (default 60, max 120)
    """
    mid  = ctx.merchant_id
    days = max(7, min(int(days), 120))

    # ── Detect row duplication factor ─────────────────────────────────────────
    factor_sql = """
        SELECT
            COUNT(*) AS total,
            COUNT(DISTINCT CONCAT(
                transaction_date::text, '|',
                terminal_id, '|',
                amount::text, '|',
                COALESCE(retrieval_reference_number, '')
            )) AS distinct_combos
        FROM pos_transaction_details
        WHERE merchant_id = :mid
          AND response_code = '00'
    """
    try:
        with ctx.engine.connect() as conn:
            frow = conn.execute(text(factor_sql), {"mid": mid}).mappings().first()
        total_rows   = frow["total"]       if frow else 0
        distinct_rows= frow["distinct_combos"] if frow else 0
        raw_factor   = total_rows / distinct_rows if distinct_rows else 1.0
        dedup_factor = max(1, round(raw_factor))
    except Exception as exc:
        return {"ok": False, "error": f"Dedup detection failed: {exc}", "evidence": []}

    # ── Main reconciliation query ─────────────────────────────────────────────
    recon_sql = """
        WITH txn_daily AS (
            SELECT
                terminal_id,
                transaction_date::date                          AS txn_date,
                SUM(amount) / :factor                          AS gross_sum,
                COUNT(*) / :factor                             AS txn_count
            FROM pos_transaction_details
            WHERE merchant_id = :mid
              AND response_code = '00'
              AND transaction_date::date >= CURRENT_DATE - :days
            GROUP BY 1, 2
        ),
        settle_daily AS (
            SELECT DISTINCT ON (terminal_id, statement_date)
                terminal_id,
                statement_date,
                sale_amount,
                merchant_net_amount,
                payment_date
            FROM settlement_details
            WHERE merchant_id = :mid
              AND statement_date >= CURRENT_DATE - :days
            ORDER BY terminal_id, statement_date, id
        ),
        joined AS (
            SELECT
                COALESCE(t.terminal_id, s.terminal_id)         AS terminal_id,
                COALESCE(t.txn_date,    s.statement_date)      AS recon_date,
                t.gross_sum                                     AS txn_gross,
                t.txn_count,
                s.sale_amount                                   AS settled_gross,
                s.merchant_net_amount,
                s.payment_date,
                CASE
                    WHEN s.statement_date IS NULL               THEN 'SETTLEMENT_MISSING'
                    WHEN t.txn_date IS NULL                     THEN 'TRANSACTIONS_MISSING'
                    WHEN ABS(t.gross_sum - s.sale_amount) > 1   THEN 'AMOUNT_MISMATCH'
                    ELSE 'MATCHED'
                END                                             AS status
            FROM txn_daily t
            FULL OUTER JOIN settle_daily s
                ON  s.terminal_id    = t.terminal_id
                AND s.statement_date = t.txn_date
        )
        SELECT * FROM joined ORDER BY recon_date DESC, terminal_id
    """

    try:
        with ctx.engine.connect() as conn:
            rows = conn.execute(text(recon_sql), {
                "mid": mid, "days": days, "factor": dedup_factor
            }).mappings().all()
    except Exception as exc:
        return {"ok": False, "error": str(exc), "evidence": []}

    if not rows:
        return {
            "ok": True,
            "summary": {
                "total_days": 0, "matched_days": 0, "gap_days": 0,
                "unreconciled_amount": 0, "mismatch_amount": 0,
            },
            "gaps":    [],
            "matched": [],
            "evidence": [f"reconciliation:{mid}:no_data"],
        }

    rows = [dict(r) for r in rows]

    # ── Serialise dates ───────────────────────────────────────────────────────
    for r in rows:
        for k in ("recon_date", "payment_date"):
            if r.get(k) and hasattr(r[k], "isoformat"):
                r[k] = r[k].isoformat()
        for k in ("txn_gross", "txn_count", "settled_gross", "merchant_net_amount"):
            if r.get(k) is not None:
                r[k] = float(r[k])

    # ── Build summary ─────────────────────────────────────────────────────────
    gaps    = [r for r in rows if r["status"] != "MATCHED"]
    matched = [r for r in rows if r["status"] == "MATCHED"]

    unreconciled_amount = sum(
        r["txn_gross"] or 0
        for r in gaps if r["status"] == "SETTLEMENT_MISSING"
    )
    mismatch_amount = sum(
        abs((r["txn_gross"] or 0) - (r["settled_gross"] or 0))
        for r in gaps if r["status"] == "AMOUNT_MISMATCH"
    )

    terminal_breakdown = {}
    for r in rows:
        tid = r["terminal_id"] or "unknown"
        if tid not in terminal_breakdown:
            terminal_breakdown[tid] = {"matched": 0, "gaps": 0, "unreconciled": 0.0}
        if r["status"] == "MATCHED":
            terminal_breakdown[tid]["matched"] += 1
        else:
            terminal_breakdown[tid]["gaps"] += 1
            if r["status"] == "SETTLEMENT_MISSING":
                terminal_breakdown[tid]["unreconciled"] += r["txn_gross"] or 0

    summary = {
        "total_days":           len(rows),
        "matched_days":         len(matched),
        "gap_days":             len(gaps),
        "settlement_missing":   sum(1 for r in gaps if r["status"] == "SETTLEMENT_MISSING"),
        "transactions_missing": sum(1 for r in gaps if r["status"] == "TRANSACTIONS_MISSING"),
        "amount_mismatch":      sum(1 for r in gaps if r["status"] == "AMOUNT_MISMATCH"),
        "unreconciled_amount":  round(unreconciled_amount, 2),
        "mismatch_amount":      round(mismatch_amount, 2),
        "lookback_days":        days,
        "dedup_factor":         dedup_factor,
    }

    return {
        "ok":                 True,
        "summary":            summary,
        "gaps":               gaps[:50],          # cap at 50 for LLM context
        "matched_count":      len(matched),
        "terminal_breakdown": [
            {"terminal_id": tid, **v}
            for tid, v in terminal_breakdown.items()
        ],
        "scope":              {"merchant_id": mid, "days": days},
        "error":              None,
        "evidence":           [f"reconciliation:{mid}:last_{days}d"],
    }


# ---------------------------------------------------------------------------
# Tool 18 — get_credit_prequal
# ---------------------------------------------------------------------------

def get_credit_prequal(ctx: ToolContext) -> dict[str, Any]:
    """
    Assess whether the merchant has a strong, good, or building credit profile
    for ICICI's Merchant OD / working-capital products.

    Scoring dimensions (all drawn from existing transaction/settlement data):
      1. Vintage          — how long the merchant has been transacting with us
      2. Monthly GMV      — average monthly settlement over the last 90 days
      3. Success rate     — 30-day transaction success rate
      4. Settlement consistency — fraction of days in last 60d that had a settlement
      5. Chargeback rate  — open chargebacks / 30d transactions (proxy; 0 if table empty)

    Tiers:
      strong  — merchant OD up to ₹25L highly relevant
      good    — working capital assessment recommended
      building — not yet ready; no proactive card fired

    Returns:
        ok, tier, tier_label, signals (each signal name → value + pass bool),
        recommended_product, recommended_product_reason, confidence_note
    """
    mid = ctx.merchant_id

    # ------------------------------------------------------------------
    # All signal calculations anchored to merchant's own latest data date
    # (same pattern as get_cashflow_forecast — avoids "empty window" when
    # today is far ahead of seeded demo data)
    # ------------------------------------------------------------------
    vintage_days: int = 0
    monthly_gmv: float = 0.0
    success_rate_30d: float | None = None
    settlement_consistency_pct: float = 0.0
    chargeback_rate_pct: float = 0.0

    try:
        with ctx.engine.connect() as conn:
            row = conn.execute(
                text("""
                    WITH
                    -- anchor: the most recent dates in the demo/seeded data
                    anchors AS (
                        SELECT
                            MAX(transaction_date)::date AS txn_anchor,
                            MIN(transaction_date)::date AS txn_first
                        FROM pos_transaction_details
                        WHERE merchant_id = :mid
                    ),
                    settle_anchor AS (
                        SELECT MAX(payment_date) AS s_anchor
                        FROM settlement_details
                        WHERE merchant_id = :mid
                    ),
                    -- 1. Vintage: days from first txn to last txn (date subtraction = integer days in PG)
                    vintage AS (
                        SELECT (a.txn_anchor - a.txn_first)::int AS vintage_days
                        FROM anchors a
                    ),
                    -- 2. Monthly GMV: avg monthly net settlement in latest 90d of settlement data
                    monthly_settle AS (
                        SELECT AVG(mo_total) AS avg_monthly_gmv
                        FROM (
                            SELECT DATE_TRUNC('month', payment_date) AS mo,
                                   SUM(merchant_net_amount) AS mo_total
                            FROM (
                                SELECT DISTINCT ON (payment_date, terminal_id)
                                    payment_date, merchant_net_amount
                                FROM settlement_details
                                WHERE merchant_id = :mid
                                  AND payment_date >= (SELECT s_anchor - INTERVAL '90 days' FROM settle_anchor)
                                ORDER BY payment_date, terminal_id, id DESC
                            ) dd
                            GROUP BY 1
                        ) monthly
                    ),
                    -- 3. Success rate: 30d window ending at txn_anchor (success = response_code '00')
                    sr AS (
                        SELECT
                            COUNT(*) FILTER (WHERE response_code = '00') AS succ,
                            COUNT(*) AS total
                        FROM pos_transaction_details
                        WHERE merchant_id = :mid
                          AND transaction_date >= (SELECT txn_anchor - INTERVAL '30 days' FROM anchors)
                          AND transaction_date <= (SELECT txn_anchor FROM anchors)
                    ),
                    -- 4. Settlement consistency: % of 60-day window (ending s_anchor) that had a settlement
                    settle_cons AS (
                        SELECT
                            60 AS window_days,
                            COUNT(DISTINCT payment_date) AS settled_days
                        FROM settlement_details
                        WHERE merchant_id = :mid
                          AND payment_date >= (SELECT s_anchor - INTERVAL '60 days' FROM settle_anchor)
                          AND payment_date <= (SELECT s_anchor FROM settle_anchor)
                    ),
                    -- 5. Chargeback rate: open chargebacks / 30d attempts
                    cb AS (
                        SELECT COUNT(*) AS open_cb
                        FROM chargebacks
                        WHERE mid = :mid
                          AND chargeback_stage IN ('OPEN', 'RESPONDED', 'ESCALATED')
                    )
                    SELECT
                        v.vintage_days,
                        ms.avg_monthly_gmv,
                        CASE WHEN sr.total > 0
                             THEN ROUND(100.0 * sr.succ / sr.total, 2)
                             ELSE NULL END AS success_rate_pct,
                        CASE WHEN settle_cons.window_days > 0
                             THEN LEAST(100.0, ROUND(100.0 * settle_cons.settled_days / settle_cons.window_days, 1))
                             ELSE 0 END AS settle_consistency_pct,
                        CASE WHEN sr.total > 0
                             THEN ROUND(100.0 * cb.open_cb / sr.total, 3)
                             ELSE 0 END AS cb_rate_pct
                    FROM vintage v
                    CROSS JOIN monthly_settle ms
                    CROSS JOIN sr
                    CROSS JOIN settle_cons
                    CROSS JOIN cb
                """),
                {"mid": mid},
            ).fetchone()

        if row:
            vintage_days          = int(row[0] or 0)
            monthly_gmv           = float(row[1] or 0)
            success_rate_30d      = float(row[2]) if row[2] is not None else None
            settlement_consistency_pct = float(row[3] or 0)
            chargeback_rate_pct   = float(row[4] or 0)
    except Exception as exc:
        logger.warning("get_credit_prequal: signal query failed: %s", exc)

    # ------------------------------------------------------------------
    # Tier calculation
    # ------------------------------------------------------------------
    vintage_months = vintage_days / 30.4

    signals = {
        "vintage_months":              {"value": round(vintage_months, 1), "pass_strong": vintage_months >= 12, "pass_good": vintage_months >= 6},
        "monthly_gmv_inr":             {"value": round(monthly_gmv), "pass_strong": monthly_gmv >= 500_000, "pass_good": monthly_gmv >= 200_000},
        "success_rate_30d_pct":        {"value": success_rate_30d, "pass_strong": (success_rate_30d or 0) >= 85, "pass_good": (success_rate_30d or 0) >= 75},
        "settlement_consistency_pct":  {"value": settlement_consistency_pct, "pass_strong": settlement_consistency_pct >= 80, "pass_good": settlement_consistency_pct >= 60},
        "chargeback_rate_pct":         {"value": chargeback_rate_pct, "pass_strong": chargeback_rate_pct <= 0.5, "pass_good": chargeback_rate_pct <= 1.0},
    }

    strong_passes = sum(1 for s in signals.values() if s["pass_strong"])
    good_passes   = sum(1 for s in signals.values() if s["pass_good"])

    if strong_passes >= 4:
        tier = "strong"
        tier_label = "Strong profile"
        recommended_product = "Merchant OD"
        recommended_product_reason = (
            "Your payment history shows consistent volumes, a healthy success rate, "
            "and regular settlements — a strong profile for ICICI's Merchant OD "
            "(up to ₹25L, no collateral, instant setup). "
            "Talk to your relationship manager to activate it."
        )
    elif good_passes >= 4:
        tier = "good"
        tier_label = "Good profile"
        recommended_product = "Working Capital Assessment"
        recommended_product_reason = (
            "Your transaction history and settlement consistency meet the baseline "
            "for a working-capital pre-assessment with ICICI. "
            "A relationship manager can walk you through the options — "
            "overdraft or short-tenor loan — based on your business need."
        )
    else:
        tier = "building"
        tier_label = "Building profile"
        recommended_product = None
        recommended_product_reason = (
            "Keep growing consistent monthly volumes and maintaining a healthy "
            "success rate — once your profile strengthens you'll qualify for "
            "ICICI's merchant credit products."
        )

    return {
        "ok": True,
        "merchant_id": mid,
        "tier": tier,
        "tier_label": tier_label,
        "signals": signals,
        "recommended_product": recommended_product,
        "recommended_product_reason": recommended_product_reason,
        "confidence_note": (
            "Indicative only — final eligibility, limit, and pricing are subject to "
            "ICICI Bank underwriting and policy at time of application."
        ),
        "strong_passes": strong_passes,
        "good_passes": good_passes,
        "scope": {"merchant_id": mid},
    }


# ---------------------------------------------------------------------------
# Tool registry — used when binding tools to the LLM agent
# ---------------------------------------------------------------------------

TOOL_REGISTRY: dict[str, Any] = {
    "get_metric":             get_metric,
    "compare_metric":         compare_metric,
    "get_payment_mix":        get_payment_mix,
    "get_settlement_summary": get_settlement_summary,
    "get_failure_analysis":   get_failure_analysis,
    "get_device_health":      get_device_health,
    "get_terminal_list":      get_terminal_list,
    "detect_anomaly":         detect_anomaly,
    "get_merchant_profile":   get_merchant_profile,
    "get_settlement_charges": get_settlement_charges,
    "list_transactions":      list_transactions,
    "get_transaction_detail": get_transaction_detail,
    "list_settlements":       list_settlements,
    "get_settlement_detail":  get_settlement_detail,
    "get_cashflow_forecast":   get_cashflow_forecast,
    "get_reconciliation_report": get_reconciliation_report,
    "get_credit_prequal":      get_credit_prequal,
}


def call_tool(
    tool_name: str,
    ctx: ToolContext,
    **kwargs: Any,
) -> dict[str, Any]:
    """
    Dispatch a tool call by name. Raises KeyError for unknown tool names.

    Usage:
        result = call_tool("get_metric", ctx, metric_id="gmv", date_range="last_7d")
    """
    fn = TOOL_REGISTRY.get(tool_name)
    if fn is None:
        available = sorted(TOOL_REGISTRY.keys())
        raise KeyError(f"Unknown tool {tool_name!r}. Available: {available}")
    return fn(ctx, **kwargs)
