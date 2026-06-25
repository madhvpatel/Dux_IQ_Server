"""
ops_tool_layer.py — Fleet-wide tool layer for the DUX IQ Bank Ops Agent.

Where tool_layer.py is locked to a single merchant (ToolContext.merchant_id),
this layer is fleet-scoped: it answers questions across the whole acquiring
portfolio (every merchant, every terminal) for an internal bank ops team.

Design
------
  OpsContext        — carries engine + date_anchor only (NO merchant_id).
                      date_anchor defaults to the MAX data date so "last_7d"
                      lands inside the populated window instead of returning
                      empty rows against wall-clock "today".
  Fleet tools       — portfolio aggregates, outlier finders, blast-radius
                      detectors, and per-merchant / per-terminal drilldowns.
                      Drilldowns reuse the existing merchant tools by building
                      a scoped ToolContext on the fly.

Security contract
-----------------
  - SELECT-only. Every query is parameterised via SQLAlchemy text() binds.
  - This layer is for TRUSTED internal ops staff, so unlike the merchant agent
    it deliberately surfaces merchant_id / terminal_id (needed for RCA).
  - Still never executes LLM-authored SQL — the LLM only picks tools + args.

Result envelope (per tool)
--------------------------
  { "ok": bool, "tool": str, "data_through": "YYYY-MM-DD",
    "scope": {...}, <tool-specific keys>, "row_count": int, "error": str|None }
"""
from __future__ import annotations

import datetime as dt
import decimal
import logging
import re
import uuid as _uuid_mod
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from sqlalchemy import text

from tool_layer import (
    ToolContext,
    _resolve_date_range,
    get_device_health,
    get_failure_analysis,
    get_merchant_profile,
    get_metric,
    get_settlement_summary,
)

logger = logging.getLogger("ops_tool_layer")


# ---------------------------------------------------------------------------
# Data anchor — pin "today" to the last date the data actually covers
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8)
def get_data_anchor(engine) -> dt.date:
    """
    Latest txn_date in transaction_trends — the real edge of the dataset.

    The demo DB ends 2026-04-27 while wall-clock "today" is later, so naive
    relative windows ("last_7d") would return nothing. Anchoring every ops
    query to this date keeps results inside the populated window.
    Cached per-engine; falls back to wall-clock today if the table is empty.
    """
    try:
        with engine.connect() as conn:
            val = conn.execute(text("SELECT MAX(txn_date) FROM transaction_trends")).scalar()
        if isinstance(val, dt.datetime):
            return val.date()
        if isinstance(val, dt.date):
            return val
    except Exception as exc:
        logger.warning("get_data_anchor failed, using wall-clock today: %s", exc)
    return dt.date.today()


# ---------------------------------------------------------------------------
# OpsContext — fleet scope (no merchant_id)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class OpsContext:
    engine: Any                          # SQLAlchemy engine
    date_anchor: dt.date | None = None   # pinned "today"; defaults to data edge

    @classmethod
    def create(cls, engine, date_anchor: dt.date | None = None) -> "OpsContext":
        return cls(engine=engine, date_anchor=date_anchor or get_data_anchor(engine))

    def resolve_dates(
        self,
        date_range: str | dict | None = "last_7d",
        *,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> tuple[str, str]:
        return _resolve_date_range(
            date_range, from_date=from_date, to_date=to_date, anchor=self.date_anchor,
        )

    def merchant_ctx(self, merchant_id: str) -> ToolContext:
        """Build a single-merchant ToolContext sharing this anchor (for drilldowns)."""
        return ToolContext(engine=self.engine, merchant_id=merchant_id, date_anchor=self.date_anchor)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _clean(v: Any) -> Any:
    """Coerce DB scalars to JSON-friendly Python so the LLM gets clean numbers."""
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return v


def _rows(engine, sql: str, params: dict[str, Any]) -> list[dict]:
    with engine.connect() as conn:
        result = conn.execute(text(sql), params).mappings().all()
    return [{k: _clean(v) for k, v in dict(r).items()} for r in result]


def _anchor(ctx: OpsContext) -> dt.date:
    return ctx.date_anchor or get_data_anchor(ctx.engine)


def _err(tool: str, exc: Exception, **extra: Any) -> dict[str, Any]:
    logger.error("%s failed: %s", tool, exc)
    return {"ok": False, "tool": tool, "error": str(exc), "row_count": 0, **extra}


# Deduped error-code dictionary (response_code_error_details has multiple rows
# per code, which would fan out a naive JOIN). DISTINCT ON picks the richest
# detail per code. Reused by several tools.
_DICT_CTE = """
    SELECT DISTINCT ON (response_code)
        response_code, response_description, response_detail,
        merchant_q_1, merchant_q_2, merchant_q_3
    FROM response_code_error_details
    ORDER BY response_code, length(COALESCE(response_detail, '')) DESC
"""


# ---------------------------------------------------------------------------
# Tool 1 — get_fleet_overview
# ---------------------------------------------------------------------------

def get_fleet_overview(ctx: OpsContext, *, date_range: str | dict | None = "last_7d") -> dict[str, Any]:
    """Portfolio-wide KPIs for the window + live fleet counts (offline terminals)."""
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    try:
        kpi = _rows(ctx.engine, """
            SELECT
                COUNT(DISTINCT merchant_id)                         AS active_merchants,
                COUNT(DISTINCT terminal_id)                         AS active_terminals,
                COALESCE(SUM(total_txn_count), 0)                   AS total_attempts,
                COALESCE(SUM(success_txn_count), 0)                 AS success_txns,
                COALESCE(SUM(failed_txn_count), 0)                  AS failed_txns,
                ROUND(SUM(success_txn_count)::numeric
                      / NULLIF(SUM(total_txn_count), 0) * 100, 2)   AS success_rate_pct,
                COALESCE(SUM(success_txn_amount), 0)                AS success_gmv,
                COALESCE(SUM(total_txn_amount), 0)                  AS total_gmv,
                COALESCE(SUM(pending_settlement_amount), 0)         AS pending_settlement,
                COALESCE(SUM(net_settlement_amount), 0)             AS net_settled,
                COALESCE(SUM(total_mdr), 0)                         AS total_mdr
            FROM transaction_trends
            WHERE txn_date BETWEEN :d1 AND :d2
        """, {"d1": d1, "d2": d2})

        fleet = _rows(ctx.engine, """
            SELECT
                (SELECT COUNT(*) FROM mid_master)  AS total_merchants,
                (SELECT COUNT(*) FROM tid_master)  AS total_terminals,
                (SELECT MAX(last_heart_beat) FROM tid_master)::text AS last_fleet_heartbeat
        """, {})

        offline = _rows(ctx.engine, """
            SELECT COUNT(*) AS offline_terminals
            FROM tid_master
            WHERE last_heart_beat < (SELECT MAX(last_heart_beat) FROM tid_master)
                                    - make_interval(hours => 48)
        """, {})
    except Exception as exc:
        return _err("get_fleet_overview", exc, scope={"from_date": d1, "to_date": d2})

    summary = {**(kpi[0] if kpi else {}), **(fleet[0] if fleet else {}), **(offline[0] if offline else {})}
    return {
        "ok": True,
        "tool": "get_fleet_overview",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2},
        "summary": summary,
        "row_count": 1,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 2 — find_failing_terminals
# ---------------------------------------------------------------------------

def find_failing_terminals(
    ctx: OpsContext,
    *,
    date_range: str | dict | None = "last_7d",
    min_attempts: int = 20,
    max_success_rate: float = 90.0,
    limit: int = 20,
) -> dict[str, Any]:
    """Terminals below a success-rate threshold, ranked by failed GMV (worst money impact first)."""
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 20), 100))
    try:
        rows = _rows(ctx.engine, """
            SELECT
                t.merchant_id,
                t.terminal_id,
                COALESCE(m.merchant_name, '')                       AS merchant_name,
                tm.city,
                SUM(t.total_txn_count)                              AS attempts,
                SUM(t.success_txn_count)                            AS success_txns,
                SUM(t.failed_txn_count)                            AS failed_txns,
                ROUND(SUM(t.success_txn_count)::numeric
                      / NULLIF(SUM(t.total_txn_count), 0) * 100, 1) AS success_rate_pct,
                SUM(t.failed_txn_amount)                            AS failed_gmv,
                SUM(t.success_txn_amount)                           AS success_gmv
            FROM transaction_trends t
            LEFT JOIN mid_master m ON t.merchant_id = m.merchant_id
            LEFT JOIN tid_master tm ON t.terminal_id = tm.terminal_id
            WHERE t.txn_date BETWEEN :d1 AND :d2
            GROUP BY t.merchant_id, t.terminal_id, m.merchant_name, tm.city
            HAVING SUM(t.total_txn_count) >= :min_attempts
               AND SUM(t.success_txn_count)::numeric
                   / NULLIF(SUM(t.total_txn_count), 0) * 100 < :max_sr
            ORDER BY SUM(t.failed_txn_amount) DESC
            LIMIT :limit
        """, {"d1": d1, "d2": d2, "min_attempts": int(min_attempts),
              "max_sr": float(max_success_rate), "limit": limit})
    except Exception as exc:
        return _err("find_failing_terminals", exc, scope={"from_date": d1, "to_date": d2})

    return {
        "ok": True,
        "tool": "find_failing_terminals",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2,
                  "min_attempts": int(min_attempts), "max_success_rate": float(max_success_rate)},
        "terminals": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 3 — find_offline_terminals
# ---------------------------------------------------------------------------

def find_offline_terminals(ctx: OpsContext, *, hours: int = 48, limit: int = 50) -> dict[str, Any]:
    """
    Terminals silent for > N hours, measured against the FLEET's most recent
    heartbeat (not wall-clock) so it works on a static demo dataset.
    """
    anchor = _anchor(ctx)
    hours = max(1, int(hours or 48))
    limit = max(1, min(int(limit or 50), 200))
    try:
        rows = _rows(ctx.engine, """
            WITH ref AS (SELECT MAX(last_heart_beat) AS max_hb FROM tid_master)
            SELECT
                tm.terminal_id,
                tm.merchant_id,
                COALESCE(m.merchant_name, '')          AS merchant_name,
                tm.city,
                tm.state_name,
                tm.terminal_model,
                tm.terminal_status,
                tm.last_heart_beat::text               AS last_heartbeat,
                ROUND(EXTRACT(EPOCH FROM
                    ((SELECT max_hb FROM ref) - tm.last_heart_beat)) / 3600.0, 1) AS hours_silent
            FROM tid_master tm
            LEFT JOIN mid_master m ON tm.merchant_id = m.merchant_id
            WHERE tm.last_heart_beat < (SELECT max_hb FROM ref) - make_interval(hours => :hours)
            ORDER BY tm.last_heart_beat ASC
            LIMIT :limit
        """, {"hours": hours, "limit": limit})

        total = _rows(ctx.engine, """
            WITH ref AS (SELECT MAX(last_heart_beat) AS max_hb FROM tid_master)
            SELECT COUNT(*) AS total_offline,
                   (SELECT max_hb FROM ref)::text AS reference_heartbeat
            FROM tid_master
            WHERE last_heart_beat < (SELECT max_hb FROM ref) - make_interval(hours => :hours)
        """, {"hours": hours})
    except Exception as exc:
        return _err("find_offline_terminals", exc, scope={"hours": hours})

    meta = total[0] if total else {}
    return {
        "ok": True,
        "tool": "find_offline_terminals",
        "data_through": anchor.isoformat(),
        "scope": {"hours_threshold": hours, "reference_heartbeat": meta.get("reference_heartbeat")},
        "total_offline": meta.get("total_offline", len(rows)),
        "terminals": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 4 — get_fleet_failure_breakdown  (systemic-vs-isolated detector)
# ---------------------------------------------------------------------------

def get_fleet_failure_breakdown(
    ctx: OpsContext, *, date_range: str | dict | None = "last_30d", limit: int = 10,
) -> dict[str, Any]:
    """
    Top decline/response codes fleet-wide WITH blast radius
    (how many terminals and merchants each code touched).

    This is the core RCA signal: a code spanning many merchants/terminals points
    to a SYSTEMIC issue (issuer / network / scheme outage); a code concentrated
    on one terminal or merchant points to an ISOLATED device/merchant problem.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 10), 50))
    try:
        rows = _rows(ctx.engine, f"""
            WITH fails AS (
                SELECT
                    response_code,
                    COUNT(*)                          AS failures,
                    COUNT(DISTINCT terminal_id)       AS terminals_affected,
                    COUNT(DISTINCT merchant_id)       AS merchants_affected,
                    MIN(transaction_date)::date::text AS first_seen,
                    MAX(transaction_date)::date::text AS last_seen
                FROM pos_transaction_details
                WHERE response_code IS NOT NULL AND response_code <> '00'
                  AND transaction_date >= :d1 AND transaction_date < (CAST(:d2 AS date) + 1)
                GROUP BY response_code
            ),
            dict AS ({_DICT_CTE})
            SELECT
                f.response_code,
                COALESCE(d.response_description, '(unmapped)') AS description,
                COALESCE(d.response_detail, '')                AS detail,
                f.failures, f.terminals_affected, f.merchants_affected,
                f.first_seen, f.last_seen
            FROM fails f
            LEFT JOIN dict d ON f.response_code = d.response_code
            ORDER BY f.failures DESC
            LIMIT :limit
        """, {"d1": d1, "d2": d2, "limit": limit})
    except Exception as exc:
        return _err("get_fleet_failure_breakdown", exc, scope={"from_date": d1, "to_date": d2})

    # Lightweight classification hint — the agent's RCA prompt refines this.
    for r in rows:
        merchants = r.get("merchants_affected") or 0
        terminals = r.get("terminals_affected") or 0
        if merchants >= 5 or terminals >= 8:
            r["spread"] = "systemic"
        elif merchants <= 1:
            r["spread"] = "isolated"
        else:
            r["spread"] = "localised"

    total_failures = sum(int(r.get("failures") or 0) for r in rows)
    return {
        "ok": True,
        "tool": "get_fleet_failure_breakdown",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2},
        "total_failures_shown": total_failures,
        "codes": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 5 — find_settlement_gaps
# ---------------------------------------------------------------------------

def find_settlement_gaps(
    ctx: OpsContext, *, date_range: str | dict | None = "last_30d", limit: int = 20,
) -> dict[str, Any]:
    """Merchants with the largest pending (processed-but-not-settled) balances."""
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 20), 100))
    try:
        rows = _rows(ctx.engine, """
            SELECT
                t.merchant_id,
                COALESCE(m.merchant_name, '')              AS merchant_name,
                SUM(t.pending_settlement_amount)           AS pending_amount,
                SUM(t.success_txn_amount)                  AS success_gmv,
                SUM(t.net_settlement_amount)               AS net_settled,
                COUNT(DISTINCT t.terminal_id)              AS terminals
            FROM transaction_trends t
            LEFT JOIN mid_master m ON t.merchant_id = m.merchant_id
            WHERE t.txn_date BETWEEN :d1 AND :d2
            GROUP BY t.merchant_id, m.merchant_name
            HAVING SUM(t.pending_settlement_amount) > 0
            ORDER BY SUM(t.pending_settlement_amount) DESC
            LIMIT :limit
        """, {"d1": d1, "d2": d2, "limit": limit})
    except Exception as exc:
        return _err("find_settlement_gaps", exc, scope={"from_date": d1, "to_date": d2})

    return {
        "ok": True,
        "tool": "find_settlement_gaps",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2},
        "merchants": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 6 — search_merchants
# ---------------------------------------------------------------------------

def search_merchants(ctx: OpsContext, *, query: str, limit: int = 10) -> dict[str, Any]:
    """Find merchants by id, name, or DBA name (substring, case-insensitive)."""
    anchor = _anchor(ctx)
    q = f"%{(query or '').strip()}%"
    limit = max(1, min(int(limit or 10), 50))
    try:
        rows = _rows(ctx.engine, """
            SELECT
                m.merchant_id,
                m.merchant_name,
                m.merchant_dba_name,
                m.merchant_status,
                m.merchant_category_code_descr AS category,
                (SELECT tm.city FROM tid_master tm
                  WHERE tm.merchant_id = m.merchant_id LIMIT 1) AS city,
                (SELECT COUNT(*) FROM tid_master tm
                  WHERE tm.merchant_id = m.merchant_id)         AS terminal_count
            FROM mid_master m
            WHERE m.merchant_id ILIKE :q
               OR m.merchant_name ILIKE :q
               OR m.merchant_dba_name ILIKE :q
            ORDER BY m.merchant_name NULLS LAST
            LIMIT :limit
        """, {"q": q, "limit": limit})
    except Exception as exc:
        return _err("search_merchants", exc, scope={"query": query})

    return {
        "ok": True,
        "tool": "search_merchants",
        "data_through": anchor.isoformat(),
        "scope": {"query": query},
        "merchants": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 7 — get_merchant_360  (drilldown into ANY merchant)
# ---------------------------------------------------------------------------

def get_merchant_360(
    ctx: OpsContext, *, merchant_id: str, date_range: str | dict | None = "last_30d",
) -> dict[str, Any]:
    """
    Full picture of one merchant: profile, performance, top failures, device
    health, settlement. Reuses the merchant-scoped tools with a fleet anchor.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    merchant_id = (merchant_id or "").strip()

    # Validate the merchant exists before doing expensive composition.
    try:
        exists = _rows(ctx.engine,
                       "SELECT merchant_id, merchant_name, merchant_status FROM mid_master WHERE merchant_id = :mid",
                       {"mid": merchant_id})
    except Exception as exc:
        return _err("get_merchant_360", exc, merchant_id=merchant_id)
    if not exists:
        return {"ok": False, "tool": "get_merchant_360", "merchant_id": merchant_id,
                "error": f"No merchant found with id {merchant_id}", "row_count": 0}

    mctx = ctx.merchant_ctx(merchant_id)

    def _val(metric_id: str) -> Any:
        try:
            return get_metric(mctx, metric_id=metric_id, date_range=date_range).get("value")
        except Exception:
            return None

    try:
        profile = get_merchant_profile(mctx)
    except Exception:
        profile = {}
    try:
        failures = get_failure_analysis(mctx, date_range=date_range, top_n=5)
    except Exception:
        failures = {}
    try:
        device = get_device_health(mctx, date_range=date_range)
    except Exception:
        device = {}
    try:
        settlement = get_settlement_summary(mctx, date_range=date_range, include_charges=False)
    except Exception:
        settlement = {}

    performance = {
        "success_rate_pct": _val("success_rate"),
        "success_gmv": _val("gmv"),
        "success_txns": _val("success_txns"),
        "failed_txns": _val("fail_txns"),
        "terminal_count": _val("terminal_count"),
        "pending_settlement": _val("pending_settlement"),
    }

    return {
        "ok": True,
        "tool": "get_merchant_360",
        "data_through": anchor.isoformat(),
        "merchant_id": merchant_id,
        "merchant_name": exists[0].get("merchant_name"),
        "merchant_status": exists[0].get("merchant_status"),
        "scope": {"from_date": d1, "to_date": d2},
        "profile": {
            "name": profile.get("name"),
            "category": profile.get("category"),
            "limits": profile.get("limits"),
            "status": profile.get("status"),
        },
        "performance": performance,
        "top_failures": failures.get("top_codes", []),
        "device_health": {
            "uptime_pct": device.get("uptime_pct"),
            "disconnections": device.get("disconnections"),
            "battery_health": device.get("battery_health"),
            "network_status": device.get("network_status"),
            "last_heartbeat": device.get("last_heartbeat"),
        },
        "settlement": {
            "net_amount": settlement.get("net_amount"),
            "pending": settlement.get("pending"),
            "mdr": settlement.get("mdr"),
            "gst": settlement.get("gst"),
        },
        "row_count": 1,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 8 — get_terminal_360  (drilldown into ANY terminal)
# ---------------------------------------------------------------------------

def get_terminal_360(
    ctx: OpsContext, *, terminal_id: str, date_range: str | dict | None = "last_30d",
) -> dict[str, Any]:
    """One terminal end-to-end: master record, window performance, top failure codes, latest device health."""
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    terminal_id = (terminal_id or "").strip()

    try:
        master = _rows(ctx.engine, """
            SELECT
                tm.terminal_id, tm.merchant_id,
                COALESCE(m.merchant_name, '') AS merchant_name,
                tm.terminal_type, tm.terminal_model, tm.terminal_status,
                tm.city, tm.state_name,
                tm.last_heart_beat::text AS last_heartbeat,
                ROUND(EXTRACT(EPOCH FROM
                    ((SELECT MAX(last_heart_beat) FROM tid_master) - tm.last_heart_beat))
                    / 3600.0, 1) AS hours_since_heartbeat
            FROM tid_master tm
            LEFT JOIN mid_master m ON tm.merchant_id = m.merchant_id
            WHERE tm.terminal_id = :tid
        """, {"tid": terminal_id})
    except Exception as exc:
        return _err("get_terminal_360", exc, terminal_id=terminal_id)
    if not master:
        return {"ok": False, "tool": "get_terminal_360", "terminal_id": terminal_id,
                "error": f"No terminal found with id {terminal_id}", "row_count": 0}

    try:
        perf = _rows(ctx.engine, """
            SELECT
                COALESCE(SUM(total_txn_count), 0)                  AS attempts,
                COALESCE(SUM(success_txn_count), 0)                AS success_txns,
                COALESCE(SUM(failed_txn_count), 0)                AS failed_txns,
                ROUND(SUM(success_txn_count)::numeric
                      / NULLIF(SUM(total_txn_count), 0) * 100, 1)  AS success_rate_pct,
                COALESCE(SUM(success_txn_amount), 0)               AS success_gmv,
                COALESCE(SUM(failed_txn_amount), 0)               AS failed_gmv,
                COALESCE(SUM(pending_settlement_amount), 0)        AS pending_settlement
            FROM transaction_trends
            WHERE terminal_id = :tid AND txn_date BETWEEN :d1 AND :d2
        """, {"tid": terminal_id, "d1": d1, "d2": d2})

        top_failures = _rows(ctx.engine, f"""
            WITH fails AS (
                SELECT response_code, COUNT(*) AS failures
                FROM pos_transaction_details
                WHERE terminal_id = :tid
                  AND response_code IS NOT NULL AND response_code <> '00'
                  AND transaction_date >= :d1 AND transaction_date < (CAST(:d2 AS date) + 1)
                GROUP BY response_code
            ),
            dict AS ({_DICT_CTE})
            SELECT f.response_code,
                   COALESCE(d.response_description, '(unmapped)') AS description,
                   f.failures
            FROM fails f
            LEFT JOIN dict d ON f.response_code = d.response_code
            ORDER BY f.failures DESC
            LIMIT 5
        """, {"tid": terminal_id, "d1": d1, "d2": d2})

        health = _rows(ctx.engine, """
            SELECT network_status, battery_health, app_version, charging_status,
                   device_on_off, internal_memory, external_memory,
                   created_date::text AS recorded_at
            FROM soundbox_health_log
            WHERE terminal_id = :tid
            ORDER BY created_date DESC
            LIMIT 1
        """, {"tid": terminal_id})
    except Exception as exc:
        return _err("get_terminal_360", exc, terminal_id=terminal_id)

    return {
        "ok": True,
        "tool": "get_terminal_360",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2},
        "terminal": master[0],
        "performance": perf[0] if perf else {},
        "top_failures": top_failures,
        "latest_health": health[0] if health else None,
        "row_count": 1,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 9 — lookup_error_code  (seed for screenshot -> RCA)
# ---------------------------------------------------------------------------

def lookup_error_code(
    ctx: OpsContext, *, response_code: str, date_range: str | dict | None = "last_7d",
) -> dict[str, Any]:
    """
    Explain a response/decline code AND show its fleet blast radius in the window.

    Returns the dictionary definition, the diagnostic questions to ask the
    merchant (merchant_q_1..3), how widespread the code is right now, and the
    most-affected terminals/merchants — everything needed to turn a terminal
    screenshot into a root-cause answer.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    code = (response_code or "").strip()
    try:
        definition = _rows(ctx.engine, f"""
            SELECT response_code, response_description, response_detail,
                   merchant_q_1, merchant_q_2, merchant_q_3
            FROM ({_DICT_CTE}) d
            WHERE response_code = :code
        """, {"code": code})

        blast = _rows(ctx.engine, """
            SELECT
                COUNT(*)                          AS failures,
                COUNT(DISTINCT terminal_id)       AS terminals_affected,
                COUNT(DISTINCT merchant_id)       AS merchants_affected,
                MIN(transaction_date)::text       AS first_seen,
                MAX(transaction_date)::text       AS last_seen
            FROM pos_transaction_details
            WHERE response_code = :code
              AND transaction_date >= :d1 AND transaction_date < (CAST(:d2 AS date) + 1)
        """, {"code": code, "d1": d1, "d2": d2})

        affected = _rows(ctx.engine, """
            SELECT p.terminal_id, p.merchant_id,
                   COALESCE(m.merchant_name, '') AS merchant_name,
                   COUNT(*) AS failures
            FROM pos_transaction_details p
            LEFT JOIN mid_master m ON p.merchant_id = m.merchant_id
            WHERE p.response_code = :code
              AND p.transaction_date >= :d1 AND p.transaction_date < (CAST(:d2 AS date) + 1)
            GROUP BY p.terminal_id, p.merchant_id, m.merchant_name
            ORDER BY COUNT(*) DESC
            LIMIT 10
        """, {"code": code, "d1": d1, "d2": d2})
    except Exception as exc:
        return _err("lookup_error_code", exc, response_code=code, scope={"from_date": d1, "to_date": d2})

    defn = definition[0] if definition else None
    blast_row = blast[0] if blast else {}
    diagnostic_questions = []
    if defn:
        diagnostic_questions = [
            defn.get(k) for k in ("merchant_q_1", "merchant_q_2", "merchant_q_3") if defn.get(k)
        ]

    merchants_affected = int(blast_row.get("merchants_affected") or 0)
    terminals_affected = int(blast_row.get("terminals_affected") or 0)
    if merchants_affected >= 5 or terminals_affected >= 8:
        spread = "systemic"
    elif merchants_affected <= 1:
        spread = "isolated"
    else:
        spread = "localised"

    return {
        "ok": True,
        "tool": "lookup_error_code",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2},
        "response_code": code,
        "found_in_dictionary": defn is not None,
        "definition": defn,
        "diagnostic_questions": diagnostic_questions,
        "blast_radius": blast_row,
        "spread": spread,
        "most_affected": affected,
        "row_count": len(affected),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 10 — query_transactions  (raw transaction log with filters)
# ---------------------------------------------------------------------------

def query_transactions(
    ctx: OpsContext,
    *,
    response_code: str | None = None,
    terminal_id: str | None = None,
    merchant_id: str | None = None,
    settlement_status: str | None = None,
    payment_channel: str | None = None,
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    Query raw transaction records with any combination of filters.

    Returns individual transaction rows including transaction_id,
    terminal_id, merchant_id, sale_amount, response_code,
    response_description, card_type, payment_channel,
    retrieval_reference_number (RRN), system_trace_audit_number (STAN),
    settlement_status, and transaction_date.

    Pass response_code to see all transactions for a specific decline
    code. Pass terminal_id and/or merchant_id to scope to a device or
    merchant. Pass settlement_status='FAILED'|'PENDING'|'SETTLED' to
    filter by settlement outcome.

    Pass payment_channel to filter by payment type:
      'SQR' = UPI Static QR (Google Pay, PhonePe, BHIM)
      'DQR' = UPI Dynamic QR
      'POS' = card swipe / dip
      'CARD' = card tap

    KEY USE CASE — UPI ghost payments: query_transactions(
      response_code='00', settlement_status='PENDING',
      payment_channel='SQR') to find approved-but-unnotified UPI payments.

    Limit is capped at 200. For bulk analysis use a smaller limit and
    narrow the date_range first.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 200))

    conditions: list[str] = [
        "transaction_date >= :d1",
        "transaction_date < (CAST(:d2 AS date) + 1)",
    ]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if response_code:
        conditions.append("response_code = :rc")
        params["rc"] = response_code.strip()
    if terminal_id:
        conditions.append("terminal_id = :tid")
        params["tid"] = terminal_id.strip()
    if merchant_id:
        conditions.append("merchant_id = :mid")
        params["mid"] = merchant_id.strip()
    if settlement_status:
        conditions.append("settlement_status = :ss")
        params["ss"] = settlement_status.upper().strip()
    if payment_channel:
        # Accept comma-separated list: 'SQR,DQR' → IN (:pc0, :pc1)
        channels = [c.strip().upper() for c in payment_channel.split(",") if c.strip()]
        if len(channels) == 1:
            conditions.append("payment_channel = :pc")
            params["pc"] = channels[0]
        else:
            placeholders = ", ".join(f":pc{i}" for i in range(len(channels)))
            conditions.append(f"payment_channel IN ({placeholders})")
            for i, ch in enumerate(channels):
                params[f"pc{i}"] = ch

    where = " AND ".join(conditions)

    try:
        rows = _rows(ctx.engine, f"""
            SELECT
                transaction_id,
                terminal_id,
                merchant_id,
                CAST(sale_amount AS NUMERIC(12,2))  AS sale_amount,
                response_code,
                response_description,
                card_type,
                payment_channel,
                retrieval_reference_number          AS rrn,
                system_trace_audit_number           AS stan,
                settlement_status,
                transaction_date::text              AS transaction_date,
                pos_entry_mode,
                invoice_number
            FROM pos_transaction_details
            WHERE {where}
            ORDER BY transaction_date DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("query_transactions", exc,
                    scope={"from_date": d1, "to_date": d2,
                           "response_code": response_code,
                           "terminal_id": terminal_id,
                           "merchant_id": merchant_id})

    return {
        "ok": True,
        "tool": "query_transactions",
        "data_through": anchor.isoformat(),
        "scope": {
            "from_date": d1, "to_date": d2,
            "response_code": response_code,
            "terminal_id": terminal_id,
            "merchant_id": merchant_id,
            "settlement_status": settlement_status,
        },
        "transactions": rows,
        "row_count": len(rows),
        "note": "Showing up to {} of the most recent matching transactions.".format(limit),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 11 — get_transaction  (single transaction by ID or RRN)
# ---------------------------------------------------------------------------

def get_transaction(
    ctx: OpsContext,
    *,
    transaction_id: str | None = None,
    rrn: str | None = None,
) -> dict[str, Any]:
    """
    Fetch the full record for a single transaction by transaction_id or
    retrieval_reference_number (RRN / STAN).

    Returns every populated column: amounts, card details, channel,
    entry mode, settlement status, EMI fields, timestamps, IP address,
    and app version. Use this to deep-dive on a specific failure after
    query_transactions surfaces the ID.
    """
    anchor = _anchor(ctx)

    if not transaction_id and not rrn:
        return {"ok": False, "tool": "get_transaction",
                "error": "Provide at least one of transaction_id or rrn.",
                "row_count": 0, "error": "Must supply transaction_id or rrn"}

    conditions = []
    params: dict[str, Any] = {}
    if transaction_id:
        conditions.append("transaction_id = :txn_id")
        params["txn_id"] = transaction_id.strip()
    if rrn:
        conditions.append("retrieval_reference_number = :rrn")
        params["rrn"] = rrn.strip()

    where = " OR ".join(conditions)

    try:
        rows = _rows(ctx.engine, f"""
            SELECT
                transaction_id,
                terminal_id,
                merchant_id,
                CAST(sale_amount AS NUMERIC(12,2))          AS sale_amount,
                CAST(amount AS NUMERIC(12,2))               AS authorized_amount,
                tip_amount,
                response_code,
                response_description,
                card_number,
                card_type,
                card_holder_name,
                payment_channel,
                retrieval_reference_number                  AS rrn,
                system_trace_audit_number                   AS stan,
                invoice_number,
                batch_number,
                pos_entry_mode,
                message_type_indicator,
                transaction_type,
                settlement_status,
                transaction_date::text                      AS transaction_date,
                request_date_time::text                     AS request_date_time,
                response_date_time::text                    AS response_date_time,
                app_version,
                app_name,
                device_serial_number,
                ip_address,
                currency,
                emi_rrn,
                emi_transaction_status,
                emi_tenure,
                host_name
            FROM pos_transaction_details
            WHERE {where}
            ORDER BY transaction_date DESC
            LIMIT 5
        """, params)
    except Exception as exc:
        return _err("get_transaction", exc,
                    scope={"transaction_id": transaction_id, "rrn": rrn})

    if not rows:
        return {"ok": False, "tool": "get_transaction",
                "error": f"No transaction found for id={transaction_id} rrn={rrn}",
                "row_count": 0, "data_through": anchor.isoformat()}

    return {
        "ok": True,
        "tool": "get_transaction",
        "data_through": anchor.isoformat(),
        "scope": {"transaction_id": transaction_id, "rrn": rrn},
        "transaction": rows[0],
        "all_matches": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 12 — get_switch_events  (payment switch / circuit events)
# ---------------------------------------------------------------------------

def get_switch_events(
    ctx: OpsContext,
    *,
    date_range: str | dict | None = "last_7d",
    severity: str | None = None,
    circuit: str | None = None,
    event_type: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """
    Query the payment switch event log — circuit breaker trips, routing failures,
    timeouts, maintenance windows, reconnect events.

    Filter by severity (CRITICAL/HIGH/MEDIUM/INFO), circuit (VISA/MASTERCARD/RUPAY/NPCI/INTERNAL),
    or event_type (CIRCUIT_DEGRADED/ROUTING_FAILURE/CIRCUIT_BREAKER_OPEN/CIRCUIT_RESTORED/etc.).

    Returns event_time, event_type, severity, switch_node, circuit, region,
    response_code, affected_txns, description, resolved_at.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 20), 100))

    conditions = ["event_time >= :d1", "event_time < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if severity:
        conditions.append("severity = :sev")
        params["sev"] = severity.upper().strip()
    if circuit:
        conditions.append("circuit ILIKE :circ")
        params["circ"] = f"%{circuit.strip()}%"
    if event_type:
        conditions.append("event_type = :etype")
        params["etype"] = event_type.upper().strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT event_time::text, event_type, severity, switch_node,
                   circuit, region, response_code, affected_txns,
                   description,
                   CASE WHEN resolved_at IS NULL THEN 'ACTIVE' ELSE 'RESOLVED' END AS state,
                   resolved_at::text
            FROM ops_switch_events
            WHERE {where}
            ORDER BY event_time DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_switch_events", exc, scope={"from_date": d1, "to_date": d2})

    active = [r for r in rows if r.get("state") == "ACTIVE"]
    return {
        "ok": True,
        "tool": "get_switch_events",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "severity": severity, "circuit": circuit},
        "events": rows,
        "active_event_count": len(active),
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 13 — get_network_status  (acquirer circuit health snapshot)
# ---------------------------------------------------------------------------

def get_network_status(
    ctx: OpsContext,
    *,
    circuit_type: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """
    Current health snapshot of all acquirer network circuits —
    VISA, MASTERCARD, RUPAY, NPCI, AMEX, INTERNAL settlement/recon.

    Returns status (UP/DOWN/DEGRADED/MAINTENANCE), 7-day uptime %,
    avg/p99 latency ms, error rate %, last incident time, and notes.

    Filter by circuit_type (VISA/MASTERCARD/RUPAY/NPCI/INTERNAL) or
    status (UP/DOWN/DEGRADED) to focus on problem circuits.
    """
    anchor = _anchor(ctx)
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if circuit_type:
        conditions.append("circuit_type ILIKE :ct")
        params["ct"] = f"%{circuit_type.strip()}%"
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT circuit_name, circuit_type, region, status,
                   uptime_7d_pct, avg_latency_ms, p99_latency_ms,
                   error_rate_pct, last_incident::text, last_checked::text, notes
            FROM ops_network_status
            {where}
            ORDER BY
                CASE status WHEN 'DOWN' THEN 0 WHEN 'DEGRADED' THEN 1
                            WHEN 'MAINTENANCE' THEN 2 ELSE 3 END,
                error_rate_pct DESC NULLS LAST
        """, params)
    except Exception as exc:
        return _err("get_network_status", exc)

    degraded = [r for r in rows if r.get("status") in ("DOWN", "DEGRADED")]
    return {
        "ok": True,
        "tool": "get_network_status",
        "data_through": anchor.isoformat(),
        "scope": {"circuit_type": circuit_type, "status_filter": status},
        "circuits": rows,
        "degraded_count": len(degraded),
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 14 — get_batch_jobs  (settlement / recon / ETL job runs)
# ---------------------------------------------------------------------------

def get_batch_jobs(
    ctx: OpsContext,
    *,
    date_range: str | dict | None = "last_7d",
    job_type: str | None = None,
    status: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """
    Query batch job run history — settlement, reconciliation, ETL, heartbeat sweeps.

    Filter by job_type (SETTLEMENT/RECON/REPORT/ETL/HEARTBEAT_SWEEP) and/or
    status (SUCCESS/FAILED/PARTIAL/RUNNING/SKIPPED).

    Returns job_name, job_type, status, started_at, duration_secs,
    records_input, records_processed, records_failed, error_code, error_message.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 20), 200))

    conditions = ["started_at >= :d1", "started_at < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if job_type:
        conditions.append("job_type = :jt")
        params["jt"] = job_type.upper().strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT job_run_id, job_name, job_type, status,
                   started_at::text, ended_at::text, duration_secs,
                   records_input, records_processed, records_failed,
                   error_code, error_message, triggered_by
            FROM ops_batch_jobs
            WHERE {where}
            ORDER BY started_at DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_batch_jobs", exc, scope={"from_date": d1, "to_date": d2})

    failed = [r for r in rows if r.get("status") in ("FAILED", "PARTIAL")]
    total_stuck = sum(int(r.get("records_failed") or 0) for r in failed)
    return {
        "ok": True,
        "tool": "get_batch_jobs",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "job_type": job_type, "status": status},
        "jobs": rows,
        "failed_job_count": len(failed),
        "total_records_stuck": total_stuck,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 15 — get_incidents  (incident / ticket history)
# ---------------------------------------------------------------------------

def get_incidents(
    ctx: OpsContext,
    *,
    terminal_id: str | None = None,
    merchant_id: str | None = None,
    response_code: str | None = None,
    status: str | None = None,
    priority: str | None = None,
    date_range: str | dict | None = "last_30d",
    limit: int = 20,
) -> dict[str, Any]:
    """
    Search incident / support ticket history.

    Filter by terminal_id, merchant_id, response_code, status (OPEN/IN_PROGRESS/RESOLVED/CLOSED),
    or priority (P1/P2/P3/P4). Returns ticket_id, title, priority, status, category,
    affected terminal/merchant, created/resolved timestamps, assigned team, and resolution notes.

    Use to check whether a current issue has an existing open ticket, or to pull
    historical context on a recurring failure.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 20), 100))

    conditions = ["created_at >= :d1", "created_at < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if terminal_id:
        conditions.append("terminal_id = :tid")
        params["tid"] = terminal_id.strip()
    if merchant_id:
        conditions.append("merchant_id = :mid")
        params["mid"] = merchant_id.strip()
    if response_code:
        conditions.append("response_code = :rc")
        params["rc"] = response_code.strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()
    if priority:
        conditions.append("priority = :pr")
        params["pr"] = priority.upper().strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ticket_id, title, priority, status, category,
                   affected_component, terminal_id, merchant_id, response_code,
                   created_at::text, updated_at::text, resolved_at::text,
                   assigned_to, team, resolution_notes
            FROM ops_incidents
            WHERE {where}
            ORDER BY
                CASE priority WHEN 'P1' THEN 0 WHEN 'P2' THEN 1
                              WHEN 'P3' THEN 2 ELSE 3 END,
                created_at DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_incidents", exc, scope={"from_date": d1, "to_date": d2})

    open_count = sum(1 for r in rows if r.get("status") in ("OPEN", "IN_PROGRESS"))
    return {
        "ok": True,
        "tool": "get_incidents",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "terminal_id": terminal_id,
                  "merchant_id": merchant_id, "response_code": response_code},
        "incidents": rows,
        "open_count": open_count,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 16 — get_deployments  (deployment / release events)
# ---------------------------------------------------------------------------

def get_deployments(
    ctx: OpsContext,
    *,
    date_range: str | dict | None = "last_7d",
    component: str | None = None,
    deploy_type: str | None = None,
    status: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """
    Deployment and release event history — firmware pushes, app updates,
    config changes, hotfixes, rollbacks.

    Filter by component (e.g. 'POS Terminal Firmware', 'SWITCH-MUM-01 Routing Table'),
    deploy_type (FIRMWARE/APP_UPDATE/CONFIG/HOTFIX/ROLLBACK), or status (SUCCESS/FAILED/PARTIAL).

    Returns deploy_id, component, deploy_type, version_from→version_to, status,
    deployed_at, terminals_targeted/updated/failed, change_ref, notes.

    Use to answer "did a deployment precede this failure?" — compare deploy timestamp
    to failure spike start time.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 20), 100))

    conditions = ["deployed_at >= :d1", "deployed_at < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if component:
        conditions.append("component ILIKE :comp")
        params["comp"] = f"%{component.strip()}%"
    if deploy_type:
        conditions.append("deploy_type = :dt")
        params["dt"] = deploy_type.upper().strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT deploy_id, component, deploy_type, version_from, version_to,
                   status, deployed_at::text, completed_at::text, deployed_by,
                   terminals_targeted, terminals_updated, terminals_failed,
                   change_ref, notes, rollback_reason
            FROM ops_deployments
            WHERE {where}
            ORDER BY deployed_at DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_deployments", exc, scope={"from_date": d1, "to_date": d2})

    failed = [r for r in rows if r.get("status") in ("FAILED", "PARTIAL", "ROLLED_BACK")]
    return {
        "ok": True,
        "tool": "get_deployments",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "component": component},
        "deployments": rows,
        "failed_count": len(failed),
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 17 — get_alerts  (active alerts + SLA breaches)
# ---------------------------------------------------------------------------

def get_alerts(
    ctx: OpsContext,
    *,
    active_only: bool = True,
    severity: str | None = None,
    terminal_id: str | None = None,
    date_range: str | dict | None = "last_7d",
    limit: int = 30,
) -> dict[str, Any]:
    """
    Active system alerts and SLA breach records.

    By default returns only active (unresolved) alerts. Set active_only=False
    to include recently resolved alerts in the date window.

    Filter by severity (CRITICAL/HIGH/MEDIUM/LOW) or terminal_id.

    Returns alert_name, alert_type, severity, fired_at, component,
    metric_name, metric_value, threshold_value, sla_target, sla_status,
    linked_incident, acknowledged_by.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 30), 200))

    conditions = ["fired_at >= :d1", "fired_at < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if active_only:
        conditions.append("is_active = TRUE")
    if severity:
        conditions.append("severity = :sev")
        params["sev"] = severity.upper().strip()
    if terminal_id:
        conditions.append("terminal_id = :tid")
        params["tid"] = terminal_id.strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT alert_name, alert_type, severity, is_active,
                   fired_at::text, resolved_at::text,
                   component, terminal_id, merchant_id,
                   metric_name, metric_value, threshold_value,
                   sla_target, sla_status,
                   linked_incident, acknowledged_by
            FROM ops_alerts
            WHERE {where}
            ORDER BY
                CASE severity WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1
                              WHEN 'MEDIUM' THEN 2 ELSE 3 END,
                fired_at DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_alerts", exc, scope={"from_date": d1, "to_date": d2})

    critical = sum(1 for r in rows if r.get("severity") == "CRITICAL")
    sla_breaches = sum(1 for r in rows if r.get("sla_status") == "BREACHED")
    return {
        "ok": True,
        "tool": "get_alerts",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "active_only": active_only},
        "alerts": rows,
        "critical_count": critical,
        "sla_breach_count": sla_breaches,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 18 — get_ownership  (who owns a component / circuit / terminal)
# ---------------------------------------------------------------------------

def get_ownership(
    ctx: OpsContext,
    *,
    component_id: str | None = None,
    component_type: str | None = None,
) -> dict[str, Any]:
    """
    Look up who owns a component — which team, who is on-call, escalation path,
    SLA tier, and linked runbook IDs.

    Pass component_id (e.g. 'VISA-MUM-PRIMARY', 'DAILY_SETTLEMENT_BATCH', 'Mumbai')
    and/or component_type (TERMINAL_GROUP/CIRCUIT/BATCH_JOB/SERVICE/REGION).

    Use this at the end of an RCA to answer "who do we call?" and "what is the SLA?".
    """
    anchor = _anchor(ctx)
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if component_id:
        conditions.append("component_id ILIKE :cid")
        params["cid"] = f"%{component_id.strip()}%"
    if component_type:
        conditions.append("component_type = :ctype")
        params["ctype"] = component_type.upper().strip()

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT component_type, component_id, team_name, team_email,
                   primary_contact, oncall_contact,
                   escalation_l1, escalation_l2,
                   sla_tier, runbook_ids, notes
            FROM ops_ownership_map
            {where}
            ORDER BY component_type, component_id
        """, params)
    except Exception as exc:
        return _err("get_ownership", exc)

    return {
        "ok": True,
        "tool": "get_ownership",
        "data_through": anchor.isoformat(),
        "scope": {"component_id": component_id, "component_type": component_type},
        "owners": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 19 — get_runbook  (fetch runbook steps for a code / component)
# ---------------------------------------------------------------------------

def get_runbook(
    ctx: OpsContext,
    *,
    response_code: str | None = None,
    component: str | None = None,
    runbook_id: str | None = None,
) -> dict[str, Any]:
    """
    Fetch the runbook(s) relevant to a response code, component, or specific runbook ID.

    Returns the runbook title, trigger condition, owner team, and the full step-by-step
    procedure. Use at the end of an RCA to surface the action playbook for the ops team.
    """
    anchor = _anchor(ctx)
    conditions: list[str] = []
    params: dict[str, Any] = {}

    if runbook_id:
        conditions.append("runbook_id = :rid")
        params["rid"] = runbook_id.upper().strip()
    elif response_code or component:
        search_terms = []
        if response_code:
            search_terms.append(response_code.strip())
        if component:
            search_terms.append(component.strip())
        for i, term in enumerate(search_terms):
            conditions.append(f"(applies_to ILIKE :t{i} OR title ILIKE :t{i})")
            params[f"t{i}"] = f"%{term}%"

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT runbook_id, title, applies_to, trigger,
                   owner_team, last_updated::text, steps
            FROM ops_runbooks
            {where}
            ORDER BY runbook_id
            LIMIT 3
        """, params)
    except Exception as exc:
        return _err("get_runbook", exc)

    return {
        "ok": True,
        "tool": "get_runbook",
        "data_through": anchor.isoformat(),
        "scope": {"response_code": response_code, "component": component, "runbook_id": runbook_id},
        "runbooks": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 21 — get_kafka_lag  (Kafka consumer group lag metrics)
# ---------------------------------------------------------------------------

def get_kafka_lag(
    ctx: OpsContext,
    *,
    topic: str | None = None,
    consumer_group: str | None = None,
    status: str | None = None,   # OK | SLOW | LAGGING | CRITICAL | STALE
    date_range: str | dict | None = "last_1h",
    limit: int = 30,
) -> dict[str, Any]:
    """
    Kafka consumer group lag metrics — snapshots of lag_messages and lag_seconds
    per topic/consumer_group/partition.

    Filter by topic (e.g. 'upi-callback-events'), consumer_group
    (e.g. 'merchant-notification-svc'), or status (OK/SLOW/LAGGING/CRITICAL).

    A large lag on 'upi-callback-events' / 'merchant-notification-svc' is a direct
    indicator that MQTT payment notifications are backlogged — the pipeline cannot
    keep up with the notification dispatch queue.

    Returns the most recent snapshot per topic+consumer_group within the window.
    """
    anchor = _anchor(ctx)
    # Support short windows like last_1h / last_6h
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 30), 200))

    conditions = ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if topic:
        conditions.append("topic ILIKE :topic")
        params["topic"] = f"%{topic.strip()}%"
    if consumer_group:
        conditions.append("consumer_group ILIKE :cg")
        params["cg"] = f"%{consumer_group.strip()}%"
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = " AND ".join(conditions)
    try:
        # Latest snapshot per topic/consumer_group/partition in the window
        rows = _rows(ctx.engine, f"""
            SELECT DISTINCT ON (topic, consumer_group, partition_no)
                ts::text, topic, consumer_group, partition_no,
                current_offset, log_end_offset, lag_messages, lag_seconds,
                broker_id, status, environment
            FROM ops_kafka_lag
            WHERE {where}
            ORDER BY topic, consumer_group, partition_no, ts DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_kafka_lag", exc, scope={"from_date": d1, "to_date": d2,
                                                  "topic": topic, "consumer_group": consumer_group})

    critical = [r for r in rows if r.get("status") in ("CRITICAL", "LAGGING")]
    total_lag = sum(r.get("lag_messages", 0) for r in rows)

    # Aggregate by topic+consumer_group for easy reading
    agg: dict[str, dict] = {}
    for r in rows:
        key = f"{r['topic']}|{r['consumer_group']}"
        if key not in agg:
            agg[key] = {"topic": r["topic"], "consumer_group": r["consumer_group"],
                        "total_lag_messages": 0, "max_lag_seconds": 0,
                        "partitions": 0, "status": "OK", "broker_id": r["broker_id"],
                        "sampled_at": r["ts"]}
        agg[key]["total_lag_messages"] += r.get("lag_messages", 0)
        agg[key]["max_lag_seconds"] = max(agg[key]["max_lag_seconds"],
                                           r.get("lag_seconds", 0) or 0)
        agg[key]["partitions"] += 1
        if r.get("status") in ("CRITICAL", "LAGGING", "SLOW") and agg[key]["status"] == "OK":
            agg[key]["status"] = r["status"]
        if r.get("status") == "CRITICAL":
            agg[key]["status"] = "CRITICAL"

    return {
        "ok": True,
        "tool": "get_kafka_lag",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "topic": topic,
                  "consumer_group": consumer_group, "status_filter": status},
        "lag_by_topic": sorted(agg.values(),
                                key=lambda x: x["total_lag_messages"], reverse=True),
        "raw_snapshots": rows,
        "critical_count": len(critical),
        "total_lag_messages": total_lag,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 22 — get_mqtt_delivery_stats  (MQTT notification delivery records)
# ---------------------------------------------------------------------------

def get_mqtt_delivery_stats(
    ctx: OpsContext,
    *,
    merchant_id: str | None = None,
    notification_type: str | None = None,   # PAYMENT_SUCCESS | PAYMENT_FAILURE | STATUS_UPDATE
    status: str | None = None,              # DELIVERED | FAILED | RETRYING | EXPIRED | PENDING
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    MQTT payment notification delivery records — one row per notification attempt.

    Filter by merchant_id, notification_type (PAYMENT_SUCCESS / PAYMENT_FAILURE /
    STATUS_UPDATE), or delivery status (DELIVERED / FAILED / RETRYING / EXPIRED).

    Use to diagnose why merchants are not receiving payment confirmations.
    A high count of FAILED/EXPIRED PAYMENT_SUCCESS notifications is the
    fingerprint of a ghost payment / callback delivery failure incident.

    Returns ts, merchant_id, terminal_id, notification_type, status, retry_count,
    error_code, error_msg, broker_id.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 500))

    conditions = ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if merchant_id:
        conditions.append("merchant_id = :mid")
        params["mid"] = merchant_id.strip()
    if notification_type:
        conditions.append("notification_type = :nt")
        params["nt"] = notification_type.upper().strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ts::text, merchant_id, terminal_id, notification_type,
                   status, retry_count, last_attempt_ts::text,
                   error_code, error_msg, topic, broker_id
            FROM ops_mqtt_delivery
            WHERE {where}
            ORDER BY ts DESC
            LIMIT :limit
        """, params)

        # Summary counts
        summary_rows = _rows(ctx.engine, f"""
            SELECT status, notification_type, COUNT(*) AS cnt,
                   MAX(retry_count) AS max_retries
            FROM ops_mqtt_delivery
            WHERE {where}
            GROUP BY status, notification_type
            ORDER BY cnt DESC
        """, params)
    except Exception as exc:
        return _err("get_mqtt_delivery_stats", exc,
                    scope={"from_date": d1, "to_date": d2, "merchant_id": merchant_id})

    failed_total  = sum(r["cnt"] for r in summary_rows if r["status"] in ("FAILED", "EXPIRED"))
    delivered_total = sum(r["cnt"] for r in summary_rows if r["status"] == "DELIVERED")
    total = sum(r["cnt"] for r in summary_rows)
    delivery_rate = round(delivered_total / total * 100, 1) if total else 0.0

    return {
        "ok": True,
        "tool": "get_mqtt_delivery_stats",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "merchant_id": merchant_id,
                  "notification_type": notification_type, "status_filter": status},
        "summary": summary_rows,
        "delivery_rate_pct": delivery_rate,
        "failed_count": failed_total,
        "delivered_count": delivered_total,
        "total_count": total,
        "records": rows,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 23 — search_logs  (structured application log search)
# ---------------------------------------------------------------------------

def search_logs(
    ctx: OpsContext,
    *,
    source: str | None = None,    # dux_core | api_gateway | kafka | mqtt_broker | redis | tms | switch
    level: str | None = None,     # ERROR | WARN | INFO | DEBUG
    keyword: str | None = None,   # text search on message
    trace_id: str | None = None,  # follow a specific request trace
    merchant_id: str | None = None,
    terminal_id: str | None = None,
    incident_id: str | None = None,
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    Full-text search and filter on structured application logs from all components.

    Sources: dux_core (DUX Core middleware), api_gateway (WAF + API gateway),
             kafka (Kafka broker/consumer metrics), mqtt_broker (MQTT notification broker),
             redis (Redis cache), tms (DUX Connect TMS), switch (Lyra Switch).

    Filter by source, level (ERROR/WARN/INFO), keyword (searches message text),
    trace_id (for request-level correlation), merchant_id, terminal_id, or incident_id.

    Returns ts, source, level, component, message, context (JSON), trace_id.

    Use to get raw log evidence during RCA:
    - "What was DUX Core logging at 10:02 on April 25?" → source='dux_core', level='ERROR'
    - "Show me all logs for INC-2026-0410" → incident_id='INC-2026-0410'
    - "What happened to merchant SP0000053446's callbacks?" → merchant_id + level='ERROR'
    - "Trace a specific transaction" → trace_id from a transaction record
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 500))

    # When filtering by incident_id or trace_id the date range is irrelevant and
    # would silently exclude historical incidents — skip it in that case.
    skip_date_filter = bool(incident_id or trace_id)
    conditions: list[str] = [] if skip_date_filter else ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"limit": limit}
    if not skip_date_filter:
        params.update({"d1": d1, "d2": d2})

    if source:
        # Support comma-separated sources: 'dux_core,kafka'
        srcs = [s.strip().lower() for s in source.split(",")]
        placeholders = ", ".join(f":src{i}" for i in range(len(srcs)))
        conditions.append(f"source IN ({placeholders})")
        for i, s in enumerate(srcs):
            params[f"src{i}"] = s
    if level:
        conditions.append("level = :lvl")
        params["lvl"] = level.upper().strip()
    if keyword:
        conditions.append("message ILIKE :kw")
        params["kw"] = f"%{keyword.strip()}%"
    if trace_id:
        conditions.append("trace_id = :tid")
        params["tid"] = trace_id.strip()
    if merchant_id:
        conditions.append("merchant_id = :mid")
        params["mid"] = merchant_id.strip()
    if terminal_id:
        conditions.append("terminal_id = :termid")
        params["termid"] = terminal_id.strip()
    if incident_id:
        conditions.append("incident_id = :incid")
        params["incid"] = incident_id.strip()

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ts::text, source, level, component, message,
                   context::text AS context_json,
                   trace_id, merchant_id, terminal_id, incident_id
            FROM ops_logs
            {where}
            ORDER BY ts ASC
            LIMIT :limit
        """, params)

        # Level breakdown for the query scope
        breakdown = _rows(ctx.engine, f"""
            SELECT source, level, COUNT(*) AS cnt
            FROM ops_logs
            {where}
            GROUP BY source, level
            ORDER BY cnt DESC
            LIMIT 20
        """, params)
    except Exception as exc:
        return _err("search_logs", exc,
                    scope={"from_date": d1, "to_date": d2, "source": source,
                           "level": level, "keyword": keyword})

    error_count = sum(r["cnt"] for r in breakdown if r["level"] == "ERROR")
    warn_count  = sum(r["cnt"] for r in breakdown if r["level"] == "WARN")

    return {
        "ok": True,
        "tool": "search_logs",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "source": source, "level": level,
                  "keyword": keyword, "incident_id": incident_id},
        "logs": rows,
        "level_breakdown": breakdown,
        "error_count_in_scope": error_count,
        "warn_count_in_scope": warn_count,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 20 — get_connectivity_events  (soundbox MQTT disconnect / reconnect log)
# ---------------------------------------------------------------------------

def get_connectivity_events(
    ctx: OpsContext,
    *,
    terminal_id: str | None = None,
    merchant_id: str | None = None,
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    Query the soundbox MQTT connectivity event log — disconnect and reconnect events
    with reasons (NETWORK_LOSS, POWER_OFF, APP_CRASH, TIMEOUT, etc.).

    Use to understand why a terminal lost connectivity. Filter by terminal_id or
    merchant_id. Returns serial_number, terminal_id, merchant_id, mqtt_status,
    reason, and event timestamp.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 500))

    conditions = ["d.created_date >= :d1", "d.created_date < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if terminal_id:
        conditions.append("d.terminal_id = :tid")
        params["tid"] = terminal_id.strip()
    if merchant_id:
        conditions.append("d.merchant_id = :mid")
        params["mid"] = merchant_id.strip()

    where = " AND ".join(conditions)
    try:
        # LEFT JOIN tid_master so each event carries its region/city — terminal→region
        # lives here, NOT via the merchant. This lets "map their regions" be answered
        # inline without a second lookup.
        rows = _rows(ctx.engine, f"""
            SELECT d.serial_number, d.terminal_id, d.merchant_id,
                   d.mqttconstatus AS mqtt_status,
                   d.reason,
                   t.state_name AS region, t.city,
                   d.created_date::text AS event_time
            FROM soundbox_disconnectivity_log d
            LEFT JOIN tid_master t ON t.terminal_id = d.terminal_id
            WHERE {where}
            ORDER BY d.created_date DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_connectivity_events", exc,
                    scope={"from_date": d1, "to_date": d2,
                           "terminal_id": terminal_id, "merchant_id": merchant_id})

    # Summarise disconnect reasons
    reason_counts: dict[str, int] = {}
    for r in rows:
        reason = str(r.get("reason") or "UNKNOWN").strip()
        reason_counts[reason] = reason_counts.get(reason, 0) + 1

    # Summarise regions (so a follow-up "their regions" is already answered).
    region_counts: dict[str, int] = {}
    for r in rows:
        region = str(r.get("region") or "Unknown").strip()
        region_counts[region] = region_counts.get(region, 0) + 1
    region_summary = sorted(
        ({"region": k, "events": v} for k, v in region_counts.items()),
        key=lambda x: x["events"], reverse=True)

    return {
        "ok": True,
        "tool": "get_connectivity_events",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2,
                  "terminal_id": terminal_id, "merchant_id": merchant_id},
        "events": rows,
        "reason_summary": reason_counts,
        "region_summary": region_summary,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 24 — get_isg_pg_metrics  (ISG Payment Gateway routing metrics)
# ---------------------------------------------------------------------------

def get_isg_pg_metrics(
    ctx: OpsContext,
    *,
    bank_id: str | None = None,       # e.g. 'ICICI-VISA-PRIMARY'
    scheme: str | None = None,        # VISA | MASTERCARD | RUPAY | UPI | AMEX
    status: str | None = None,        # OK | SLOW | ELEVATED | DEGRADED | RECOVERING
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    ISG Payment Gateway routing metrics — hourly snapshots per bank/scheme endpoint.

    Distinct from Lyra Switch: the switch handles routing decisions, the PG handles
    the actual bank connection and authorization. A PG latency spike (p99 > 500ms)
    causes code-91 timeouts even when the switch is healthy.

    Key signal: if Lyra Switch shows healthy but code-91 is spiking, check PG metrics.
    Filter by bank_id (e.g. 'ICICI-VISA-PRIMARY'), scheme (VISA/MC/RUPAY/UPI), or
    status (OK/DEGRADED/RECOVERING).

    Returns avg_latency_ms, p99_latency_ms, error_rate_pct, timeout_count, status.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 500))

    conditions = ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if bank_id:
        conditions.append("bank_id ILIKE :bid")
        params["bid"] = f"%{bank_id.strip()}%"
    if scheme:
        conditions.append("scheme = :sch")
        params["sch"] = scheme.upper().strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ts::text, bank_id, scheme, endpoint,
                   requests_count, success_count, error_count, timeout_count,
                   avg_latency_ms, p99_latency_ms, error_rate_pct, status
            FROM ops_isg_pg_metrics
            WHERE {where}
            ORDER BY ts DESC, error_rate_pct DESC
            LIMIT :limit
        """, params)

        summary = _rows(ctx.engine, f"""
            SELECT bank_id, scheme,
                   MAX(p99_latency_ms) AS peak_p99_ms,
                   AVG(avg_latency_ms)::INT AS avg_latency_ms,
                   AVG(error_rate_pct)::NUMERIC(5,2) AS avg_error_rate_pct,
                   SUM(timeout_count) AS total_timeouts,
                   -- worst_status by SEVERITY rank, not alphabetical MAX() — a plain
                   -- MAX() returns 'OK' over 'DEGRADED' (O > D) and masks degradation.
                   (ARRAY_AGG(status ORDER BY CASE status
                        WHEN 'DEGRADED' THEN 5 WHEN 'ELEVATED' THEN 4
                        WHEN 'RECOVERING' THEN 3 WHEN 'SLOW' THEN 2
                        WHEN 'OK' THEN 1 ELSE 0 END DESC))[1] AS worst_status
            FROM ops_isg_pg_metrics
            WHERE {where}
            GROUP BY bank_id, scheme
            ORDER BY peak_p99_ms DESC
        """, params)
    except Exception as exc:
        return _err("get_isg_pg_metrics", exc,
                    scope={"from_date": d1, "to_date": d2, "bank_id": bank_id, "scheme": scheme})

    degraded = [r for r in summary if r.get("worst_status") in ("DEGRADED", "ELEVATED", "RECOVERING")]
    return {
        "ok": True,
        "tool": "get_isg_pg_metrics",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "bank_id": bank_id, "scheme": scheme},
        "summary_by_endpoint": summary,
        "hourly_snapshots": rows,
        "degraded_endpoints": degraded,
        "degraded_count": len(degraded),
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 25 — get_emi_dcc_status  (HPY EMI installment + DCC events)
# ---------------------------------------------------------------------------

def get_emi_dcc_status(
    ctx: OpsContext,
    *,
    product: str | None = None,    # EMI | DCC
    status: str | None = None,     # SUCCESS | FAILED | PARTIAL | STALE
    date_range: str | dict | None = "last_7d",
    limit: int = 30,
) -> dict[str, Any]:
    """
    HPY EMI installment and DCC (Dynamic Currency Conversion) events.

    Use to diagnose:
    - DCC transactions failing: look for DCC_RATE_STALE or DCC_RATE_REFRESH FAILED
    - EMI batch issues: look for EMI_BATCH_PARTIAL or EMI_BATCH_COMPLETE FAILED
    - DCC confusion complaints: correlate DCC_RATE_STALE event with merchant complaint spike

    Returns event_type, product, status, error_code, error_msg, records_count, amount.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 30), 200))

    conditions = ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if product:
        conditions.append("product = :prod")
        params["prod"] = product.upper().strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = " AND ".join(conditions)
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ts::text, event_type, product, scheme, bank_id,
                   records_count, CAST(amount AS NUMERIC(14,2)) AS amount,
                   currency, status, error_code, error_msg,
                   resolved_at::text, incident_id
            FROM ops_emi_dcc_events
            WHERE {where}
            ORDER BY ts DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_emi_dcc_status", exc,
                    scope={"from_date": d1, "to_date": d2, "product": product})

    failed = [r for r in rows if r.get("status") in ("FAILED", "STALE", "PARTIAL")]
    return {
        "ok": True,
        "tool": "get_emi_dcc_status",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "product": product},
        "events": rows,
        "failed_count": len(failed),
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 26 — get_db_health  (Redis / MongoDB / Postgres health)
# ---------------------------------------------------------------------------

def get_db_health(
    ctx: OpsContext,
    *,
    db_type: str | None = None,       # REDIS | MONGODB | POSTGRES
    instance_id: str | None = None,
    status: str | None = None,        # OK | ELEVATED | DEGRADED | CRITICAL
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    Database and cache health snapshots — Redis, MongoDB, Postgres.

    Returns connection pool utilization, latency, replication lag, memory usage,
    and ops_per_sec. Critical for RCA:
    - Redis CRITICAL pool utilization → notification retry flood (UPI ghost payment pattern)
    - MongoDB high replication lag → stale merchant config reads → DCC confusion
    - Postgres pool exhaustion → ISG PG timeout retry amplification

    Filter by db_type (REDIS/MONGODB/POSTGRES), instance_id, or status.
    Returns latest snapshot per instance (or full history in the window).
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 500))

    conditions = ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}

    if db_type:
        dbs = [d.strip().upper() for d in db_type.split(",")]
        placeholders = ", ".join(f":db{i}" for i in range(len(dbs)))
        conditions.append(f"db_type IN ({placeholders})")
        for i, d in enumerate(dbs):
            params[f"db{i}"] = d
    if instance_id:
        conditions.append("instance_id ILIKE :iid")
        params["iid"] = f"%{instance_id.strip()}%"
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = " AND ".join(conditions)
    try:
        # Latest snapshot per instance
        latest = _rows(ctx.engine, f"""
            SELECT DISTINCT ON (instance_id)
                ts::text, db_type, instance_id, role, status,
                conn_pool_used, conn_pool_max, utilization_pct,
                latency_ms, replication_lag_ms, memory_used_mb, memory_max_mb,
                ops_per_sec, error_msg
            FROM ops_db_health
            WHERE {where}
            ORDER BY instance_id, ts DESC
        """, params)

        degraded_history = _rows(ctx.engine, f"""
            SELECT ts::text, db_type, instance_id, status, utilization_pct,
                   replication_lag_ms, error_msg
            FROM ops_db_health
            WHERE {where}
              AND status IN ('CRITICAL','DEGRADED','ELEVATED')
            ORDER BY ts DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_db_health", exc,
                    scope={"from_date": d1, "to_date": d2, "db_type": db_type})

    critical_instances = [r for r in latest if r.get("status") in ("CRITICAL", "DEGRADED")]
    return {
        "ok": True,
        "tool": "get_db_health",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "db_type": db_type},
        "latest_per_instance": latest,
        "degraded_history": degraded_history,
        "critical_count": len(critical_instances),
        "row_count": len(latest),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 27 — get_crm_tickets  (ISG CRM customer complaint tickets)
# ---------------------------------------------------------------------------

def get_crm_tickets(
    ctx: OpsContext,
    *,
    category: str | None = None,    # DEBIT_NO_CREDIT | OTP_NOT_RECEIVED | PAYMENT_FAILED | DCC_CONFUSION | EMI_ISSUE | DOUBLE_DEBIT
    merchant_id: str | None = None,
    incident_id: str | None = None,
    status: str | None = None,      # OPEN | IN_PROGRESS | RESOLVED | CLOSED
    date_range: str | dict | None = "last_7d",
    limit: int = 30,
) -> dict[str, Any]:
    """
    ISG CRM customer complaint tickets — the demand-side signal for payments failures.

    Categories:
    - DEBIT_NO_CREDIT: customer charged, merchant not credited (ghost payment signature)
    - OTP_NOT_RECEIVED: OTP not delivered — root cause is often ISG MMS gateway, NOT issuer
    - PAYMENT_FAILED: general card/UPI failure complaints
    - DCC_CONFUSION: customer confused by dynamic currency conversion
    - DOUBLE_DEBIT: duplicate charge complaints

    A spike in OTP_NOT_RECEIVED complaints correlated with code-05 is the key signal
    that distinguishes SMS gateway failure from genuine issuer decline.

    Returns ticket_id, category, channel, amount, complaint_text, status, incident_id.
    """
    anchor = _anchor(ctx)
    skip_date = bool(incident_id)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 30), 500))

    conditions: list[str] = [] if skip_date else ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"limit": limit}
    if not skip_date:
        params.update({"d1": d1, "d2": d2})

    if category:
        conditions.append("category = :cat")
        params["cat"] = category.upper().strip()
    if merchant_id:
        conditions.append("merchant_id = :mid")
        params["mid"] = merchant_id.strip()
    if incident_id:
        conditions.append("incident_id = :incid")
        params["incid"] = incident_id.strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ticket_id, ts::text, category, sub_category, channel,
                   merchant_id, terminal_id, transaction_id,
                   CAST(amount AS NUMERIC(12,2)) AS amount,
                   complaint_text, status, resolution, resolved_at::text, incident_id
            FROM ops_crm_tickets
            {where}
            ORDER BY ts DESC
            LIMIT :limit
        """, params)

        breakdown = _rows(ctx.engine, f"""
            SELECT category, status, COUNT(*) AS cnt, SUM(amount) AS total_amount
            FROM ops_crm_tickets
            {where}
            GROUP BY category, status
            ORDER BY cnt DESC
            LIMIT 20
        """, params)
    except Exception as exc:
        return _err("get_crm_tickets", exc,
                    scope={"from_date": d1, "to_date": d2, "category": category})

    open_count = sum(r["cnt"] for r in breakdown if r["status"] in ("OPEN", "IN_PROGRESS"))
    return {
        "ok": True,
        "tool": "get_crm_tickets",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "category": category, "incident_id": incident_id},
        "tickets": rows,
        "breakdown_by_category": breakdown,
        "open_count": open_count,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 28 — get_sms_delivery_stats  (ISG MMS SMS/Email delivery)
# ---------------------------------------------------------------------------

def get_sms_delivery_stats(
    ctx: OpsContext,
    *,
    msg_type: str | None = None,   # OTP | PAYMENT_ALERT | MERCHANT_NOTIFICATION
    operator: str | None = None,   # JIO | AIRTEL | VODAFONE | BSNL
    status: str | None = None,     # DELIVERED | FAILED | THROTTLED | EXPIRED
    incident_id: str | None = None,
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    ISG MMS SMS and email delivery stats — OTP, payment alerts, merchant notifications.

    CRITICAL CAUSALITY: A spike in OTP (msg_type='OTP') delivery failures with
    status='FAILED' and error_code='ERR_GATEWAY_CONGESTED' or 'ERR_OPERATOR_THROTTLE'
    explains code-05 (Do Not Honour) spikes that look like issuer declines but are
    actually OTP timeout failures. Always cross-check when diagnosing sudden code-05 spikes.

    Filter by msg_type, operator (JIO/AIRTEL/VODAFONE/BSNL), status, or incident_id.
    Returns delivery_rate_pct, failed_count, operator breakdown.
    """
    anchor = _anchor(ctx)
    skip_date = bool(incident_id)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 500))

    conditions: list[str] = [] if skip_date else ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"limit": limit}
    if not skip_date:
        params.update({"d1": d1, "d2": d2})

    if msg_type:
        conditions.append("msg_type = :mtype")
        params["mtype"] = msg_type.upper().strip()
    if operator:
        conditions.append("operator = :op")
        params["op"] = operator.upper().strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()
    if incident_id:
        conditions.append("incident_id = :incid")
        params["incid"] = incident_id.strip()

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ts::text, msg_type, channel, operator, status,
                   retry_count, delivery_ms, error_code, error_msg, incident_id
            FROM ops_sms_delivery
            {where}
            ORDER BY ts DESC
            LIMIT :limit
        """, params)

        summary = _rows(ctx.engine, f"""
            SELECT operator, msg_type, status, COUNT(*) AS cnt,
                   AVG(delivery_ms)::INT AS avg_delivery_ms,
                   error_code
            FROM ops_sms_delivery
            {where}
            GROUP BY operator, msg_type, status, error_code
            ORDER BY cnt DESC
            LIMIT 30
        """, params)
    except Exception as exc:
        return _err("get_sms_delivery_stats", exc,
                    scope={"from_date": d1, "to_date": d2, "msg_type": msg_type})

    total = sum(r["cnt"] for r in summary)
    delivered = sum(r["cnt"] for r in summary if r["status"] == "DELIVERED")
    failed    = sum(r["cnt"] for r in summary if r["status"] in ("FAILED", "THROTTLED", "EXPIRED"))
    delivery_rate = round(delivered / total * 100, 1) if total else 0.0

    return {
        "ok": True,
        "tool": "get_sms_delivery_stats",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2, "msg_type": msg_type, "operator": operator},
        "summary_by_operator": summary,
        "records": rows,
        "delivery_rate_pct": delivery_rate,
        "failed_count": failed,
        "delivered_count": delivered,
        "total_count": total,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 29 — get_nac_events  (NAC terminal network authorization)
# ---------------------------------------------------------------------------

def get_nac_events(
    ctx: OpsContext,
    *,
    terminal_id: str | None = None,
    event_type: str | None = None,   # AUTH_SUCCESS | AUTH_FAILURE | SESSION_EXPIRED | RE_AUTH | IP_BLOCKED
    incident_id: str | None = None,
    date_range: str | dict | None = "last_7d",
    limit: int = 50,
) -> dict[str, Any]:
    """
    NAC (Network Access Control) terminal authorization events.

    Use to diagnose unexplained terminal offline events that are NOT caused by
    MQTT disconnect or power failure:
    - SESSION_EXPIRED in bulk (same timestamp): TMS config bug (check get_tms_events)
    - AUTH_FAILURE cluster: certificate mismatch or IP block after NAC policy change
    - IP_BLOCKED: suspicious traffic flagged by NAC; check if terminal firmware was updated

    Filter by terminal_id, event_type, or incident_id.
    """
    anchor = _anchor(ctx)
    skip_date = bool(incident_id)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 50), 500))

    conditions: list[str] = [] if skip_date else ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"limit": limit}
    if not skip_date:
        params.update({"d1": d1, "d2": d2})

    if terminal_id:
        conditions.append("terminal_id = :tid")
        params["tid"] = terminal_id.strip()
    if event_type:
        conditions.append("event_type = :etype")
        params["etype"] = event_type.upper().strip()
    if incident_id:
        conditions.append("incident_id = :incid")
        params["incid"] = incident_id.strip()

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ts::text, terminal_id, merchant_id, event_type,
                   ip_address, network_type, reason,
                   session_duration_mins, resolved_by, incident_id
            FROM ops_nac_events
            {where}
            ORDER BY ts DESC
            LIMIT :limit
        """, params)

        etype_counts = _rows(ctx.engine, f"""
            SELECT event_type, COUNT(*) AS cnt,
                   COUNT(DISTINCT terminal_id) AS terminals_affected
            FROM ops_nac_events
            {where}
            GROUP BY event_type ORDER BY cnt DESC
        """, params)
    except Exception as exc:
        return _err("get_nac_events", exc,
                    scope={"from_date": d1, "to_date": d2, "terminal_id": terminal_id})

    session_expired = sum(r["cnt"] for r in etype_counts if r["event_type"] == "SESSION_EXPIRED")
    return {
        "ok": True,
        "tool": "get_nac_events",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2,
                  "terminal_id": terminal_id, "event_type": event_type},
        "events": rows,
        "event_type_summary": etype_counts,
        "session_expired_count": session_expired,
        "row_count": len(rows),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Tool 30 — get_tms_events  (DUX Connect TMS terminal config push events)
# ---------------------------------------------------------------------------

def get_tms_events(
    ctx: OpsContext,
    *,
    event_type: str | None = None,   # CONFIG_PUSH | FIRMWARE_PUSH | PARAM_UPDATE | KEY_INJECTION | CERT_RENEWAL
    deploy_id: str | None = None,
    terminal_id: str | None = None,
    status: str | None = None,       # SUCCESS | FAILED | PARTIAL
    incident_id: str | None = None,
    date_range: str | dict | None = "last_7d",
    limit: int = 30,
) -> dict[str, Any]:
    """
    DUX Connect TMS (Terminal Management System) push events — config pushes,
    firmware updates, parameter updates, key injection, certificate renewals.

    Use to:
    - Identify TMS config pushes that preceded a failure (compare timestamp to incident)
    - Find the specific config change that caused NAC session expiry or BIN routing issues
    - Verify rollback was successfully pushed after a bad config
    - Check if a firmware version correlates with a code-05 EMV parsing failure

    Filter by event_type, deploy_id, terminal_id, status, or incident_id.
    """
    anchor = _anchor(ctx)
    skip_date = bool(incident_id or deploy_id)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 30), 200))

    conditions: list[str] = [] if skip_date else ["ts >= :d1", "ts < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"limit": limit}
    if not skip_date:
        params.update({"d1": d1, "d2": d2})

    if event_type:
        conditions.append("event_type = :etype")
        params["etype"] = event_type.upper().strip()
    if deploy_id:
        conditions.append("deploy_id ILIKE :did")
        params["did"] = f"%{deploy_id.strip()}%"
    if terminal_id:
        conditions.append("terminal_id = :tid")
        params["tid"] = terminal_id.strip()
    if status:
        conditions.append("status = :st")
        params["st"] = status.upper().strip()
    if incident_id:
        conditions.append("incident_id = :incid")
        params["incid"] = incident_id.strip()

    where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
    try:
        rows = _rows(ctx.engine, f"""
            SELECT ts::text, event_type, deploy_id, terminal_id, merchant_id,
                   terminals_targeted, terminals_success, terminals_failed,
                   version_before, version_after, status,
                   error_code, error_msg, triggered_by, incident_id
            FROM ops_tms_events
            {where}
            ORDER BY ts DESC
            LIMIT :limit
        """, params)
    except Exception as exc:
        return _err("get_tms_events", exc,
                    scope={"from_date": d1, "to_date": d2, "event_type": event_type})

    failed = [r for r in rows if r.get("status") in ("FAILED", "PARTIAL")]
    return {
        "ok": True,
        "tool": "get_tms_events",
        "data_through": anchor.isoformat(),
        "scope": {"from_date": d1, "to_date": d2,
                  "event_type": event_type, "incident_id": incident_id},
        "events": rows,
        "failed_count": len(failed),
        "row_count": len(rows),
        "error": None,
    }


# =============================================================================
# In-memory chart store  (demo-grade — survives the server process lifetime)
# =============================================================================

_chart_store: dict[str, Any] = {}


def store_chart(spec: dict) -> str:
    """Persist a chart spec and return a short stable ID."""
    cid = "ch_" + _uuid_mod.uuid4().hex[:8]
    _chart_store[cid] = spec
    return cid


def get_chart(chart_id: str) -> dict | None:
    """Retrieve a stored chart spec by ID. Returns None if not found."""
    return _chart_store.get(chart_id)


# =============================================================================
# Tool 31: get_trend_analytics
# =============================================================================

_CHART_COLORS = [
    "#3b82f6",   # blue
    "#10b981",   # emerald
    "#ef4444",   # red
    "#f59e0b",   # amber
    "#8b5cf6",   # violet
    "#ec4899",   # pink
    "#06b6d4",   # cyan
    "#84cc16",   # lime
]

_GRAN_MAP: dict[str, str] = {"hour": "hour", "day": "day", "week": "week"}


def _fmt_period(p: Any, granularity: str) -> str:
    """Format a period value (ISO string, datetime, or date) as a short chart label."""
    if isinstance(p, str):
        try:
            # _clean() converts datetime → isoformat, strip tz suffix for parsing
            p = dt.datetime.fromisoformat(p.split("+")[0].split("Z")[0].rstrip())
        except ValueError:
            return p
    if hasattr(p, "astimezone"):
        p = p.astimezone(dt.timezone.utc).replace(tzinfo=None)
    if isinstance(p, dt.datetime):
        if granularity == "hour":
            return p.strftime("%b %d %H:%M")
        return p.strftime("%b %d")
    if isinstance(p, dt.date):
        return p.strftime("%b %d")
    return str(p)


def _window_label(d1: str, d2: str) -> str:
    """Short human label for a date window, e.g. 'Apr 10 – Jun 09'."""
    try:
        s = dt.date.fromisoformat(d1)
        e = dt.date.fromisoformat(d2)
        return f"{s.strftime('%b %d')} – {e.strftime('%b %d, %Y')}"
    except Exception:
        return f"{d1} – {d2}"


# ── sub-functions ──────────────────────────────────────────────────────────────

def _trend_success_rate(ctx: OpsContext, gran: str, d1: str, d2: str,
                        anchor: dt.date) -> dict[str, Any]:
    rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', txn_date::timestamp) AS period,
               ROUND(
                   SUM(success_txn_count)::numeric /
                   NULLIF(SUM(total_txn_count), 0) * 100, 2
               ) AS sr,
               SUM(total_txn_count)   AS attempts,
               SUM(success_txn_count) AS successful
        FROM transaction_trends
        WHERE txn_date BETWEEN :d1 AND :d2
        GROUP BY 1 ORDER BY 1
    """, {"d1": d1, "d2": d2})

    if not rows:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "success_rate",
                "data_through": anchor.isoformat(), "trend_data": [], "chart_id": None,
                "row_count": 0, "error": None}

    labels   = [_fmt_period(r["period"], gran) for r in rows]
    sr_vals  = [r["sr"] for r in rows]
    valid    = [v for v in sr_vals if v is not None]
    y_min    = max(0.0, float(min(valid) - 8) // 5 * 5) if valid else 0.0

    spec = {
        "chart_type": "line",
        "title": f"Fleet Success Rate — {_window_label(d1, d2)}",
        "labels": labels,
        "datasets": [{
            "label": "Success Rate %",
            "data": [float(v) if v is not None else None for v in sr_vals],
            "color": "#10b981",
        }],
        "y_axis_label": "Success Rate (%)",
        "y_min": y_min,
        "y_max": 100.0,
    }
    chart_id = store_chart(spec)

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "success_rate",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "summary": {
            "avg_sr_pct": round(sum(valid) / len(valid), 2) if valid else None,
            "min_sr_pct": min(valid) if valid else None,
            "max_sr_pct": max(valid) if valid else None,
            "trend": ("improving" if valid and valid[-1] > valid[0]
                      else "declining" if valid and valid[-1] < valid[0]
                      else "stable"),
            "worst_period": labels[sr_vals.index(min(valid))] if valid else None,
        },
        "recent_snapshot": rows[-7:],
        "row_count": len(rows), "error": None,
    }


def _trend_gmv(ctx: OpsContext, gran: str, d1: str, d2: str,
               anchor: dt.date) -> dict[str, Any]:
    rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', txn_date::timestamp) AS period,
               SUM(total_txn_amount)   AS total_gmv,
               SUM(success_txn_amount) AS success_gmv,
               SUM(total_txn_count)    AS attempts
        FROM transaction_trends
        WHERE txn_date BETWEEN :d1 AND :d2
        GROUP BY 1 ORDER BY 1
    """, {"d1": d1, "d2": d2})

    if not rows:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "gmv",
                "data_through": anchor.isoformat(), "trend_data": [], "chart_id": None,
                "row_count": 0, "error": None}

    labels = [_fmt_period(r["period"], gran) for r in rows]
    spec = {
        "chart_type": "bar",
        "title": f"Daily Transaction Volume (GMV) — {_window_label(d1, d2)}",
        "labels": labels,
        "datasets": [
            {
                "label": "Total GMV (₹)",
                "data": [float(r["total_gmv"]) if r["total_gmv"] else 0 for r in rows],
                "color": "#3b82f6",
            },
            {
                "label": "Settled GMV (₹)",
                "data": [float(r["success_gmv"]) if r["success_gmv"] else 0 for r in rows],
                "color": "#10b981",
            },
        ],
        "y_axis_label": "Amount (₹)",
    }
    chart_id = store_chart(spec)
    totals = [r["total_gmv"] for r in rows if r["total_gmv"]]

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "gmv",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "summary": {
            "total_gmv": sum(float(v) for v in totals) if totals else 0,
            "avg_daily_gmv": round(sum(float(v) for v in totals) / len(totals), 2) if totals else 0,
            "peak_day": labels[rows.index(max(rows, key=lambda r: r["total_gmv"] or 0))] if rows else None,
        },
        "recent_snapshot": rows[-7:],
        "row_count": len(rows), "error": None,
    }


def _trend_failure_codes(ctx: OpsContext, gran: str, d1: str, d2: str,
                         anchor: dt.date) -> dict[str, Any]:
    # Step 1: find top-5 failure codes in the window
    top_rows = _rows(ctx.engine, """
        SELECT response_code, COUNT(*) AS total
        FROM pos_transaction_details
        WHERE transaction_date >= :d1
          AND transaction_date < (CAST(:d2 AS date) + 1)
          AND response_code != '00'
          AND response_code IS NOT NULL
        GROUP BY response_code
        ORDER BY total DESC LIMIT 5
    """, {"d1": d1, "d2": d2})

    top_codes = [r["response_code"] for r in top_rows]
    if not top_codes:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "failure_codes",
                "data_through": anchor.isoformat(), "top_codes": [], "chart_id": None,
                "row_count": 0, "error": None}

    # Step 2: daily breakdown for those codes
    placeholders = ", ".join(f":c{i}" for i in range(len(top_codes)))
    code_params: dict[str, Any] = {"d1": d1, "d2": d2}
    code_params.update({f"c{i}": c for i, c in enumerate(top_codes)})

    daily_rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', transaction_date) AS period,
               response_code,
               COUNT(*) AS count
        FROM pos_transaction_details
        WHERE transaction_date >= :d1
          AND transaction_date < (CAST(:d2 AS date) + 1)
          AND response_code IN ({placeholders})
        GROUP BY 1, 2
        ORDER BY 1
    """, code_params)

    # Pivot into chart datasets
    all_periods = sorted(set(r["period"] for r in daily_rows))
    pivot: dict[str, dict[str, int]] = {}
    for r in daily_rows:
        p = r["period"]
        if p not in pivot:
            pivot[p] = {}
        pivot[p][r["response_code"]] = int(r["count"])

    labels = [_fmt_period(p, gran) for p in all_periods]
    datasets = [
        {
            "label": f"Code {code}",
            "data": [pivot.get(p, {}).get(code, 0) for p in all_periods],
            "color": _CHART_COLORS[i % len(_CHART_COLORS)],
        }
        for i, code in enumerate(top_codes)
    ]

    spec = {
        "chart_type": "bar",
        "title": f"Top Failure Codes Trend — {_window_label(d1, d2)}",
        "labels": labels,
        "datasets": datasets,
        "y_axis_label": "Failed Transactions",
        "stacked": True,
    }
    chart_id = store_chart(spec)

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "failure_codes",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "top_codes": [{"code": r["response_code"], "total_failures": r["total"]} for r in top_rows],
        "row_count": len(all_periods), "error": None,
    }


def _trend_pg_latency(ctx: OpsContext, gran: str, d1: str, d2: str,
                      anchor: dt.date, filter_by: str | None) -> dict[str, Any]:
    rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', ts) AS period,
               AVG(avg_latency_ms)::INT   AS avg_ms,
               MAX(p99_latency_ms)        AS p99_ms,
               ROUND(AVG(error_rate_pct)::numeric, 2) AS avg_err_pct
        FROM ops_isg_pg_metrics
        WHERE ts >= :d1
          AND ts < (CAST(:d2 AS date) + 1)
          AND (:flt IS NULL OR bank_id ILIKE :flt OR scheme = :flt)
        GROUP BY 1 ORDER BY 1
    """, {"d1": d1, "d2": d2, "flt": filter_by})

    if not rows:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "pg_latency",
                "data_through": anchor.isoformat(), "trend_data": [], "chart_id": None,
                "row_count": 0, "error": None}

    labels = [_fmt_period(r["period"], gran) for r in rows]
    spec = {
        "chart_type": "line",
        "title": f"ISG PG Latency Trend — {_window_label(d1, d2)}"
                 + (f" ({filter_by})" if filter_by else ""),
        "labels": labels,
        "datasets": [
            {
                "label": "Avg Latency (ms)",
                "data": [int(r["avg_ms"]) if r["avg_ms"] else 0 for r in rows],
                "color": "#3b82f6",
            },
            {
                "label": "P99 Latency (ms)",
                "data": [int(r["p99_ms"]) if r["p99_ms"] else 0 for r in rows],
                "color": "#ef4444",
            },
        ],
        "y_axis_label": "Latency (ms)",
    }
    chart_id = store_chart(spec)
    p99s = [int(r["p99_ms"]) for r in rows if r["p99_ms"]]

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "pg_latency",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "summary": {
            "avg_p99_ms": round(sum(p99s) / len(p99s), 0) if p99s else None,
            "peak_p99_ms": max(p99s) if p99s else None,
            "threshold_ms": 500,
            "periods_above_threshold": sum(1 for v in p99s if v > 500),
        },
        "recent_snapshot": rows[-7:],
        "row_count": len(rows), "error": None,
    }


def _trend_kafka_lag(ctx: OpsContext, gran: str, d1: str, d2: str,
                     anchor: dt.date, filter_by: str | None) -> dict[str, Any]:
    rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', ts) AS period,
               topic, consumer_group,
               AVG(lag_messages)::BIGINT AS avg_lag,
               MAX(lag_messages)          AS peak_lag
        FROM ops_kafka_lag
        WHERE ts >= :d1
          AND ts < (CAST(:d2 AS date) + 1)
          AND (:flt IS NULL OR topic ILIKE :flt OR consumer_group ILIKE :flt)
        GROUP BY 1, 2, 3 ORDER BY 1, 5 DESC
    """, {"d1": d1, "d2": d2, "flt": filter_by})

    if not rows:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "kafka_lag",
                "data_through": anchor.isoformat(), "trend_data": [], "chart_id": None,
                "row_count": 0, "error": None}

    # Unique series (topic, consumer_group), capped at 5
    seen: dict[tuple, None] = {}
    for r in rows:
        seen[(r["topic"], r["consumer_group"])] = None
    series = list(seen.keys())[:5]

    all_periods = sorted(set(r["period"] for r in rows))
    pivot: dict[str, dict[tuple, int]] = {}
    for r in rows:
        p = r["period"]
        key = (r["topic"], r["consumer_group"])
        if p not in pivot:
            pivot[p] = {}
        pivot[p][key] = int(r["peak_lag"])

    labels = [_fmt_period(p, gran) for p in all_periods]
    datasets = []
    for i, (topic, cg) in enumerate(series):
        short = topic.split("-")[0] + "/" + cg.replace("merchant-", "").replace("-svc", "")
        datasets.append({
            "label": short,
            "data": [pivot.get(p, {}).get((topic, cg), 0) for p in all_periods],
            "color": _CHART_COLORS[i % len(_CHART_COLORS)],
            "fill": True,
        })

    spec = {
        "chart_type": "area",
        "title": f"Kafka Consumer Lag — {_window_label(d1, d2)}"
                 + (f" ({filter_by})" if filter_by else ""),
        "labels": labels,
        "datasets": datasets,
        "y_axis_label": "Lag (messages)",
    }
    chart_id = store_chart(spec)
    all_peaks = [int(r["peak_lag"]) for r in rows]

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "kafka_lag",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "summary": {
            "global_peak_lag": max(all_peaks) if all_peaks else 0,
            "series_count": len(series),
            "critical_threshold": 3000,
        },
        "row_count": len(all_periods), "error": None,
    }


def _trend_sms_delivery(ctx: OpsContext, gran: str, d1: str, d2: str,
                        anchor: dt.date, filter_by: str | None) -> dict[str, Any]:
    rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', ts) AS period,
               ROUND(
                   SUM(CASE WHEN status = 'DELIVERED' THEN 1 ELSE 0 END)::numeric /
                   NULLIF(COUNT(*), 0) * 100, 1
               ) AS delivery_rate_pct,
               COUNT(*) AS total_msgs,
               SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END) AS failed_msgs
        FROM ops_sms_delivery
        WHERE ts >= :d1
          AND ts < (CAST(:d2 AS date) + 1)
          AND (:flt IS NULL OR msg_type = :flt)
        GROUP BY 1 ORDER BY 1
    """, {"d1": d1, "d2": d2, "flt": filter_by})

    if not rows:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "sms_delivery",
                "data_through": anchor.isoformat(), "trend_data": [], "chart_id": None,
                "row_count": 0, "error": None}

    labels  = [_fmt_period(r["period"], gran) for r in rows]
    dr_vals = [float(r["delivery_rate_pct"]) if r["delivery_rate_pct"] else 0.0 for r in rows]

    spec = {
        "chart_type": "line",
        "title": f"SMS Delivery Rate — {_window_label(d1, d2)}"
                 + (f" ({filter_by})" if filter_by else ""),
        "labels": labels,
        "datasets": [
            {
                "label": "Delivery Rate %",
                "data": dr_vals,
                "color": "#10b981",
                "fill": True,
            },
        ],
        "y_axis_label": "Delivery Rate (%)",
        "y_min": 0.0,
        "y_max": 100.0,
    }
    chart_id = store_chart(spec)

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "sms_delivery",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "summary": {
            "avg_delivery_rate": round(sum(dr_vals) / len(dr_vals), 1) if dr_vals else None,
            "min_delivery_rate": min(dr_vals) if dr_vals else None,
            "worst_period": labels[dr_vals.index(min(dr_vals))] if dr_vals else None,
        },
        "recent_snapshot": rows[-7:],
        "row_count": len(rows), "error": None,
    }


def _trend_crm_tickets(ctx: OpsContext, gran: str, d1: str, d2: str,
                       anchor: dt.date, filter_by: str | None) -> dict[str, Any]:
    rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', ts) AS period,
               category,
               COUNT(*) AS ticket_count
        FROM ops_crm_tickets
        WHERE ts >= :d1
          AND ts < (CAST(:d2 AS date) + 1)
          AND (:flt IS NULL OR category = :flt)
        GROUP BY 1, 2 ORDER BY 1, 3 DESC
    """, {"d1": d1, "d2": d2, "flt": filter_by})

    if not rows:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "crm_tickets",
                "data_through": anchor.isoformat(), "trend_data": [], "chart_id": None,
                "row_count": 0, "error": None}

    # Pivot by category
    cats: dict[str, None] = {}
    for r in rows:
        cats[r["category"]] = None
    categories = list(cats.keys())[:6]  # top 6 categories max

    all_periods = sorted(set(r["period"] for r in rows))
    pivot: dict[str, dict[str, int]] = {}
    for r in rows:
        p, cat = r["period"], r["category"]
        if p not in pivot:
            pivot[p] = {}
        pivot[p][cat] = int(r["ticket_count"])

    labels = [_fmt_period(p, gran) for p in all_periods]
    datasets = [
        {
            "label": cat,
            "data": [pivot.get(p, {}).get(cat, 0) for p in all_periods],
            "color": _CHART_COLORS[i % len(_CHART_COLORS)],
        }
        for i, cat in enumerate(categories)
    ]

    spec = {
        "chart_type": "bar",
        "title": f"CRM Tickets by Category — {_window_label(d1, d2)}",
        "labels": labels,
        "datasets": datasets,
        "y_axis_label": "Ticket Count",
        "stacked": True,
    }
    chart_id = store_chart(spec)

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "crm_tickets",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "categories": categories,
        "row_count": len(all_periods), "error": None,
    }


def _trend_offline_terminals(ctx: OpsContext, gran: str, d1: str, d2: str,
                              anchor: dt.date) -> dict[str, Any]:
    rows = _rows(ctx.engine, f"""
        SELECT DATE_TRUNC('{gran}', created_date::timestamp) AS period,
               COUNT(DISTINCT terminal_id) AS terminals_affected
        FROM soundbox_disconnectivity_log
        WHERE created_date >= :d1
          AND created_date < (CAST(:d2 AS date) + 1)
        GROUP BY 1 ORDER BY 1
    """, {"d1": d1, "d2": d2})

    if not rows:
        return {"ok": True, "tool": "get_trend_analytics", "metric": "offline_terminals",
                "data_through": anchor.isoformat(), "trend_data": [], "chart_id": None,
                "row_count": 0, "error": None}

    labels = [_fmt_period(r["period"], gran) for r in rows]
    counts = [int(r["terminals_affected"]) for r in rows]

    spec = {
        "chart_type": "bar",
        "title": f"Offline Terminals per {gran.title()} — {_window_label(d1, d2)}",
        "labels": labels,
        "datasets": [{
            "label": "Terminals Offline",
            "data": counts,
            "color": "#ef4444",
        }],
        "y_axis_label": "Terminal Count",
    }
    chart_id = store_chart(spec)

    return {
        "ok": True, "tool": "get_trend_analytics", "metric": "offline_terminals",
        "granularity": gran, "data_through": anchor.isoformat(),
        "chart_id": chart_id,
        "summary": {
            "peak_offline": max(counts) if counts else 0,
            "peak_period": labels[counts.index(max(counts))] if counts else None,
            "total_disconnect_events": sum(counts),
        },
        "row_count": len(rows), "error": None,
    }


# ── main dispatcher ────────────────────────────────────────────────────────────

def get_trend_analytics(
    ctx: OpsContext,
    *,
    metric: str,
    granularity: str = "day",
    date_range: str | dict | None = "last_30d",
    filter_by: str | None = None,
) -> dict[str, Any]:
    """
    Time-series trend analytics — returns bucketed metrics and a chart_id.

    metric      : success_rate | gmv | failure_codes | pg_latency |
                  kafka_lag | sms_delivery | crm_tickets | offline_terminals
    granularity : hour | day | week
    date_range  : last_7d | last_30d | last_60d | last_90d | this_month | last_month
    filter_by   : optional refinement — bank_id or scheme for pg_latency;
                  topic for kafka_lag; msg_type for sms_delivery;
                  category for crm_tickets

    The tool stores the chart spec internally and returns a `chart_id`.
    Include [[CHART:<chart_id>]] in your response to render the chart inline.
    """
    anchor   = _anchor(ctx)
    gran_sql = _GRAN_MAP.get((granularity or "day").lower(), "day")
    d1, d2   = ctx.resolve_dates(date_range)
    key      = (metric or "").strip().lower()

    try:
        if key == "success_rate":
            return _trend_success_rate(ctx, gran_sql, d1, d2, anchor)
        if key == "gmv":
            return _trend_gmv(ctx, gran_sql, d1, d2, anchor)
        if key == "failure_codes":
            return _trend_failure_codes(ctx, gran_sql, d1, d2, anchor)
        if key == "pg_latency":
            return _trend_pg_latency(ctx, gran_sql, d1, d2, anchor, filter_by)
        if key == "kafka_lag":
            return _trend_kafka_lag(ctx, gran_sql, d1, d2, anchor, filter_by)
        if key == "sms_delivery":
            return _trend_sms_delivery(ctx, gran_sql, d1, d2, anchor, filter_by)
        if key == "crm_tickets":
            return _trend_crm_tickets(ctx, gran_sql, d1, d2, anchor, filter_by)
        if key == "offline_terminals":
            return _trend_offline_terminals(ctx, gran_sql, d1, d2, anchor)
        return _err(
            "get_trend_analytics",
            ValueError(
                f"Unknown metric '{metric}'. Valid: success_rate, gmv, failure_codes, "
                "pg_latency, kafka_lag, sms_delivery, crm_tickets, offline_terminals"
            ),
            scope={"metric": metric},
        )
    except Exception as exc:
        return _err("get_trend_analytics", exc,
                    scope={"metric": metric, "granularity": granularity, "date_range": date_range})


# ═══════════════════════════════════════════════════════════════════════════
# SYSTEM TOPOLOGY GRAPH — turns the agent from a reporting tool into a
# system-aware one. Two tools traverse ops_topology_nodes / ops_topology_edges:
#   get_system_topology — the subgraph around a component (deps + dependents)
#   get_blast_radius     — BFS upstream: what breaks if a component fails
# Both chain into ops_ownership_map / ops_runbooks / ops_network_status via the
# node's owner_ref / network_circuit / metrics_table.
# ═══════════════════════════════════════════════════════════════════════════

def _resolve_topo_node(engine, component: str) -> tuple[str | None, list[dict]]:
    """
    Resolve a free-text component name to a node_id.
    Priority: exact node_id → exact http_service → fuzzy ILIKE.
    Returns (node_id_or_None, candidate_rows).
    """
    comp = (component or "").strip()
    if not comp:
        return None, []
    # 1. exact node_id (case-insensitive)
    exact = _rows(engine, """
        SELECT node_id, display_name, layer FROM ops_topology_nodes
        WHERE lower(node_id) = lower(:c)
    """, {"c": comp})
    if exact:
        return exact[0]["node_id"], exact
    # 2. exact http_service
    svc = _rows(engine, """
        SELECT node_id, display_name, layer FROM ops_topology_nodes
        WHERE lower(http_service) = lower(:c)
    """, {"c": comp})
    if len(svc) == 1:
        return svc[0]["node_id"], svc
    # 3. fuzzy across node_id / display_name / http_service / owner_ref / network_circuit
    fuzzy = _rows(engine, """
        SELECT node_id, display_name, layer FROM ops_topology_nodes
        WHERE node_id ILIKE :p OR display_name ILIKE :p
           OR http_service ILIKE :p OR owner_ref ILIKE :p OR network_circuit ILIKE :p
        ORDER BY (lower(node_id) = lower(:c)) DESC, node_id
        LIMIT 8
    """, {"p": f"%{comp}%", "c": comp})
    if len(fuzzy) == 1:
        return fuzzy[0]["node_id"], fuzzy
    return None, fuzzy  # ambiguous or not found → return candidates


def _topo_node_detail(engine, node_id: str) -> dict | None:
    rows = _rows(engine, """
        SELECT node_id, display_name, layer, node_kind, http_service, lb_ports,
               upstream_ports, pod_count, owner_ref, network_circuit,
               metrics_table, criticality, notes
        FROM ops_topology_nodes WHERE node_id = :n
    """, {"n": node_id})
    return rows[0] if rows else None


# ---------------------------------------------------------------------------
# Tool 32 — get_system_topology  (the subgraph around a component)
# ---------------------------------------------------------------------------

def get_system_topology(
    ctx: OpsContext,
    *,
    component: str | None = None,
    direction: str = "both",     # up | down | both
    layer: str | None = None,
    max_hops: int = 2,
) -> dict[str, Any]:
    """
    Explore the system dependency graph — who calls whom, and how failures
    propagate. This is the agent's map of the acquiring platform.

    Modes:
      • component given → returns that node plus its neighbourhood:
          direction='down' = what it DEPENDS ON (its callees)
          direction='up'   = what DEPENDS ON IT (its callers / blast path)
          direction='both' = both, traversed up to max_hops.
        Each edge carries failure_mode, the response code it propagates, the
        blast radius, and the runbook to follow.
      • layer given (e.g. 'service','switch','network','infra') → all nodes in it.
      • neither → a whole-system summary (layer counts + TIER0 critical nodes).

    Component can be a service name ('saleservice','enc','upiservice'), a switch/
    circuit ('ACQ-SWITCH-DR','VISA-MUM-PRIMARY'), infra ('KAFKA','MQTT'),
    a batch job, or a fuzzy term. Each node exposes owner_ref (→ get_ownership),
    network_circuit (→ get_network_status), and metrics_table (where live signal
    for that node lives), so you can pivot from topology straight into live data.
    """
    anchor = _anchor(ctx)
    engine = ctx.engine
    direction = (direction or "both").strip().lower()
    max_hops = max(1, min(int(max_hops or 2), 4))

    try:
        # ── Mode C: whole-system summary ─────────────────────────────────
        if not component and not layer:
            layers = _rows(engine, """
                SELECT layer, count(*) AS nodes
                FROM ops_topology_nodes GROUP BY layer ORDER BY layer
            """, {})
            tier0 = _rows(engine, """
                SELECT node_id, display_name, layer, criticality
                FROM ops_topology_nodes WHERE criticality = 'TIER0'
                ORDER BY layer, node_id
            """, {})
            edge_ct = _rows(engine, "SELECT count(*) AS c FROM ops_topology_edges", {})
            return {
                "ok": True, "tool": "get_system_topology",
                "data_through": anchor.isoformat(),
                "scope": {"mode": "summary"},
                "layer_summary": layers,
                "edge_count": edge_ct[0]["c"] if edge_ct else 0,
                "tier0_critical_nodes": tier0,
                "hint": "Pass component=<node> for a node's dependencies/dependents, "
                        "or layer=<service|switch|network|infra|...> to list a layer.",
                "row_count": len(layers), "error": None,
            }

        # ── Mode B: list a layer ─────────────────────────────────────────
        if layer and not component:
            nodes = _rows(engine, """
                SELECT node_id, display_name, node_kind, criticality,
                       http_service, upstream_ports, owner_ref, metrics_table
                FROM ops_topology_nodes WHERE lower(layer) = lower(:l)
                ORDER BY criticality, node_id
            """, {"l": layer})
            return {
                "ok": True, "tool": "get_system_topology",
                "data_through": anchor.isoformat(),
                "scope": {"mode": "layer", "layer": layer},
                "nodes": nodes, "row_count": len(nodes), "error": None,
            }

        # ── Mode A: neighbourhood of a component ─────────────────────────
        node_id, candidates = _resolve_topo_node(engine, component)
        if not node_id:
            return {
                "ok": True, "tool": "get_system_topology",
                "data_through": anchor.isoformat(),
                "scope": {"mode": "component", "component": component},
                "resolved": None,
                "candidates": candidates,
                "message": (f"'{component}' did not resolve to a single node."
                            if candidates else f"No topology node matches '{component}'."),
                "row_count": 0, "error": None,
            }

        focal = _topo_node_detail(engine, node_id)

        # Load all edges once; build adjacency.
        all_edges = _rows(engine, """
            SELECT caller, callee, protocol, call_type, typical_volume,
                   propagates_code, failure_mode, blast_radius, runbook_ref
            FROM ops_topology_edges
        """, {})
        callees_of: dict[str, list[dict]] = {}   # caller -> edges (its dependencies)
        callers_of: dict[str, list[dict]] = {}   # callee -> edges (its dependents)
        for e in all_edges:
            callees_of.setdefault(e["caller"], []).append(e)
            callers_of.setdefault(e["callee"], []).append(e)

        # Node layers — device/external nodes are impact LEAVES: record them but
        # never expand past them (a card-auth outage at terminals must not relay
        # back out through the TMS firmware-push edge, etc.).
        layer_of = {r["node_id"]: r["layer"] for r in _rows(
            engine, "SELECT node_id, layer FROM ops_topology_nodes", {})}
        _LEAF_LAYERS = {"device", "external"}

        def _bfs(adj: dict[str, list[dict]], key: str, start: str) -> list[dict]:
            """BFS up to max_hops. key='callee' walks down (deps), 'caller' walks up.
            Stops expanding at device/external leaves to avoid false propagation."""
            seen = {start}
            out: list[dict] = []
            frontier = [(start, 0)]
            while frontier:
                node, hop = frontier.pop(0)
                if hop >= max_hops:
                    continue
                for e in adj.get(node, []):
                    nxt = e[key]
                    edge_rec = {**e, "hop": hop + 1}
                    out.append(edge_rec)
                    if nxt not in seen:
                        seen.add(nxt)
                        # Don't expand past device/external leaves (up-walk only:
                        # down-walk naturally bottoms out at networks).
                        if not (key == "caller" and layer_of.get(nxt) in _LEAF_LAYERS):
                            frontier.append((nxt, hop + 1))
            return out

        downstream = _bfs(callees_of, "callee", node_id) if direction in ("down", "both") else []
        upstream   = _bfs(callers_of, "caller", node_id) if direction in ("up", "both") else []

        # Enrich focal node with live ownership pointer (so the agent can pivot).
        owner_hint = None
        if focal and focal.get("owner_ref"):
            owner_hint = (f"Call get_ownership(component_id='{focal['owner_ref']}') "
                          f"for the on-call team and escalation path.")

        return {
            "ok": True, "tool": "get_system_topology",
            "data_through": anchor.isoformat(),
            "scope": {"mode": "component", "component": component,
                      "resolved_node": node_id, "direction": direction, "max_hops": max_hops},
            "node": focal,
            "depends_on": downstream,       # what this node needs (its callees)
            "depended_on_by": upstream,     # what fails if this node fails (its callers)
            "owner_hint": owner_hint,
            "row_count": len(downstream) + len(upstream), "error": None,
        }
    except Exception as exc:
        return _err("get_system_topology", exc,
                    scope={"component": component, "layer": layer, "direction": direction})


# ---------------------------------------------------------------------------
# Tool 33 — get_blast_radius  (what breaks if a component fails)
# ---------------------------------------------------------------------------

def get_blast_radius(
    ctx: OpsContext,
    *,
    component: str,
    max_hops: int = 6,
) -> dict[str, Any]:
    """
    Impact analysis: if <component> degrades or goes down, what is affected?

    Walks the dependency graph UPSTREAM from the component (every node that
    transitively calls it), and returns:
      • impacted_components — ordered by hop distance from the failure point,
        each with the failure_mode that propagates and the runbook to follow.
      • propagated_codes    — the response code(s) terminals would show.
      • physical_impact     — if the blast reaches the device fleet, the actual
        terminal / merchant counts at risk (joined from tid_master / mid_master).
      • who_to_call         — owner teams for the impacted services/infra
        (chained through owner_ref → ops_ownership_map).
      • runbooks            — the distinct runbook IDs across the blast path.

    Use this to answer "what happens if X fails?", to size an incident's blast
    radius, or to turn an RCA root cause into an impact statement + action list.
    """
    anchor = _anchor(ctx)
    engine = ctx.engine
    max_hops = max(1, min(int(max_hops or 5), 6))

    try:
        node_id, candidates = _resolve_topo_node(engine, component)
        if not node_id:
            return {
                "ok": True, "tool": "get_blast_radius",
                "data_through": anchor.isoformat(),
                "scope": {"component": component},
                "resolved": None, "candidates": candidates,
                "message": (f"'{component}' did not resolve to a single node."
                            if candidates else f"No topology node matches '{component}'."),
                "row_count": 0, "error": None,
            }

        focal = _topo_node_detail(engine, node_id)

        # adjacency: callers_of[callee] = edges whose callee is that node
        all_edges = _rows(engine, """
            SELECT caller, callee, protocol, call_type, propagates_code,
                   failure_mode, blast_radius, runbook_ref
            FROM ops_topology_edges
        """, {})
        callers_of: dict[str, list[dict]] = {}
        for e in all_edges:
            callers_of.setdefault(e["callee"], []).append(e)

        # Node metadata — device/external nodes are impact LEAVES: record them but
        # never expand past them (prevents false relay through push/delivery edges
        # like the TMS→terminal firmware edge).
        node_meta = {r["node_id"]: r for r in _rows(
            engine, "SELECT node_id, layer, display_name, criticality, owner_ref, "
                    "path_group FROM ops_topology_nodes", {})}
        layer_of = {nid: r["layer"] for nid, r in node_meta.items()}
        _LEAF_LAYERS = {"device", "external"}

        # Scheme affinity: if the failing node belongs to one scheme (e.g. a VISA
        # circuit), the blast must not cross into sibling schemes when it passes
        # through a shared hub (the switch / MMS gateway). origin_group=None means
        # the failure is in shared infra → it legitimately affects every scheme.
        origin_group = node_meta.get(node_id, {}).get("path_group")

        def _same_scheme(other: str | None) -> bool:
            if origin_group is None or other is None:
                return True            # shared/permeable
            return other == origin_group

        # BFS upstream. Record the FIRST (closest) edge that impacts each node.
        impacted: dict[str, dict] = {}
        codes: set[str] = set()
        runbooks: set[str] = set()
        frontier = [(node_id, 0)]
        seen = {node_id}
        while frontier:
            cur, hop = frontier.pop(0)
            if hop >= max_hops:
                continue
            for e in callers_of.get(cur, []):
                caller = e["caller"]
                nd = node_meta.get(caller, {})
                # Scheme gate: skip siblings of a different card scheme entirely.
                if not _same_scheme(nd.get("path_group")):
                    continue
                if e.get("propagates_code"):
                    codes.add(e["propagates_code"])
                if e.get("runbook_ref"):
                    for rb in str(e["runbook_ref"]).split(","):
                        runbooks.add(rb.strip())
                if caller not in impacted:
                    impacted[caller] = {
                        "component": caller,
                        "display_name": nd.get("display_name"),
                        "layer": nd.get("layer"),
                        "criticality": nd.get("criticality"),
                        "hop": hop + 1,
                        "via_edge": f"{caller} → {cur}",
                        "failure_mode": e.get("failure_mode"),
                        "blast_radius": e.get("blast_radius"),
                        "propagates_code": e.get("propagates_code"),
                        "runbook_ref": e.get("runbook_ref"),
                        "owner_ref": nd.get("owner_ref"),
                    }
                if caller not in seen:
                    seen.add(caller)
                    # Record leaves, but do not expand past them.
                    if layer_of.get(caller) not in _LEAF_LAYERS:
                        frontier.append((caller, hop + 1))

        impacted_list = sorted(impacted.values(), key=lambda x: (x["hop"], x["component"]))

        # ── Direct dependencies: the node's OWN outgoing edges. For a producer
        #    or batch job (no upstream callers), this is where its failure impact
        #    is described — e.g. settlement-batch → "merchant credits delayed". ──
        direct_dependencies = _rows(engine, """
            SELECT callee, protocol, call_type, propagates_code,
                   failure_mode, blast_radius, runbook_ref
            FROM ops_topology_edges WHERE caller = :n
            ORDER BY callee
        """, {"n": node_id})

        # ── Physical impact: does the blast reach the device fleet? ──────
        reached = set(impacted) | {node_id}
        physical: dict[str, Any] = {}
        if "POS-FLEET" in reached or "SOUNDBOX-FLEET" in reached:
            counts = _rows(engine, """
                SELECT (SELECT count(*) FROM tid_master)  AS terminals,
                       (SELECT count(DISTINCT merchant_id) FROM mid_master) AS merchants
            """, {})
            if counts:
                if origin_group:
                    # Scheme-specific failure: the fleet count is an UPPER bound —
                    # only terminals actually processing this scheme are affected.
                    physical = {
                        "scope": f"{origin_group} transactions across the fleet",
                        "terminals_upper_bound": counts[0]["terminals"],
                        "merchants_upper_bound": counts[0]["merchants"],
                        "note": (f"Only the {origin_group} share of traffic is affected — "
                                 f"not all {counts[0]['terminals']} terminals. Use "
                                 f"get_trend_analytics(metric='success_rate') to size the "
                                 f"actual {origin_group} decline."),
                    }
                else:
                    physical = {
                        "scope": "fleet-wide",
                        "terminals_at_risk": counts[0]["terminals"],
                        "merchants_at_risk": counts[0]["merchants"],
                        "note": "Blast reaches the device fleet via shared infrastructure — "
                                "impact is fleet-wide.",
                    }

        # ── Who to call: owner teams for impacted services/infra ─────────
        owner_refs = [i["owner_ref"] for i in impacted_list if i.get("owner_ref")]
        if focal and focal.get("owner_ref"):
            owner_refs.insert(0, focal["owner_ref"])
        who_to_call = []
        if owner_refs:
            seen_or = []
            for r in owner_refs:
                if r not in seen_or:
                    seen_or.append(r)
            who_to_call = _rows(engine, """
                SELECT component_id, team_name, oncall_contact,
                       escalation_l1, sla_tier, runbook_ids
                FROM ops_ownership_map
                WHERE component_id = ANY(:ids)
            """, {"ids": seen_or})

        # ── Runbook detail (titles) for the blast path ───────────────────
        runbook_detail = []
        rb_clean = sorted(r for r in runbooks if r)
        if rb_clean:
            runbook_detail = _rows(engine, """
                SELECT runbook_id, title, owner_team
                FROM ops_runbooks WHERE runbook_id = ANY(:ids)
                ORDER BY runbook_id
            """, {"ids": rb_clean})

        return {
            "ok": True, "tool": "get_blast_radius",
            "data_through": anchor.isoformat(),
            "scope": {"component": component, "resolved_node": node_id,
                      "criticality": focal.get("criticality") if focal else None},
            "failed_component": focal,
            "scheme_scope": origin_group or "ALL (shared infrastructure)",
            "impacted_components": impacted_list,
            "impact_count": len(impacted_list),
            "direct_dependencies": direct_dependencies,
            "propagated_codes": sorted(codes),
            "physical_impact": physical,
            "who_to_call": who_to_call,
            "runbooks": runbook_detail,
            "row_count": len(impacted_list), "error": None,
        }
    except Exception as exc:
        return _err("get_blast_radius", exc, scope={"component": component})


# ═══════════════════════════════════════════════════════════════════════════
# NGINX / API-GATEWAY METRICS — per-endpoint latency & error rates parsed from
# the nginx access log into ops_nginx_metrics (see Seed_scripts/nginx_ingest.py).
# This is the HTTP-layer signal the outcome tables don't carry: it lets the
# agent answer "is saleservice slow at the switch or the PG?" with real p99s,
# and is what the LB topology nodes point at via metrics_table.
# Raw notable nginx events (5xx/499/slow/WAF) live in ops_logs (source='nginx')
# and are queryable through search_logs.
# ═══════════════════════════════════════════════════════════════════════════

# ---------------------------------------------------------------------------
# Tool 34 — get_api_metrics  (nginx per-endpoint latency + error rates)
# ---------------------------------------------------------------------------

def get_api_metrics(
    ctx: OpsContext,
    *,
    service: str | None = None,
    endpoint: str | None = None,
    min_error_rate: float | None = None,
    sort_by: str = "p99",          # p99 | error_rate | req_count
    date_range: str | dict | None = "last_7d",
    limit: int = 25,
) -> dict[str, Any]:
    """
    HTTP-layer health from the nginx API gateway: per-endpoint request volume,
    error rate (4xx/5xx/499), and latency percentiles (p50/p95/p99) — broken
    down by upstream pod port.

    This is the request-level truth the outcome tables lack. Use it to:
      • Localise a slowdown: "is saleservice slow?" → p99 by endpoint + upstream.
      • Tell apart layers: a high p99 at the saleservice upstream BEFORE the
        switch/PG shows latency originating in the service, not the network.
      • Find the worst offenders: sort_by='error_rate' or 'p99'.
      • Spot upstream outages: a 5xx spike on one upstream_port = one bad pod.

    Filter by service ('saleservice','upiservice','TMS','erpservice','reportservice'…)
    or a specific endpoint path. Pair with get_system_topology to see what the
    failing endpoint's service depends on, and with search_logs(source='nginx')
    for the raw 5xx/499 lines behind the numbers.
    """
    anchor = _anchor(ctx)
    d1, d2 = ctx.resolve_dates(date_range)
    limit = max(1, min(int(limit or 25), 200))

    conditions = ["bucket_hour >= :d1", "bucket_hour < (CAST(:d2 AS date) + 1)"]
    params: dict[str, Any] = {"d1": d1, "d2": d2, "limit": limit}
    if service:
        conditions.append("lower(service) = lower(:svc)")
        params["svc"] = service.strip()
    if endpoint:
        conditions.append("endpoint ILIKE :ep")
        params["ep"] = f"%{endpoint.strip()}%"

    sort_col = {
        "p99": "p99_ms", "p95": "p95_ms", "latency": "p99_ms",
        "error_rate": "error_rate_pct", "errors": "error_rate_pct",
        "req_count": "req_count", "volume": "req_count",
    }.get((sort_by or "p99").strip().lower(), "p99_ms")

    having = ""
    if min_error_rate is not None:
        having = "HAVING (100.0 * SUM(c4xx+c5xx+c499) / NULLIF(SUM(req_count),0)) >= :minerr"
        params["minerr"] = float(min_error_rate)

    where = "WHERE " + " AND ".join(conditions)
    try:
        # Per-endpoint rollup across the window (collapses hourly buckets).
        rows = _rows(ctx.engine, f"""
            SELECT service, endpoint, upstream_port,
                   SUM(req_count)                              AS req_count,
                   SUM(c2xx) AS c2xx, SUM(c4xx) AS c4xx,
                   SUM(c5xx) AS c5xx, SUM(c499) AS c499,
                   ROUND(100.0 * SUM(c4xx+c5xx+c499)
                         / NULLIF(SUM(req_count),0), 3)        AS error_rate_pct,
                   ROUND(MAX(p95_ms), 1)                       AS p95_ms_peak,
                   ROUND(MAX(p99_ms), 1)                       AS p99_ms_peak,
                   ROUND(MAX(max_ms), 1)                       AS max_ms,
                   ROUND(AVG(avg_upstream_ms), 1)              AS avg_upstream_ms
            FROM ops_nginx_metrics
            {where}
            GROUP BY service, endpoint, upstream_port
            {having}
            ORDER BY {('SUM(req_count)' if sort_col=='req_count' else 'MAX('+sort_col+')')} DESC
            LIMIT :limit
        """, params)

        # Service-level summary (one row per service).
        summary = _rows(ctx.engine, f"""
            SELECT service,
                   SUM(req_count)                              AS req_count,
                   ROUND(100.0 * SUM(c5xx) / NULLIF(SUM(req_count),0), 3) AS pct_5xx,
                   ROUND(100.0 * SUM(c499) / NULLIF(SUM(req_count),0), 3) AS pct_499,
                   ROUND(MAX(p99_ms), 1)                       AS p99_ms_peak
            FROM ops_nginx_metrics
            {where}
            GROUP BY service
            ORDER BY SUM(req_count) DESC
        """, params)
    except Exception as exc:
        return _err("get_api_metrics", exc,
                    scope={"service": service, "endpoint": endpoint,
                           "from_date": d1, "to_date": d2})

    return {
        "ok": True,
        "tool": "get_api_metrics",
        "data_through": anchor.isoformat(),
        "scope": {"service": service, "endpoint": endpoint, "sort_by": sort_by,
                  "from_date": d1, "to_date": d2},
        "endpoints": rows,
        "service_summary": summary,
        "note": "Latency is in ms; p95/p99 are the PEAK hourly percentile in the window. "
                "error_rate_pct = (4xx+5xx+499)/total. Raw error lines: "
                "search_logs(source='nginx', level='ERROR').",
        "row_count": len(rows),
        "error": None,
    }


# ═══════════════════════════════════════════════════════════════════════════
# AUTONOMOUS CORRELATION ENGINE — investigate()
# One deterministic tool that self-drives a multi-source RCA: it resolves the
# symptom, pulls the primary signal, fans out across the ops sources IN THE SAME
# WINDOW (composing the existing tools, not re-querying), enriches with region,
# and applies correlation heuristics (temporal burst, region-uniformity test,
# reason dominance, topology overlay, change proximity) to return RANKED
# hypotheses with evidence, ruled-out causes, secondary signals, and the
# runbook + on-call. The LLM calls this once and narrates the result instead of
# hand-chaining 8 lookups.
# ═══════════════════════════════════════════════════════════════════════════

# Live disconnect-reason vocabularies (from soundbox_disconnectivity_log).
_BROKER_REASONS  = {"MQTT_BROKER_TIMEOUT", "Broker handshake failed", "keepalive_timeout",
                    "kicked", "tcp_closed", "discarded", "internal_error"}
_CARRIER_REASONS = {"NETWORK_CARRIER_OUTAGE", "Cellular network fluctuation",
                    "Network Dropped by Operator", "Network timeout", "SIM registration delay"}
_DEVICE_REASONS  = {"DEVICE_HEARTBEAT_MISSED", "POWER_LOSS", "Power save reboot",
                    "Outdated version", "Power save reboot"}
_ANOMALOUS_DISCONNECT = _BROKER_REASONS | _CARRIER_REASONS | {"DEVICE_HEARTBEAT_MISSED"}

# Response-code → implicated infra component (None = issuer/customer-side, no infra).
_CODE_COMPONENT = {
    "91": ("ACQ-SWITCH-DR", "issuer/switch inoperative — timeout"),
    "96": ("ACQ-SWITCH-DR", "system malfunction"),
    "92": ("ACQ-SWITCH-DR", "routing — cannot route to issuer"),
    "05": ("ISG-MMS-GATEWAY", "do-not-honour (also check OTP/SMS gateway)"),
}


def _reason_component(reason: str) -> str | None:
    if reason in _BROKER_REASONS:  return "MQTT-BROKER-PRIMARY"
    if reason in _DEVICE_REASONS:  return "SOUNDBOX-FLEET"
    if reason in _CARRIER_REASONS: return None     # external carrier — not our infra
    return "MQTT-BROKER-PRIMARY"


def _peak_day(engine, domain: str, anchor: dt.date) -> dt.date:
    """Auto-detect the densest event day for a domain when no time is given."""
    try:
        if domain == "connectivity":
            r = _rows(engine, """
                SELECT created_date::date AS d, count(*) AS c
                FROM soundbox_disconnectivity_log
                WHERE reason = ANY(:rs)
                GROUP BY 1 ORDER BY c DESC LIMIT 1""", {"rs": list(_ANOMALOUS_DISCONNECT)})
        elif domain == "auth_decline":
            r = _rows(engine, """
                SELECT txn_date AS d, SUM(failed_txn_count) AS c
                FROM transaction_trends GROUP BY 1 ORDER BY c DESC LIMIT 1""", {})
        else:
            return anchor
        if r and r[0].get("d"):
            return dt.date.fromisoformat(str(r[0]["d"])[:10])
    except Exception:
        pass
    return anchor


def _resolve_domain(engine, focus: str) -> tuple[str, str | None]:
    """Map a free-text focus to (domain, topology_component_or_None)."""
    f = (focus or "").strip()
    fl = f.lower()
    node_id, _ = _resolve_topo_node(engine, f)
    fU = f.upper()
    if (any(k in fl for k in ("mqtt", "soundbox", "disconnect", "offline", "broker", "connectivity"))
            or fU in {r.upper() for r in _ANOMALOUS_DISCONNECT}
            or node_id in ("MQTT-BROKER-PRIMARY", "SOUNDBOX-FLEET")):
        return "connectivity", node_id
    if (re.search(r"\bcode\s*0?\d{2}\b", fl) or re.search(r"\b(91|96|92|05|51|54|55|57|61|62|65)\b", fl)
            or any(k in fl for k in ("decline", "response code", "auth fail", "issuer", "failure spike"))):
        return "auth_decline", node_id
    if any(k in fl for k in ("ghost", "debit_no_credit", "debit no credit", "callback", "not received", "payment not")):
        return "notification", node_id or "KAFKA"
    if any(k in fl for k in ("settlement", "recon", "payout", "credit delay", "unsettled")):
        return "settlement", node_id or "DAILY_SETTLEMENT_BATCH"
    if any(k in fl for k in ("otp", "sms")):
        return "otp", node_id or "SMS-GATEWAY"
    return "generic", node_id


def _circuit_health_in_window(ctx: OpsContext, win: dict) -> dict:
    """
    Derive acquirer circuit health for a specific investigation window from
    ops_switch_events — NOT the static ops_network_status snapshot.

    A circuit counts as degraded in the window if it has an unresolved
    CIRCUIT_DEGRADED / CIRCUIT_BREAKER_OPEN / CIRCUIT_DOWN / ROUTING_FAILURE
    event (resolved_at IS NULL) that fired during [d1, d2].  Any day with no
    such events returns an all-clear — preventing stale April/June snapshot
    rows from poisoning unrelated fault-day investigations.
    """
    d1, d2 = ctx.resolve_dates(win)
    try:
        # Latest degradation event per circuit in the window (DISTINCT ON orders by
        # circuit, event_time DESC — so we get the most recent per circuit).
        rows = _rows(ctx.engine, """
            SELECT DISTINCT ON (circuit)
                   circuit, event_type, severity,
                   event_time::text AS since,
                   resolved_at::text AS resolved_at
            FROM   ops_switch_events
            WHERE  event_time >= :d1
              AND  event_time < (CAST(:d2 AS date) + INTERVAL '1 day')
              AND  event_type IN (
                       'CIRCUIT_DEGRADED', 'CIRCUIT_BREAKER_OPEN',
                       'CIRCUIT_DOWN',     'ROUTING_FAILURE'
                   )
            ORDER  BY circuit, event_time DESC
        """, {"d1": d1, "d2": d2})
        # Only circuits whose most recent degradation event is still unresolved
        degraded = [r for r in rows if r.get("resolved_at") is None]
        return {"degraded_circuits": degraded, "all_circuit_events": rows}
    except Exception as exc:
        logger.warning("_circuit_health_in_window failed: %s", exc)
        return {"degraded_circuits": [], "all_circuit_events": []}


def _fanout_signals(ctx: OpsContext, win: dict) -> list[dict]:
    """Compose the existing ops tools over a window; tag each 'hot' with a finding."""
    sig: list[dict] = []

    def add(source, hot, finding):
        sig.append({"source": source, "hot": bool(hot), "finding": finding})

    # network circuits — time-bounded: derived from switch events in this window,
    # NOT the static ops_network_status snapshot (which reflects current state and
    # would otherwise poison historical investigations with stale degradation rows).
    try:
        ch = _circuit_health_in_window(ctx, win)
        deg = ch.get("degraded_circuits", [])
        add("network_status", bool(deg),
            (f"{len(deg)} circuit(s) degraded in window: " +
             ", ".join(f"{c['circuit']}({c['event_type']})" for c in deg[:3]))
            if deg else "all circuits UP in this window (no unresolved degradation events)")
    except Exception as exc:
        add("network_status", False, f"n/a ({exc})")

    try:
        sw = get_switch_events(ctx, date_range=win)
        ev = sw.get("events", [])
        hot = sw.get("active_event_count", 0) > 0 or any(e.get("severity") in ("HIGH", "CRITICAL") for e in ev)
        add("switch_events", hot, (f"{len(ev)} switch events; e.g. {ev[0]['event_type']} on {ev[0].get('circuit')}" ) if ev else "no switch events")
    except Exception as exc:
        add("switch_events", False, f"n/a ({exc})")

    try:
        kl = get_kafka_lag(ctx, date_range=win)
        hot = kl.get("critical_count", 0) > 0 or (kl.get("total_lag_messages", 0) or 0) > 1000
        add("kafka_lag", hot, f"{kl.get('critical_count',0)} critical topics, {kl.get('total_lag_messages',0)} lag msgs")
    except Exception as exc:
        add("kafka_lag", False, f"n/a ({exc})")

    try:
        mq = get_mqtt_delivery_stats(ctx, date_range=win)
        hot = (mq.get("failed_count", 0) or 0) > 0 or (mq.get("delivery_rate_pct") or 100) < 98
        add("mqtt_delivery", hot, f"delivery {mq.get('delivery_rate_pct','?')}%, {mq.get('failed_count',0)} failed of {mq.get('total_count',0)}")
    except Exception as exc:
        add("mqtt_delivery", False, f"n/a ({exc})")

    try:
        db = get_db_health(ctx, date_range=win)
        inst = db.get("latest_per_instance", [])
        hotinst = [i for i in inst if (i.get("utilization_pct") or 0) > 90 or str(i.get("status","")).upper() not in ("OK","HEALTHY","UP","")]
        add("db_health", db.get("critical_count", 0) > 0 or hotinst,
            (f"{len(hotinst)} instance(s) stressed: " + ", ".join(f"{i['db_type']}({i.get('utilization_pct')}%)" for i in hotinst[:3])) if hotinst else "datastores healthy")
    except Exception as exc:
        add("db_health", False, f"n/a ({exc})")

    try:
        pg = get_isg_pg_metrics(ctx, date_range=win)
        add("isg_pg_metrics", pg.get("degraded_count", 0) > 0,
            f"{pg.get('degraded_count',0)} degraded PG endpoint(s)")
    except Exception as exc:
        add("isg_pg_metrics", False, f"n/a ({exc})")

    try:
        dep = get_deployments(ctx, date_range=win)
        d = dep.get("deployments", [])
        add("deployments", len(d) > 0, (f"{len(d)} deploy(s) in window; e.g. {d[0].get('deploy_type')} {d[0].get('component')} → {d[0].get('version_to')}") if d else "no deploys")
    except Exception as exc:
        add("deployments", False, f"n/a ({exc})")

    try:
        tm = get_tms_events(ctx, date_range=win)
        t = tm.get("events", [])
        add("tms_events", len(t) > 0, (f"{len(t)} TMS push(es); e.g. {t[0].get('event_type')}") if t else "no TMS pushes")
    except Exception as exc:
        add("tms_events", False, f"n/a ({exc})")

    try:
        inc = get_incidents(ctx, date_range=win)
        ic = inc.get("incidents", [])
        add("incidents", len(ic) > 0, (f"{inc.get('open_count',0)} open; e.g. {ic[0].get('ticket_id')} {ic[0].get('title','')[:50]}") if ic else "no incidents")
    except Exception as exc:
        add("incidents", False, f"n/a ({exc})")

    try:
        al = get_alerts(ctx, date_range=win)
        add("alerts", al.get("critical_count", 0) > 0 or al.get("sla_breach_count", 0) > 0,
            f"{al.get('critical_count',0)} critical, {al.get('sla_breach_count',0)} SLA breaches")
    except Exception as exc:
        add("alerts", False, f"n/a ({exc})")

    return sig


# ---------------------------------------------------------------------------
# Tool 35 — investigate  (autonomous multi-source correlation engine)
# ---------------------------------------------------------------------------

def investigate(
    ctx: OpsContext,
    *,
    focus: str,
    when: str | None = None,
    window_days: int = 2,
) -> dict[str, Any]:
    """
    Autonomous root-cause investigation. Give it a symptom and it self-drives the
    whole correlation: pulls the primary signal, fans out across every ops source
    in the same window, enriches with region, and returns RANKED hypotheses with
    evidence, ruled-out causes, secondary signals, and the runbook + on-call.

    focus  — what's wrong, in plain words: a disconnect symptom ('MQTT timeouts',
             'soundboxes offline'), a decline code ('code 91', 'auth failures'),
             a component ('MQTT-BROKER-PRIMARY', 'ACQ-SWITCH-DR'), 'ghost payments',
             'settlement delay', or 'OTP not received'.
    when   — optional date (YYYY-MM-DD) to centre on. If omitted, the engine
             auto-detects the densest event day for that symptom.

    Returns a structured correlation report. Call this ONCE for any cluster/spike
    instead of hand-chaining lookups, then narrate the ranked diagnosis.
    """
    anchor = _anchor(ctx)
    engine = ctx.engine
    try:
        domain, comp_hint = _resolve_domain(engine, focus)

        # Resolve the day + window.
        if when:
            try:
                day = dt.date.fromisoformat(str(when)[:10])
            except ValueError:
                day = _peak_day(engine, domain, anchor)
        else:
            day = _peak_day(engine, domain, anchor)
        win = {"start": (day - dt.timedelta(days=max(0, window_days - 1))).isoformat(),
               "end": day.isoformat()}

        # Generic focus (e.g. "fleet outage", "what's wrong") → auto-detect the
        # dominant symptom on the resolved day so we still pin a domain + component
        # instead of returning "inconclusive".
        if domain == "generic":
            dc = _rows(engine, "SELECT count(*) AS c FROM soundbox_disconnectivity_log "
                       "WHERE created_date::date = :d AND reason = ANY(:rs)",
                       {"d": day.isoformat(), "rs": list(_ANOMALOUS_DISCONNECT)})
            if dc and dc[0]["c"] >= 100:
                domain = "connectivity"

        primary: dict[str, Any] = {}
        region_dist: list[dict] = []
        region_verdict: dict[str, Any] = {"verdict": "n/a"}
        lead_component = comp_hint
        secondary: list[dict] = []
        ruled_out: list[dict] = []
        entity_count = 0
        burst_window = None

        # ── PRIMARY SIGNAL ───────────────────────────────────────────────
        if domain == "connectivity":
            hist = _rows(engine, """
                SELECT reason, count(*) AS c, count(distinct terminal_id) AS terms,
                       min(created_date)::text AS mn, max(created_date)::text AS mx
                FROM soundbox_disconnectivity_log
                WHERE created_date::date = :day AND reason IS NOT NULL AND reason <> 'normal'
                GROUP BY reason ORDER BY c DESC""", {"day": day.isoformat()})
            total = sum(r["c"] for r in hist) or 1
            lead_reason = hist[0]["reason"] if hist else None
            lead_component = _reason_component(lead_reason) if lead_reason else comp_hint
            if hist:
                burst_window = {"from": hist[0]["mn"], "to": hist[0]["mx"]}
            primary = {
                "kind": "soundbox disconnects",
                "total_events": total,
                "histogram": [{"label": r["reason"], "count": r["c"],
                               "pct": round(100.0 * r["c"] / total, 1), "terminals": r["terms"]} for r in hist],
                "lead_reason": lead_reason,
            }
            # region distribution for the lead reason's terminals
            if lead_reason:
                region_dist = _rows(engine, """
                    SELECT COALESCE(t.state_name, 'Unknown') AS region,
                           count(distinct d.terminal_id) AS terminals
                    FROM soundbox_disconnectivity_log d
                    LEFT JOIN tid_master t ON t.terminal_id = d.terminal_id
                    WHERE d.created_date::date = :day AND d.reason = :lr
                    GROUP BY 1 ORDER BY terminals DESC""", {"day": day.isoformat(), "lr": lead_reason})
                entity_count = sum(r["terminals"] for r in region_dist)
            # secondary + ruled-out from the histogram
            for r in hist[1:]:
                if r["c"] / total >= 0.10:
                    secondary.append({"signal": r["reason"], "share_pct": round(100.0 * r["c"] / total, 1),
                                      "note": "co-occurring, secondary to the dominant signal"})
            if lead_reason in _BROKER_REASONS:
                dev = sum(r["c"] for r in hist if r["reason"] in _DEVICE_REASONS) / total
                if dev < 0.30:
                    ruled_out.append({"cause": "Device-side (power loss / heartbeat)",
                                      "why": f"only {round(dev*100)}% of events are device-side"})

        elif domain == "auth_decline":
            fb = get_fleet_failure_breakdown(ctx, date_range=win)
            codes = fb.get("codes", [])
            m = re.search(r"\b(91|96|92|05|51|54|55|57|61|62|65)\b", focus or "")
            lead_code = m.group(1) if m else (codes[0]["response_code"] if codes else None)
            lead_component = (_CODE_COMPONENT.get(lead_code, (comp_hint, ""))[0]) if lead_code else comp_hint
            lead_row = next((c for c in codes if c["response_code"] == lead_code), codes[0] if codes else None)
            entity_count = (lead_row.get("terminals_affected") or 0) if lead_row else 0
            primary = {
                "kind": "transaction declines",
                "total_failures": fb.get("total_failures_shown"),
                "lead_code": lead_code,
                "histogram": [{"label": c["response_code"], "desc": c.get("description"),
                               "count": c["failures"], "terminals": c.get("terminals_affected"),
                               "merchants": c.get("merchants_affected"), "spread": c.get("spread")} for c in codes[:8]],
            }
            for c in codes:
                if c["response_code"] != lead_code and c["response_code"] in _CODE_COMPONENT:
                    secondary.append({"signal": f"code {c['response_code']} ({c.get('description')})",
                                      "share_pct": None, "note": "co-occurring decline code"})
            region_verdict = {"verdict": "n/a", "note": "decline symptom — sized by blast radius, not region."}

        else:  # notification / settlement / otp / generic
            inc = get_incidents(ctx, date_range=win)
            al = get_alerts(ctx, date_range=win)
            primary = {
                "kind": f"{domain} signal",
                "open_incidents": inc.get("open_count", 0),
                "incidents": [{"ticket_id": i["ticket_id"], "title": i.get("title"), "status": i.get("status")}
                              for i in inc.get("incidents", [])[:5]],
                "active_alerts": al.get("critical_count", 0),
            }
            region_verdict = {"verdict": "n/a"}

        # ── REGION-UNIFORMITY TEST (connectivity only, guarded for small N) ──
        if domain == "connectivity" and region_dist:
            real = [r for r in region_dist if r["region"] != "Unknown"]
            nreg = len(real)
            if entity_count < 8 or nreg < 3:
                region_verdict = {"verdict": "insufficient",
                                  "note": f"Too few ({entity_count} terminals across {nreg} region(s)) to localize by region."}
            else:
                top = max(real, key=lambda r: r["terminals"])
                top_pct = top["terminals"] / entity_count
                if top_pct < 0.35:
                    region_verdict = {"verdict": "uniform", "top_region": top["region"],
                                      "top_pct": round(top_pct * 100, 1),
                                      "note": f"Spread uniformly across {nreg} regions (largest {top['region']} "
                                              f"{round(top_pct*100)}%) → shared infrastructure, NOT regional."}
                    ruled_out.append({"cause": "Regional / local network outage",
                                      "why": "affected terminals are spread uniformly across regions"})
                elif top_pct > 0.60:
                    region_verdict = {"verdict": "regional", "top_region": top["region"],
                                      "top_pct": round(top_pct * 100, 1),
                                      "note": f"Concentrated in {top['region']} ({round(top_pct*100)}%) → regional cause."}
                else:
                    region_verdict = {"verdict": "mixed", "top_region": top["region"],
                                      "top_pct": round(top_pct * 100, 1), "note": "Mixed regional spread."}
            region_dist = [{"region": r["region"], "terminals": r["terminals"],
                            "pct": round(100.0 * r["terminals"] / (entity_count or 1), 1)} for r in region_dist]

        # ── FAN-OUT across all ops sources in the window ─────────────────
        signals = _fanout_signals(ctx, win)
        hot_sources = [s["source"] for s in signals if s["hot"]]

        # ── LIKELY TRIGGER: a deploy / config / cert change in the window is the
        #    prime suspect for "what triggered this". Surface it explicitly. ──
        likely_trigger = None
        for s in signals:
            if s["source"] in ("deployments", "tms_events") and s["hot"]:
                likely_trigger = {"source": s["source"], "detail": s["finding"]}
                break

        # ── TOPOLOGY OVERLAY + ACTION (from the lead component) ──────────
        topology: dict[str, Any] = {}
        action: dict[str, Any] = {}
        support: list[str] = []
        if lead_component:
            try:
                br = get_blast_radius(ctx, component=lead_component)
                deps = get_system_topology(ctx, component=lead_component, direction="down", max_hops=1).get("depends_on", [])
                topology = {
                    "component": lead_component,
                    "depends_on": [d["callee"] for d in deps],
                    "impacted_sample": [i["component"] for i in br.get("impacted_components", [])[:6]],
                }
                # Action comes from the lead component's OWN owner + runbook — NOT
                # the full blast aggregate (which sweeps in unrelated downstream teams).
                node = _topo_node_detail(engine, lead_component)
                if node and node.get("owner_ref"):
                    own = get_ownership(ctx, component_id=node["owner_ref"])
                    owners = own.get("owners", [])
                    action["who_to_call"] = owners[:1]
                    rbids = sorted({x.strip() for o in owners
                                    for x in str(o.get("runbook_ids") or "").split(",") if x.strip()})
                    if rbids:
                        action["runbooks"] = _rows(engine,
                            "SELECT runbook_id, title FROM ops_runbooks WHERE runbook_id = ANY(:i) ORDER BY runbook_id",
                            {"i": rbids})
                # corroboration: any dependency of the lead component that is hot
                dep_set = set(topology["depends_on"]) | {lead_component}
                for s in signals:
                    src_map = {"mqtt_delivery": "MQTT-BROKER-PRIMARY", "kafka_lag": "KAFKA",
                               "db_health": "REDIS", "isg_pg_metrics": "ISG-MMS-GATEWAY",
                               "switch_events": "ACQ-SWITCH-DR", "network_status": "ACQ-SWITCH-DR"}
                    if s["hot"] and src_map.get(s["source"]) in dep_set:
                        support.append(s["source"])
            except Exception:
                pass

        # Runbook fallback by symptom code/reason if component ownership didn't supply one.
        if not action.get("runbooks"):
            try:
                if domain == "auth_decline" and primary.get("lead_code"):
                    rbq = get_runbook(ctx, response_code=primary["lead_code"])
                elif lead_component:
                    rbq = get_runbook(ctx, component=lead_component)
                else:
                    rbq = None
                if rbq and rbq.get("runbooks"):
                    action["runbooks"] = [{"runbook_id": r["runbook_id"], "title": r["title"]}
                                          for r in rbq["runbooks"][:2]]
            except Exception:
                pass

        if region_verdict.get("verdict") == "uniform":
            support.append("uniform-region-spread")

        # ── CONFIDENCE + HYPOTHESES ──────────────────────────────────────
        conf = "high" if len(set(support)) >= 2 else ("medium" if support else "low")
        evidence: list[str] = []
        if likely_trigger:
            evidence.append(f"LIKELY TRIGGER → {likely_trigger['source']}: {likely_trigger['detail']}")
        if domain == "connectivity" and primary.get("histogram"):
            h0 = primary["histogram"][0]
            evidence.append(f"{h0['label']}: {h0['count']} events ({h0['pct']}%) across {h0.get('terminals')} terminals")
        if domain == "auth_decline" and primary.get("lead_code"):
            evidence.append(f"dominant decline code {primary['lead_code']}")
        if region_verdict.get("note"):
            evidence.append(region_verdict["note"])
        for s in signals:
            if s["hot"]:
                evidence.append(f"{s['source']}: {s['finding']}")

        if lead_component:
            if domain == "connectivity" and primary.get("lead_reason"):
                root = f"{lead_component} — {primary['lead_reason']}"
            elif domain == "auth_decline" and primary.get("lead_code"):
                root = f"{lead_component} — decline code {primary['lead_code']}"
            else:
                root = f"{lead_component} — {domain.replace('_', ' ')} pipeline"
        else:
            root = "Inconclusive — no single infra component implicated"
        hypotheses = [{"rank": 1, "root_cause": root, "component": lead_component,
                       "confidence": conf, "evidence": evidence[:8]}]
        for i, sec in enumerate(secondary[:2]):
            hypotheses.append({"rank": 2 + i, "root_cause": f"Secondary: {sec['signal']}",
                               "component": None, "confidence": "secondary",
                               "evidence": [f"share {sec.get('share_pct')}%" if sec.get("share_pct") else sec.get("note", "")]})

        return {
            "ok": True, "tool": "investigate", "data_through": anchor.isoformat(),
            "focus": {"raw": focus, "domain": domain, "lead_component": lead_component,
                      "resolved_day": day.isoformat(), "window": win,
                      "entity_count": entity_count, "burst_window": burst_window},
            "primary_signal": primary,
            "likely_trigger": likely_trigger,
            "region_distribution": region_dist,
            "region_verdict": region_verdict,
            "correlated_signals": signals,
            "hot_sources": hot_sources,
            "topology": topology,
            "hypotheses": hypotheses,
            "ruled_out": ruled_out,
            "secondary_signals": secondary,
            "recommended_action": action,
            "row_count": len(hypotheses), "error": None,
        }
    except Exception as exc:
        return _err("investigate", exc, scope={"focus": focus, "when": when})
