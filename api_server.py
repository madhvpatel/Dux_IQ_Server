"""
api_server.py — FastAPI bridging Dux_IQ_Layered logic for the Expo React Native app.
"""
import datetime as dt
import json
import logging
import os
import re
import uuid
from functools import lru_cache
from typing import Any, Dict, List, Optional
from pydantic import BaseModel
from fastapi import FastAPI, UploadFile, Form, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse, HTMLResponse
from sqlalchemy import create_engine, text

from config import get_database_url
from tool_layer import (
    ToolContext,
    get_merchant_profile,
    get_settlement_summary,
    list_settlements,
    get_terminal_list,
    list_transactions,
    get_cashflow_forecast,
    get_reconciliation_report,
    _run_metric
)
from agent_app import run_agent, run_agent_stream, AgentLogger, load_merchants, GROQ_API_KEY, GROQ_MODEL
from ops_agent import run_ops_agent, run_ops_agent_stream
from ops_tool_layer import OpsContext, get_fleet_overview, get_data_anchor, get_chart
from ops_vision import extract_terminal_error, compose_diagnosis_question
from insights_engine import generate_insights, InsightCard
from kb_rag import KnowledgeBase

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("api_server")

# ---------------------------------------------------------------------------
# Insights / RM advisory file logging
# Writes duxiq.insights and duxiq.rm_advisory to logs/insights_YYYY-MM-DD.log
# so the full pipeline trace is preserved across server restarts.
# ---------------------------------------------------------------------------

def _configure_insights_file_logging() -> None:
    log_dir = os.path.join(os.path.dirname(__file__), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, f"insights_{dt.date.today()}.log")

    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)       # capture DEBUG too — full trace
    handler.setFormatter(logging.Formatter(
        "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
        datefmt="%H:%M:%S",
    ))

    for name in ("duxiq.insights", "duxiq.rm_advisory"):
        lg = logging.getLogger(name)
        lg.setLevel(logging.DEBUG)        # allow DEBUG through to the file
        lg.addHandler(handler)

    logger.info("Insights logs → %s", log_path)

_configure_insights_file_logging()

# ---------------------------------------------------------------------------
# KB singleton (lazy-loaded so health/startup is not blocked by model loading)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def get_kb() -> KnowledgeBase | None:
    if os.getenv("DUXIQ_DISABLE_KB", "").lower() in {"1", "true", "yes"}:
        return None
    try:
        kb = KnowledgeBase()
        logger.info("KB loaded: %d chunks", kb.chunk_count)
        return kb
    except Exception as exc:
        logger.warning("KB not available: %s", exc)
        return None

# ---------------------------------------------------------------------------
# Proactive card in-memory store
# card_cache[merchant_id] = list of serialised ProactiveCard dicts
# dismissed[dedupe_key]   = card_state string
# ---------------------------------------------------------------------------

_card_cache: dict[str, list[dict]] = {}
_card_states: dict[str, str] = {}     # dedupe_key → NEW|ACKNOWLEDGED|DISMISSED|CONVERTED

from contextlib import asynccontextmanager

@asynccontextmanager
async def lifespan(app):
    """FastAPI lifespan: initialise async Postgres checkpointer on startup."""
    from agent_app import init_checkpointer
    await init_checkpointer()
    yield
    # Teardown (nothing needed currently)

app = FastAPI(title="DUX IQ Merchant API", lifespan=lifespan)

# Allows the Expo frontend to talk to this backend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/health")
def api_health():
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# UI routes
# ---------------------------------------------------------------------------
_HERE = os.path.dirname(os.path.abspath(__file__))

@app.get("/ops", response_class=FileResponse, include_in_schema=False)
def ops_ui():
    """Bank Ops Command Center — single-page UI."""
    return FileResponse(os.path.join(_HERE, "ops_ui.html"), media_type="text/html")

@app.get("/", response_class=FileResponse, include_in_schema=False)
def merchant_ui():
    """Merchant copilot UI."""
    return FileResponse(os.path.join(_HERE, "web_ui.html"), media_type="text/html")


# Keep the API server aligned with agent_app.py so REST endpoints and chat tools
# read the SAME database. Both resolve DATABASE_URL from the environment.
DATABASE_URL = get_database_url()

engine = create_engine(DATABASE_URL)
agent_logger = AgentLogger()

# ---------------------------------------------------------------------------
# Pydantic Models for Input
# ---------------------------------------------------------------------------

class ContextObject(BaseModel):
    type: str
    id: str
    metadata: Dict[str, Any]

class ChatHistoryItem(BaseModel):
    role: str
    content: str

class AskRequest(BaseModel):
    merchant_id: str
    prompt: str
    context_object: Optional[ContextObject] = None
    history: List[ChatHistoryItem] = []
    session_id: Optional[str] = None  # omit on first turn; include on follow-ups
    chat_id: Optional[int] = None     # DB chat session id; omit on first turn

class OpsAskRequest(BaseModel):
    prompt: str
    history: List[ChatHistoryItem] = []
    session_id: Optional[str] = None  # omit on first turn; include on follow-ups

class CardStateUpdate(BaseModel):
    merchant_id: str
    dedupe_key: str
    state: str

class ProactiveRefresh(BaseModel):
    merchant_id: str
    days: int
    force: bool

# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/v1/merchants/options")
def get_merchants():
    merchants = load_merchants()
    # Map to expected frontend interface
    mapped = []
    for m in merchants:
        mapped.append({
            "merchant_id": str(m["merchant_id"]),
            "label": f"{m['merchant_id']} — {m.get('merchant_name', '')}",
            "merchant_trade_name": m.get("merchant_name", "")
        })
    default_id = mapped[0]["merchant_id"] if mapped else ""
    return {"merchants": mapped, "default_merchant_id": default_id}


@app.get("/api/v1/merchant/snapshot")
def get_merchant_snapshot(merchant_id: str, days: int = 60):
    ctx = ToolContext(engine, merchant_id, date_anchor=dt.date.today())
    date_range = f"last_{days}d"
    
    # 1. Profile
    profile = get_merchant_profile(ctx)
    merchant_mapped = {
        "mid": merchant_id,
        "merchant_trade_name": profile.get("name", "Merchant"),
        "nature_of_business": profile.get("category", {}).get("description"),
        "business_city": profile.get("bank", {}).get("merchant_branch_city", "") or "Mumbai"
    }

    # 2. Settlements
    settlements_res = list_settlements(ctx, date_range=date_range, limit=100)
    
    # 3. Summary metrics
    # Using run_metric directly if needed, or compose from get_settlement_summary
    settlement_sum = get_settlement_summary(ctx, date_range=date_range, include_charges=False)
    
    # Run a few standalone metrics for snapshot summary
    # GMV spans entire dataset (ignoring date_range filter)
    success_gmv = _run_metric(ctx, "gmv", d1="2000-01-01", d2="2099-12-31").get("value") or 0
    
    # Other metrics use the requested date_range
    d1, d2 = ctx.resolve_dates(date_range)
    success_txns = _run_metric(ctx, "success_txns", d1=d1, d2=d2).get("value") or 0
    success_rate = _run_metric(ctx, "success_rate", d1=d1, d2=d2).get("value") or 0.0
    failed_txns = _run_metric(ctx, "fail_txns", d1=d1, d2=d2).get("value") or 0
    terminal_count = _run_metric(ctx, "terminal_count", d1=d1, d2=d2).get("value") or 0
    # Live open chargebacks count from chargebacks table
    open_chargebacks = 0
    try:
        with engine.connect() as conn:
            open_chargebacks = conn.execute(text("""
                SELECT COUNT(*) FROM chargebacks
                WHERE mid = :mid AND resolution_outcome IS NULL
            """), {"mid": merchant_id}).scalar() or 0
    except Exception:
        pass

    mapped_settlements = []
    for s in settlements_res.get("settlements", []):
        mapped_settlements.append({
            "settlement_id": s.get("settlement_id"),
            "amount_rupees": float(s.get("sale_amount", 0) or 0),
            "merchant_net_amount": float(s.get("merchant_net_amount", 0) or 0),
            "status": "SETTLED",
            "payment_date": str(s.get("payment_date")),
            "expected_date": str(s.get("payment_date")),
            "settled_at": str(s.get("payment_date"))
        })

    return {
        "snapshot": {
            "merchant_profile": {"merchant": merchant_mapped},
            "summary": {
                "attempts": success_txns + failed_txns,
                "success_txns": success_txns,
                "fail_txns": failed_txns,
                "success_rate_pct": success_rate,
                "success_gmv": success_gmv,
                "terminal_count": terminal_count,
                "open_chargebacks": open_chargebacks
            },
            "cashflow": {
                "amounts": {
                    "pending_amount": settlement_sum.get("pending", 0) or 0,
                    "settled_amount": settlement_sum.get("net_amount", 0) or 0
                }
            },
            "settlements": {
                "rows": mapped_settlements
            }
        }
    }


@app.get("/api/v1/merchant/terminal-performance")
def get_terminal_performance(merchant_id: str, days: int = 30, limit: int = 20):
    ctx = ToolContext(engine, merchant_id, date_anchor=dt.date.today())
    terminals_res = get_terminal_list(ctx)
    terminals = terminals_res.get("terminals", [])

    d1, d2 = ctx.resolve_dates(f"last_{days}d")

    perf_sql = text("""
        SELECT
            terminal_id,
            COUNT(*) AS attempts,
            ROUND(
                COUNT(*) FILTER (WHERE response_code = '00')::numeric
                / NULLIF(COUNT(*), 0) * 100,
                2
            ) AS success_rate_pct,
            COALESCE(SUM(amount) FILTER (WHERE response_code = '00'), 0) AS success_gmv
        FROM pos_transaction_details
        WHERE merchant_id = :mid
          AND transaction_date::date BETWEEN :d1 AND :d2
        GROUP BY terminal_id
    """)

    perf_map: dict[str, dict[str, Any]] = {}
    perf_error: str | None = None
    try:
        with engine.connect() as conn:
            perf_rows = conn.execute(
                perf_sql,
                {"mid": merchant_id, "d1": d1, "d2": d2},
            ).mappings().all()
        perf_map = {str(r["terminal_id"]): dict(r) for r in perf_rows if r.get("terminal_id")}
    except Exception as exc:
        perf_error = str(exc)

    mapped_rows = []
    seen_terminal_ids: set[str] = set()

    for terminal in terminals:
        terminal_id = str(terminal.get("terminal_id") or "")
        if not terminal_id:
            continue
        seen_terminal_ids.add(terminal_id)
        perf = perf_map.get(terminal_id, {})
        mapped_rows.append({
            "terminal_id": terminal_id,
            "attempts": int(perf.get("attempts") or 0),
            "success_rate_pct": float(perf.get("success_rate_pct") or 0),
            "success_gmv": float(perf.get("success_gmv") or 0),
        })

    # If transactions exist for a terminal that is not present in tid_master yet,
    # still surface it so the frontend reflects real activity.
    for terminal_id, perf in perf_map.items():
        if terminal_id in seen_terminal_ids:
            continue
        mapped_rows.append({
            "terminal_id": terminal_id,
            "attempts": int(perf.get("attempts") or 0),
            "success_rate_pct": float(perf.get("success_rate_pct") or 0),
            "success_gmv": float(perf.get("success_gmv") or 0),
        })

    mapped_rows.sort(
        key=lambda row: (row["attempts"], row["success_gmv"]),
        reverse=True,
    )

    route_error = terminals_res.get("error") or perf_error
    return {"terminals": {"rows": mapped_rows[:limit], "error": route_error}}


@app.get("/api/v1/merchant/chargebacks")
def get_chargebacks(merchant_id: str, days: int = 90, status: str = "all", limit: int = 100):
    today = dt.date.today()
    d1 = str(today - dt.timedelta(days=days))
    d2 = str(today)

    # ── Chargebacks ────────────────────────────────────────────────────────────
    cb_rows: list[dict] = []
    summary = {
        "chargebacks_count": 0, "open_chargebacks_count": 0,
        "overdue_chargebacks_count": 0, "due_soon_chargebacks_count": 0,
        "chargebacks_amount": 0.0, "top_reason": None, "stage_distribution": [],
    }
    try:
        with engine.connect() as conn:
            # Build status filter
            status_clause = ""
            if status and status.lower() not in ("all", ""):
                if status.lower() == "open":
                    status_clause = "AND resolution_outcome IS NULL"
                elif status.lower() == "resolved":
                    status_clause = "AND resolution_outcome IS NOT NULL"

            rows = conn.execute(text(f"""
                SELECT
                    chargeback_id,
                    chargeback_amount,
                    chargeback_reason_code,
                    chargeback_stage        AS status,
                    filed_date              AS opened_at,
                    response_due_date       AS due_by,
                    resolution_outcome,
                    card_network,
                    chargeback_type
                FROM chargebacks
                WHERE mid = :mid
                  AND filed_date BETWEEN :d1 AND :d2
                  {status_clause}
                ORDER BY filed_date DESC
                LIMIT :lim
            """), {"mid": merchant_id, "d1": d1, "d2": d2, "lim": limit}).mappings().all()

            for r in rows:
                cb_rows.append({
                    "chargeback_id":   r["chargeback_id"],
                    "status":          r["status"] or "OPEN",
                    "opened_at":       str(r["opened_at"]) if r["opened_at"] else None,
                    "due_by":          str(r["due_by"])    if r["due_by"]    else None,
                    "amount_rupees":   float(r["chargeback_amount"] or 0),
                    "reason_code":     r["chargeback_reason_code"],
                    "card_network":    r["card_network"],
                    "chargeback_type": r["chargeback_type"],
                    "resolution":      r["resolution_outcome"],
                })

            # Summary query
            agg = conn.execute(text("""
                SELECT
                    COUNT(*)                                                            AS total,
                    COUNT(*) FILTER (WHERE resolution_outcome IS NULL)                 AS open_count,
                    COUNT(*) FILTER (WHERE resolution_outcome IS NULL
                                      AND response_due_date < CURRENT_DATE)            AS overdue_count,
                    COUNT(*) FILTER (WHERE resolution_outcome IS NULL
                                      AND response_due_date BETWEEN CURRENT_DATE
                                          AND CURRENT_DATE + INTERVAL '3 days')        AS due_soon_count,
                    COALESCE(SUM(chargeback_amount), 0)                                AS total_amount,
                    MODE() WITHIN GROUP (ORDER BY chargeback_reason_code)              AS top_reason_code
                FROM chargebacks
                WHERE mid = :mid AND filed_date BETWEEN :d1 AND :d2
            """), {"mid": merchant_id, "d1": d1, "d2": d2}).mappings().one()

            # Stage distribution
            stage_rows = conn.execute(text("""
                SELECT chargeback_stage AS status, COUNT(*) AS cnt
                FROM chargebacks
                WHERE mid = :mid AND filed_date BETWEEN :d1 AND :d2
                GROUP BY chargeback_stage
                ORDER BY cnt DESC
            """), {"mid": merchant_id, "d1": d1, "d2": d2}).mappings().all()

            top_reason = None
            if agg["top_reason_code"]:
                reason_cnt = conn.execute(text("""
                    SELECT COUNT(*) AS cnt FROM chargebacks
                    WHERE mid = :mid AND chargeback_reason_code = :rc
                      AND filed_date BETWEEN :d1 AND :d2
                """), {"mid": merchant_id, "rc": agg["top_reason_code"],
                       "d1": d1, "d2": d2}).scalar()
                top_reason = {"reason_code": agg["top_reason_code"], "count": int(reason_cnt or 0)}

            summary = {
                "chargebacks_count":          int(agg["total"] or 0),
                "open_chargebacks_count":     int(agg["open_count"] or 0),
                "overdue_chargebacks_count":  int(agg["overdue_count"] or 0),
                "due_soon_chargebacks_count": int(agg["due_soon_count"] or 0),
                "chargebacks_amount":         float(agg["total_amount"] or 0),
                "top_reason":                 top_reason,
                "stage_distribution":         [
                    {"status": r["status"] or "UNKNOWN", "count": int(r["cnt"])}
                    for r in stage_rows
                ],
            }

    except Exception as exc:
        logger.error("Chargebacks query failed for %s: %s", merchant_id, exc)

    # ── Refunds ────────────────────────────────────────────────────────────────
    refund_rows: list[dict] = []
    try:
        with engine.connect() as conn:
            rrows = conn.execute(text("""
                SELECT refund_id, refund_amount, refund_status, refund_date, refund_type
                FROM refunds
                WHERE mid = :mid AND refund_date BETWEEN :d1 AND :d2
                ORDER BY refund_date DESC
                LIMIT :lim
            """), {"mid": merchant_id, "d1": d1, "d2": d2, "lim": limit}).mappings().all()
            for r in rrows:
                refund_rows.append({
                    "refund_id":     r["refund_id"],
                    "status":        r["refund_status"] or "UNKNOWN",
                    "created_at":    str(r["refund_date"]) if r["refund_date"] else None,
                    "amount_rupees": float(r["refund_amount"] or 0),
                    "tx_id":         None,
                    "refund_type":   r["refund_type"],
                })
    except Exception as exc:
        logger.error("Refunds query failed for %s: %s", merchant_id, exc)

    return {
        "chargebacks": {"rows": cb_rows},
        "summary":     summary,
        "refunds":     {"rows": refund_rows},
    }


@app.get("/api/v1/merchant/transactions")
def get_transactions(merchant_id: str, days: int = 30, status: str = "ALL", limit: int = 50):
    ctx = ToolContext(engine, merchant_id, date_anchor=dt.date.today())
    date_range = f"last_{days}d"
    res = list_transactions(ctx, date_range=date_range, status=status, limit=limit)
    
    mapped_rows = []
    for t in res.get("transactions", []):
        mapped_rows.append({
            "tx_id": t.get("transaction_id"),
            "p_date": t.get("txn_date"),
            "initiated_at": t.get("txn_date"),
            "completed_at": t.get("txn_date"),
            "payment_mode": t.get("payment_channel"),
            "status": t.get("status", "SUCCESS"),
            "response_code": t.get("response_code"),
            "amount_rupees": t.get("amount"),
            "terminal_id": t.get("terminal_id")
        })
    return {"transactions": {"rows": mapped_rows, "error": res.get("error")}}


# ---------------------------------------------------------------------------
# Cashflow forecast endpoint
# ---------------------------------------------------------------------------

@app.get("/api/v1/merchant/reconciliation")
def get_reconciliation_endpoint(merchant_id: str, days: int = 60):
    """
    Match daily transaction totals against settlement records.
    Returns summary, gap rows (SETTLEMENT_MISSING / TRANSACTIONS_MISSING / AMOUNT_MISMATCH),
    and a per-terminal breakdown.
    """
    ctx = ToolContext(engine, merchant_id, date_anchor=dt.date.today())
    return get_reconciliation_report(ctx, days=min(days, 120))


@app.get("/api/v1/merchant/cashflow-forecast")
def get_cashflow_forecast_endpoint(merchant_id: str, days: int = 30):
    """
    Project expected daily settlement inflows for the next N days.

    Uses day-of-week patterns + 7d/30d trend multiplier from historical
    settlement_details. Anchors from the merchant's latest known payment_date
    so demo/seeded data presents correctly.
    """
    ctx = ToolContext(engine, merchant_id, date_anchor=dt.date.today())
    result = get_cashflow_forecast(ctx, days_ahead=min(days, 90))
    return result


@app.get("/api/v1/merchant/credit-prequal")
def get_credit_prequal_endpoint(merchant_id: str):
    """
    Assess merchant credit pre-qualification profile for ICICI Merchant OD
    or working-capital products.

    Scores vintage, monthly GMV, success rate, settlement consistency,
    and chargeback rate. Returns tier (strong / good / building), signal
    pass/fail breakdown, and recommended product with reasoning.
    """
    from tool_layer import get_credit_prequal as _credit_prequal
    ctx = ToolContext(engine, merchant_id, date_anchor=dt.date.today())
    return _credit_prequal(ctx)


# ---------------------------------------------------------------------------
# Chat history persistence helpers
# ---------------------------------------------------------------------------

def _get_or_create_chat_session(merchant_id: str, chat_id: Optional[int]) -> int:
    """
    Return an existing chat_id or create a new chat_sessions row.
    Uses the DB sequence — safe under concurrent requests.
    """
    if chat_id:
        return chat_id
    try:
        with engine.begin() as conn:
            row = conn.execute(text("""
                INSERT INTO chat_sessions (merchant_id, source, created_at)
                VALUES (:mid, 'web_ui', NOW())
                RETURNING chat_id
            """), {"mid": merchant_id}).fetchone()
            return row[0]
    except Exception as exc:
        logger.error("Could not create chat session: %s", exc)
        return 0


def _save_chat_message(
    chat_id: int,
    user_msg: str,
    bot_msg: str,
    follow_ups: list[str],
) -> None:
    """Persist one conversation turn to chat_messages."""
    if not chat_id:
        return
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO chat_messages
                    (chat_id, sender, request, response, recommend_questions, created_at)
                VALUES
                    (:cid, 'user', :req, :resp, :rq, NOW())
            """), {
                "cid":  chat_id,
                "req":  user_msg,
                "resp": bot_msg,
                "rq":   json.dumps(follow_ups) if follow_ups else None,
            })
    except Exception as exc:
        logger.error("Could not save chat message: %s", exc)


# ---------------------------------------------------------------------------
# Chat history read endpoints
# ---------------------------------------------------------------------------

@app.get("/api/v1/chat/history")
def get_chat_history(merchant_id: str, limit: int = 30):
    """
    Return recent chat sessions for a merchant, newest first.
    Each session includes a title (first user message, truncated) and timestamp.
    """
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT
                    s.chat_id,
                    s.created_at,
                    MIN(m.request)  FILTER (WHERE m.request IS NOT NULL) AS first_msg,
                    COUNT(m.message_id) AS msg_count
                FROM chat_sessions s
                LEFT JOIN chat_messages m ON m.chat_id = s.chat_id
                WHERE s.merchant_id = :mid
                GROUP BY s.chat_id, s.created_at
                ORDER BY s.created_at DESC
                LIMIT :lim
            """), {"mid": merchant_id, "lim": limit}).mappings().all()

        sessions = []
        for r in rows:
            first = r["first_msg"] or ""
            sessions.append({
                "chat_id":   r["chat_id"],
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
                "title":     (first[:55] + "…") if len(first) > 55 else (first or "New conversation"),
                "msg_count": r["msg_count"],
            })
        return {"sessions": sessions}
    except Exception as exc:
        logger.error("get_chat_history failed: %s", exc)
        return {"sessions": [], "error": str(exc)}


@app.get("/api/v1/chat/session/{chat_id}/messages")
def get_session_messages(chat_id: int):
    """Return all messages for one chat session."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT sender, request, response, recommend_questions, created_at
                FROM chat_messages
                WHERE chat_id = :cid
                ORDER BY created_at ASC, message_id ASC
            """), {"cid": chat_id}).mappings().all()

        messages = []
        for r in rows:
            rq = []
            if r["recommend_questions"]:
                try:
                    parsed = json.loads(r["recommend_questions"])
                    rq = parsed if isinstance(parsed, list) else []
                except Exception:
                    rq = [q.strip() for q in r["recommend_questions"].split(",") if q.strip()]
            messages.append({
                "user":       r["request"],
                "bot":        r["response"],
                "chips":      rq,
                "created_at": r["created_at"].isoformat() if r["created_at"] else None,
            })
        return {"messages": messages}
    except Exception as exc:
        logger.error("get_session_messages failed for %d: %s", chat_id, exc)
        return {"messages": [], "error": str(exc)}


# ---------------------------------------------------------------------------
# LLM Chat Endpoints
# ---------------------------------------------------------------------------

@app.post("/api/v1/ask/settlement")
@app.post("/api/v1/ask")
def ask_agent(req: AskRequest):
    date_anchor = dt.date.today()
    
    # Prefix context if present for AskSettlement
    question = req.prompt
    if req.context_object:
        meta = req.context_object.metadata
        amount = meta.get("amount", "")
        status = meta.get("status", "")
        date = meta.get("date", "")
        question = f"[Context: Settlement #{req.context_object.id} Amount={amount} Status={status} Date={date}]\nUser: {req.prompt}"

    # Construct simple history if provided. 
    # The run_agent normally expects tool execution records, but we pass basic human history.
    message_log = []
    for m in req.history:
        role = "HumanMessage" if m.role == "user" else "AIMessage"
        message_log.append({"type": role, "content": m.content})
    
    answer_text, follow_ups, tool_log, new_msg_log, updated_cache, session_id = run_agent(
        merchant_id=req.merchant_id,
        question=question,
        date_anchor=date_anchor,
        message_log=message_log,
        result_cache={},
        agent_logger=agent_logger,
        max_steps=6,
        session_id=req.session_id,
    )

    # Persist to DB
    chat_id = _get_or_create_chat_session(req.merchant_id, req.chat_id)
    _save_chat_message(chat_id, question, answer_text, follow_ups)

    return {
        "answer":     answer_text,
        "follow_ups": follow_ups,
        "sources":    [t["tool"] for t in tool_log],
        "session_id": session_id,
        "chat_id":    chat_id,
    }


@app.post("/api/v1/ask/stream")
async def ask_agent_stream(req: AskRequest):
    """
    SSE streaming variant of /api/v1/ask.

    Yields newline-delimited JSON events:
      {"type":"tool",   "name":"<tool_name>"}
      {"type":"answer", "text":"<full answer>"}
      {"type":"done",   "session_id":"...", "tool_sources":[...]}
      {"type":"error",  "message":"..."}

    Pass the returned session_id back on subsequent requests to maintain
    conversation context (result_cache, message history).
    """
    date_anchor = dt.date.today()

    question = req.prompt
    if req.context_object:
        meta = req.context_object.metadata
        question = (
            f"[Context: Settlement #{req.context_object.id} "
            f"Amount={meta.get('amount','')} Status={meta.get('status','')} "
            f"Date={meta.get('date','')}]\nUser: {req.prompt}"
        )

    message_log = [
        {"type": "HumanMessage" if m.role == "user" else "AIMessage", "content": m.content}
        for m in req.history
    ]

    async def sse_generator():
        last_answer: str = ""
        last_follow_ups: list = []
        last_session_id: str = req.session_id or ""

        async for event in run_agent_stream(
            merchant_id=req.merchant_id,
            question=question,
            date_anchor=date_anchor,
            message_log=message_log,
            result_cache={},
            agent_logger=agent_logger,
            max_steps=6,
            session_id=req.session_id,
        ):
            # Capture answer/session for DB persistence
            if event.get("type") == "answer":
                last_answer = event.get("text", "")
                last_follow_ups = event.get("follow_ups", [])
            elif event.get("type") == "done":
                last_session_id = event.get("session_id", last_session_id)
                # Persist to DB and inject chat_id into the done event
                try:
                    chat_id = _get_or_create_chat_session(req.merchant_id, req.chat_id)
                    _save_chat_message(chat_id, question, last_answer, last_follow_ups)
                    event = {**event, "chat_id": chat_id}
                except Exception as exc:
                    logger.warning("Stream: failed to persist chat: %s", exc)

            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------------------
# Bank Ops Agent — fleet-scoped (internal ops team)
# ---------------------------------------------------------------------------

@app.get("/api/v1/ops/overview")
def ops_overview(days: int = 7):
    """Fleet command-center KPIs: portfolio success rate, GMV, pending, offline terminals."""
    ctx = OpsContext.create(engine)
    res = get_fleet_overview(ctx, date_range=f"last_{max(1, int(days))}d")
    return res


@app.get("/api/v1/ops/offline-terminals")
def ops_offline_terminals(hours: int = 48, limit: int = 50):
    """Terminals silent for N hours, measured against the fleet's latest heartbeat."""
    from ops_tool_layer import find_offline_terminals
    ctx = OpsContext.create(engine)
    return find_offline_terminals(ctx, hours=hours, limit=limit)


@app.get("/api/v1/ops/alerts")
def ops_alerts_summary(active_only: bool = True, days: int = 7):
    """Live alert summary — counts by severity, list of active alerts."""
    from ops_tool_layer import get_alerts
    ctx = OpsContext.create(engine)
    res = get_alerts(ctx, active_only=active_only, date_range=f"last_{max(1, int(days))}d", limit=50)
    counts: dict[str, int] = {}
    for a in res.get("alerts", []):
        sev = a.get("severity", "UNKNOWN")
        counts[sev] = counts.get(sev, 0) + 1
    return {
        "ok": res.get("ok"),
        "alerts": res.get("alerts", []),
        "counts": counts,
        "critical_count": res.get("critical_count", 0),
        "sla_breach_count": res.get("sla_breach_count", 0),
        "row_count": res.get("row_count", 0),
    }


@app.get("/api/v1/ops/kafka-lag")
def ops_kafka_lag(topic: str | None = None, status: str | None = None, days: int = 1):
    """Kafka consumer group lag snapshot — latest values per topic/consumer_group."""
    from ops_tool_layer import get_kafka_lag
    ctx = OpsContext.create(engine)
    return get_kafka_lag(ctx, topic=topic, status=status,
                         date_range=f"last_{max(1, int(days))}d", limit=100)


@app.get("/api/v1/ops/mqtt-delivery")
def ops_mqtt_delivery(status: str | None = None, notification_type: str | None = None,
                      days: int = 7):
    """MQTT notification delivery stats — delivery rate, failed/expired counts."""
    from ops_tool_layer import get_mqtt_delivery_stats
    ctx = OpsContext.create(engine)
    return get_mqtt_delivery_stats(ctx, status=status, notification_type=notification_type,
                                   date_range=f"last_{max(1, int(days))}d", limit=200)


class LogIngestEntry(BaseModel):
    ts: str | None = None                  # ISO-8601; defaults to now
    source: str                            # dux_core | api_gateway | kafka | mqtt_broker | redis | tms | switch
    level: str                             # ERROR | WARN | INFO | DEBUG
    component: str | None = None
    message: str
    context: dict | None = None
    trace_id: str | None = None
    merchant_id: str | None = None
    terminal_id: str | None = None
    incident_id: str | None = None
    environment: str = "prod"


class LogIngestRequest(BaseModel):
    entries: list[LogIngestEntry]


@app.post("/api/v1/ops/ingest-log")
def ops_ingest_log(req: LogIngestRequest):
    """
    Log ingestion endpoint — accepts structured log entries from application
    log shippers (Fluentd, Vector, Logstash) and stores them in ops_logs.

    In production, each service's stdout is tailed by a log shipper that
    parses log lines into the LogIngestEntry schema and POSTs batches here
    every 5 seconds. The ops agent queries this store via search_logs.
    """
    import json as _json
    rows = []
    now = dt.datetime.utcnow()
    for e in req.entries:
        try:
            ts = dt.datetime.fromisoformat(e.ts.replace("Z", "+00:00")) if e.ts else now
        except (ValueError, AttributeError):
            ts = now
        rows.append({
            "ts": ts,
            "source": e.source.lower().strip()[:50],
            "level": e.level.upper().strip()[:10],
            "component": (e.component or "")[:100],
            "message": e.message[:2000],
            "context": _json.dumps(e.context) if e.context else None,
            "trace_id": (e.trace_id or "")[:64] or None,
            "merchant_id": (e.merchant_id or "")[:50] or None,
            "terminal_id": (e.terminal_id or "")[:50] or None,
            "incident_id": (e.incident_id or "")[:30] or None,
            "environment": (e.environment or "prod")[:20],
        })

    if not rows:
        return {"ok": True, "inserted": 0}

    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO ops_logs
                (ts, source, level, component, message, context,
                 trace_id, merchant_id, terminal_id, incident_id, environment)
            VALUES
                (:ts, :source, :level, :component, :message, :context,
                 :trace_id, :merchant_id, :terminal_id, :incident_id, :environment)
        """), rows)

    return {"ok": True, "inserted": len(rows)}


@app.get("/api/v1/ops/logs")
def ops_logs_browse(
    source: str | None = None,
    level: str | None = None,
    keyword: str | None = None,
    incident_id: str | None = None,
    days: int = 1,
    limit: int = 100,
):
    """Browse structured application logs — last N days, filtered by source/level/keyword."""
    from ops_tool_layer import search_logs
    ctx = OpsContext.create(engine)
    return search_logs(ctx, source=source, level=level, keyword=keyword,
                       incident_id=incident_id,
                       date_range=f"last_{max(1, int(days))}d",
                       limit=min(int(limit), 500))


@app.get("/api/v1/ops/chart/{chart_id}")
def get_chart_spec(chart_id: str):
    """Retrieve a stored chart spec by ID for inline rendering."""
    spec = get_chart(chart_id)
    if spec is None:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail=f"Chart '{chart_id}' not found or expired")
    return {"ok": True, "chart_id": chart_id, "spec": spec}


@app.post("/api/v1/ops/ask")
def ops_ask(req: OpsAskRequest):
    """Ask the fleet ops agent a natural-language question (blocking)."""
    message_log = [
        {"type": "HumanMessage" if m.role == "user" else "AIMessage", "content": m.content}
        for m in req.history
    ]
    answer_text, follow_ups, tool_log, _new_msg_log, _cache, session_id = run_ops_agent(
        question=req.prompt,
        message_log=message_log,
        agent_logger=agent_logger,
        session_id=req.session_id,
        max_steps=16,
    )
    return {
        "answer":     answer_text,
        "follow_ups": follow_ups,
        "sources":    [t["tool"] for t in tool_log],
        "session_id": session_id,
    }


@app.post("/api/v1/ops/ask/stream")
async def ops_ask_stream(req: OpsAskRequest):
    """SSE streaming variant of /api/v1/ops/ask. Same event shape as /api/v1/ask/stream."""
    message_log = [
        {"type": "HumanMessage" if m.role == "user" else "AIMessage", "content": m.content}
        for m in req.history
    ]

    async def sse_generator():
        async for event in run_ops_agent_stream(
            question=req.prompt,
            message_log=message_log,
            agent_logger=agent_logger,
            session_id=req.session_id,
            max_steps=16,
        ):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        sse_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/v1/ops/diagnose-image")
async def ops_diagnose_image(
    file: UploadFile = File(...),
    note: Optional[str] = Form(None),
    session_id: Optional[str] = Form(None),
):
    """
    Terminal-error screenshot -> RCA. The ops user uploads a photo of a POS
    terminal / soundbox showing an error; the vision model extracts the decline
    code + terminal id, and the ops agent diagnoses the root cause (and asks for
    missing info if needed). Continue the conversation via /api/v1/ops/ask with
    the returned session_id.
    """
    try:
        image_bytes = await file.read()
    except Exception as exc:
        return {"ok": False, "error": f"Could not read file: {exc}",
                "extracted": {}, "answer": None}

    vision = extract_terminal_error(image_bytes, file.content_type, user_note=note or "")
    if not vision.get("ok"):
        return {"ok": False, "error": vision.get("error"),
                "extracted": {}, "answer": None}

    extracted = vision.get("extracted", {})
    question = compose_diagnosis_question(extracted, user_note=note or "")

    answer_text, follow_ups, tool_log, _new_msg, _cache, sid = run_ops_agent(
        question=question,
        agent_logger=agent_logger,
        session_id=session_id,
    )

    return {
        "ok":          True,
        "error":       None,
        "extracted":   extracted,
        "confidence":  vision.get("confidence"),
        "answer":      answer_text,
        "follow_ups":  follow_ups,
        "sources":     [t["tool"] for t in tool_log],
        "session_id":  sid,
    }


# ---------------------------------------------------------------------------
# Proactive helpers
# ---------------------------------------------------------------------------

_LANE_MAP = {"ALERT": "alert", "PAYOUT": "cashflow", "PRODUCT": "opportunity"}
_ICON_MAP = {"ALERT": "⚠️", "PAYOUT": "💰", "PRODUCT": "💡"}


def _insight_to_api_card(card: InsightCard, ts: str) -> dict:
    """Convert an InsightCard to the ProactiveCard wire format the frontend expects."""
    import hashlib

    extra = getattr(card, "extra", {}) or {}

    # RM advisory cards carry a stable snake_case id — prefer that over a hash
    rm_id = extra.get("id", "")
    if rm_id:
        raw_key = f"rm:{rm_id}"
    else:
        raw_key = f"{card.card_type}:{card.title}"
    dedupe_key = hashlib.sha1(raw_key.encode()).hexdigest()[:16]

    # RM cards expose a list of natural follow-up questions as actions
    rm_actions = extra.get("actions") or []
    if rm_actions:
        actions = [
            {"label": q[:60], "action_type": "chat", "prompt": q}
            for q in rm_actions[:3]
        ]
    elif card.cta_question:
        actions = [{
            "label": card.cta_label or "Ask DUX IQ",
            "action_type": "chat",
            "prompt": card.cta_question,
        }]
    else:
        actions = []

    # RM cards carry their own lane; fall back to type-based map for rule cards
    lane = extra.get("lane") or _LANE_MAP.get(card.card_type, "alert")
    icon = extra.get("icon") or _ICON_MAP.get(card.card_type, "ℹ️")

    return {
        "dedupe_key":   dedupe_key,
        "lane":         lane,
        "title":        card.title,
        "body":         card.body,
        "type":         card.card_type,
        "icon":         icon,
        "impact_rupees": card.impact_rupees,
        "confidence":   card.confidence,
        "actions":      actions,
        "card_state":   _card_states.get(dedupe_key, "NEW"),
        "source":       card.source or "insights_engine",
        "terminal_id":  None,
        "created_at":   ts,
        "severity":     card.severity,
        "product_name": card.product_name,
        "card_intent":  extra.get("card_intent"),
        "drivers":      extra.get("drivers") or [],
        "rm_card_id":   rm_id or None,
    }


def _run_insights_for_merchant(merchant_id: str) -> list[dict]:
    """
    Run the full insights pipeline for a merchant and return serialised ProactiveCards.
    Caches result in _card_cache and prints a terminal summary.
    """
    ctx = ToolContext(engine, merchant_id, date_anchor=dt.date.today())
    cards = generate_insights(
        ctx=ctx,
        groq_api_key=GROQ_API_KEY,
        groq_model=GROQ_MODEL,
        kb=get_kb(),
    )
    ts = dt.datetime.now().isoformat()
    api_cards = [_insight_to_api_card(c, ts) for c in cards]

    _card_cache[merchant_id] = api_cards
    return api_cards


# ---------------------------------------------------------------------------
# Proactive / Upload Stubs
# ---------------------------------------------------------------------------

@app.post("/api/v1/dispute/upload-receipt")
async def upload_receipt(
    file: UploadFile = File(...),
    merchant_id: str = Form(...),
    context: Optional[str] = Form(None)
):
    """
    OCR a payment receipt image using Groq vision model.
    Extracts: amount, date, transaction_id, payment_mode, merchant_name, status.
    """
    import base64
    from groq import Groq as GroqClient

    # Read uploaded image
    try:
        image_bytes = await file.read()
    except Exception as exc:
        return {"ok": False, "error": f"Could not read file: {exc}", "evidence_id": None,
                "confidence": None, "extracted": {}}

    # Validate file size (max 10MB)
    if len(image_bytes) > 10 * 1024 * 1024:
        return {"ok": False, "error": "File too large (max 10MB)", "evidence_id": None,
                "confidence": None, "extracted": {}}

    # Determine MIME type
    content_type = file.content_type or "image/jpeg"
    if content_type not in ("image/jpeg", "image/png", "image/webp"):
        content_type = "image/jpeg"

    image_b64 = base64.b64encode(image_bytes).decode("utf-8")
    image_url = f"data:{content_type};base64,{image_b64}"

    # Context from chargeback (if provided)
    ctx_str = ""
    if context:
        try:
            ctx_data = json.loads(context)
            cid = ctx_data.get("chargeback_id", "")
            if cid:
                ctx_str = f" This receipt is being submitted as evidence for chargeback ID {cid}."
        except Exception:
            pass

    ocr_prompt = (
        "You are an OCR assistant for payment dispute resolution."
        + ctx_str
        + " Extract the following fields from this payment receipt image and return ONLY valid JSON:\n"
        '{"amount": "<number or string>", "date": "<YYYY-MM-DD>", '
        '"transaction_id": "<string or null>", "payment_mode": "<UPI/CARD/CASH/null>", '
        '"merchant_name": "<string or null>", "status": "<Approved/Declined/Pending/null>", '
        '"confidence": "<high/medium/low>"}\n'
        "If a field is not visible or not applicable, use null. "
        "Return ONLY the JSON object, no markdown, no explanation."
    )

    try:
        client = GroqClient(api_key=GROQ_API_KEY)
        # Use Llama 4 Scout vision model (supports image input)
        completion = client.chat.completions.create(
            model="meta-llama/llama-4-scout-17b-16e-instruct",
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text",       "text": ocr_prompt},
                        {"type": "image_url",  "image_url": {"url": image_url}},
                    ],
                }
            ],
            max_tokens=256,
            temperature=0.1,
        )
        raw = completion.choices[0].message.content or ""

        # Parse JSON from response
        # Strip markdown code fences if present
        raw = re.sub(r"```(?:json)?", "", raw).strip().strip("`").strip()
        extracted: dict = json.loads(raw)

    except json.JSONDecodeError:
        # Vision model responded but JSON is malformed — return partial
        logger.warning("OCR JSON parse failed for %s: %r", merchant_id, raw[:200])
        extracted = {"status": "Extracted", "confidence": "low"}
    except Exception as exc:
        logger.error("OCR failed for %s: %s", merchant_id, exc)
        return {"ok": False, "error": f"OCR processing failed: {exc}", "evidence_id": None,
                "confidence": None, "extracted": {}}

    evidence_id = f"ev-{uuid.uuid4().hex[:12]}"
    confidence  = extracted.pop("confidence", "medium")

    # Normalise amount to string without symbol
    if "amount" in extracted and extracted["amount"] is not None:
        extracted["amount"] = str(extracted["amount"]).replace("₹", "").replace(",", "").strip()

    logger.info(
        "OCR completed — merchant=%s  evidence=%s  confidence=%s  fields=%s",
        merchant_id, evidence_id, confidence, list(extracted.keys()),
    )

    return {
        "ok":          True,
        "error":       None,
        "evidence_id": evidence_id,
        "confidence":  confidence,
        "extracted":   extracted,
    }


@app.get("/api/v1/copilot/proactive")
def get_proactive_cards(merchant_id: str, lane: str = "all"):
    """
    Return cached proactive cards for a merchant.
    If no cache exists yet, return immediately; generation is handled by refresh.
    Filters by lane unless lane='all'. Excludes DISMISSED cards.
    """
    if merchant_id not in _card_cache:
        return {"cards": [], "proactive_summary": "No active alerts."}

    all_cards = _card_cache.get(merchant_id, [])

    # Filter out DISMISSED cards
    visible = [
        c for c in all_cards
        if _card_states.get(c["dedupe_key"], "NEW") != "DISMISSED"
    ]

    # Apply lane filter
    if lane != "all":
        visible = [c for c in visible if c.get("lane") == lane]

    # Sync card_state field (may have changed since cards were built)
    for c in visible:
        c["card_state"] = _card_states.get(c["dedupe_key"], "NEW")

    n_alert   = sum(1 for c in visible if c["type"] == "ALERT")
    n_payout  = sum(1 for c in visible if c["type"] == "PAYOUT")
    n_product = sum(1 for c in visible if c["type"] == "PRODUCT")

    summary_parts = []
    if n_alert:
        summary_parts.append(f"{n_alert} alert{'s' if n_alert > 1 else ''}")
    if n_payout:
        summary_parts.append(f"{n_payout} cashflow notice{'s' if n_payout > 1 else ''}")
    if n_product:
        summary_parts.append(f"{n_product} product opportunity{'s' if n_product > 1 else ''}")
    summary = ", ".join(summary_parts) + "." if summary_parts else "No active alerts."

    return {"cards": visible, "proactive_summary": summary}


@app.post("/api/v1/copilot/proactive/card/state")
def update_card_state(req: CardStateUpdate):
    """Persist card state (DISMISSED / ACKNOWLEDGED / CONVERTED) in memory."""
    _card_states[req.dedupe_key] = req.state
    logger.info(
        "Card state update: %s → %s  [%s]",
        req.dedupe_key, req.state, req.merchant_id,
    )
    return {"updated": True}


@app.post("/api/v1/copilot/proactive/refresh")
def refresh_proactive_cards(req: ProactiveRefresh):
    """
    Force-regenerate proactive cards for a merchant.
    Clears the cache for this merchant and re-runs the full insights pipeline.
    Terminal output shows the card count breakdown.
    """
    try:
        if os.getenv("DUXIQ_DISABLE_INSIGHTS", "").lower() in {"1", "true", "yes"}:
            _card_cache[req.merchant_id] = []
            return {
                "merchant_id": req.merchant_id,
                "refresh_status": {
                    "total": 0,
                    "alert": 0,
                    "cashflow": 0,
                    "opportunity": 0,
                    "skipped": "Insights generation disabled in this runtime.",
                },
                "cards": [],
            }

        api_cards = _run_insights_for_merchant(req.merchant_id)
        n = len(api_cards)
        refresh_status = {
            "total": n,
            "alert":     sum(1 for c in api_cards if c["type"] == "ALERT"),
            "cashflow":  sum(1 for c in api_cards if c["type"] == "PAYOUT"),
            "opportunity": sum(1 for c in api_cards if c["type"] == "PRODUCT"),
        }
        return {
            "merchant_id":    req.merchant_id,
            "refresh_status": refresh_status,
            "cards":          api_cards,
        }
    except Exception as exc:
        logger.error("Proactive refresh failed for %s: %s", req.merchant_id, exc)
        return {
            "merchant_id":    req.merchant_id,
            "refresh_status": {"error": str(exc)},
            "cards":          [],
        }
