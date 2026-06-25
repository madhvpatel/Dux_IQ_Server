"""
rm_advisory_engine.py — Merchant RM Advisory Engine for DUX IQ

Standalone engine that acts as the merchant's Relationship Manager.
Generates 2-3 advisory cards grounded in live signals and KB product knowledge.

Exclusive focus:
  informed — data observations, account health, trends, benchmarks
  supported — opportunities, optimisations, risk flags worth acting on
  sold_to   — high-confidence ICICI product recommendations only

No alerts. No payout/settlement warnings. Those belong to the rule engine.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

logger = logging.getLogger("duxiq.rm_advisory")

_VALID_LANES   = {"growth", "payments", "settlement", "operations", "disputes", "risk"}
_VALID_TYPES   = {"info", "warning"}
_VALID_INTENTS = {"informed", "supported", "sold_to"}


# ---------------------------------------------------------------------------
# Enhanced System Prompt — forces diversity + category tailoring
# ---------------------------------------------------------------------------

_RM_SYSTEM_PROMPT = """\
You are DUX IQ's proactive Relationship Manager for ICICI merchants.

Generate **exactly 2-3 distinct advisory cards** based on the merchant's signals.

Core rules:
- Cards must feel personal to this merchant's **category** (Restaurant, Pharmacy, Electronics, etc.).
- Make titles and bodies **specific** — reference the business type, avg ticket, payment mix, pending amount, GMV, etc.
- Always include **at least one informed card** (account health / trends / benchmark).
- Vary recommendations: do not repeat the same product or phrasing across cards.
- For 100% card merchants: suggest UPI + Soundbox, but tailor the benefit to the category.
  • Restaurant → speed, Soundbox for noisy environment, dynamic QR for tables/takeaway
  • Pharmacy → rush-hour speed, quick stock replenishment
  • Electronics → big-ticket convenience, UPI 123Pe, EMI opportunities
- Use real numbers from signals (pending amount, GMV, avg ticket) to show impact.
- Tone: warm, direct, actionable. Use "you/your". Short sentences. Mobile-readable.

lane options: growth, payments, settlement, operations, disputes, risk
card_intent: informed | supported | sold_to

Return ONLY a valid JSON array of 2-3 cards. No extra text.
"""


# ---------------------------------------------------------------------------
# Improved KB Query — more category aware
# ---------------------------------------------------------------------------

def _build_rm_kb_query(brief: dict, narrative: list[str]) -> str:
    """Build a targeted KB search query."""
    parts = ["ICICI merchant banking"]

    cat = (brief.get("category") or "").strip().lower()
    if cat:
        parts.append(cat)

    # Category-specific keywords
    if cat in {"restaurant", "food"}:
        parts.extend(["Soundbox", "dynamic QR", "table QR", "takeaway"])
    elif cat in {"pharmacy", "medical", "chemist"}:
        parts.extend(["quick payment", "rush hour", "stock replenishment"])
    elif cat in {"electronics", "mobile", "appliance"}:
        parts.extend(["high ticket", "EMI", "UPI 123Pe", "big value"])

    # Signal-driven keywords
    for sig in narrative[:6]:
        sig_lower = sig.lower()
        if any(x in sig_lower for x in ["pending", "settlement", "lag"]):
            parts.append("instant settlement")
        if "upi" in sig_lower and ("0%" in sig_lower or "no upi" in sig_lower):
            parts.append("UPI QR soundbox")
        if "card" in sig_lower and "100%" in sig_lower:
            parts.append("payment diversification")
        if "avg" in sig_lower and "ticket" in sig_lower:
            parts.append("average ticket")

    return " ".join(dict.fromkeys(parts))  # deduplicate


# ---------------------------------------------------------------------------
# KB Retrieval (unchanged except using new query builder)
# ---------------------------------------------------------------------------

def _gather_rm_kb_context(kb: Any, brief: dict, narrative: list[str]) -> str:
    """Pull KB chunks relevant to this merchant."""
    if not kb:
        logger.info("RM KB: no KB instance available — skipping retrieval")
        return ""

    query = _build_rm_kb_query(brief, narrative)
    logger.info("RM KB query: %r", query)

    t0 = time.perf_counter()
    try:
        ctx_str, chunks = kb.search_and_format(query, n=8, min_score=0.27, max_chars=3000)
        elapsed = (time.perf_counter() - t0) * 1000
        n_chunks = len(chunks) if chunks else 0
        logger.info(
            "RM KB: %d chunk(s) retrieved in %.0fms — context %d chars",
            n_chunks, elapsed, len(ctx_str),
        )
        if chunks:
            for i, ch in enumerate(chunks[:3]):
                score = getattr(ch, "score", None) or (ch.get("score") if isinstance(ch, dict) else None)
                src = getattr(ch, "source", None) or (ch.get("source") if isinstance(ch, dict) else "?")
                logger.debug("  chunk[%d] score=%.3f src=%s", i, score or 0, src)
        return ctx_str
    except Exception as exc:
        logger.warning("RM KB retrieval failed: %s", exc)
        return ""


# ---------------------------------------------------------------------------
# JSON Repair & Parsing (unchanged)
# ---------------------------------------------------------------------------

def _repair_json(text: str) -> str:
    # 1. Remove trailing commas before closing brackets
    text = re.sub(r",\s*([}\]])", r"\1", text)
    # 2. Insert missing commas between adjacent key-value pairs
    #    Matches: "value"\n  "key"  or  null/true/false/number \n  "key"
    text = re.sub(
        r'("(?:[^"\\]|\\.)*"|null|true|false|-?\d+(?:\.\d+)?)'
        r'(\s*\n\s*)(")',
        r'\1,\2\3',
        text,
    )
    # 3. Escape literal newlines/tabs that appear inside JSON string values.
    #    We operate char-by-char through quoted spans to avoid regex mis-matches
    #    on very long body strings containing em-dashes or other multi-byte chars.
    out: list[str] = []
    in_string = False
    escaped = False
    for ch in text:
        if escaped:
            out.append(ch)
            escaped = False
        elif ch == "\\" and in_string:
            out.append(ch)
            escaped = True
        elif ch == '"':
            in_string = not in_string
            out.append(ch)
        elif in_string and ch == "\n":
            out.append("\\n")
        elif in_string and ch == "\r":
            out.append("\\r")
        elif in_string and ch == "\t":
            out.append("\\t")
        else:
            out.append(ch)
    return "".join(out)


def _parse_llm_response(raw: str) -> list[dict]:
    think_stripped = re.sub(r"<think>[\s\S]*?</think>", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"<think>[\s\S]*$", "", think_stripped, flags=re.IGNORECASE).strip()

    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.MULTILINE).strip()
    raw = re.sub(r"```\s*$", "", raw, flags=re.MULTILINE).strip()

    m = re.search(r"\[[\s\S]*\]", raw)
    if not m:
        logger.warning("RM LLM: no JSON array found")
        return []

    candidate = m.group(0)
    try:
        result = json.loads(candidate)
        return result if isinstance(result, list) else []
    except json.JSONDecodeError:
        logger.warning("RM LLM: JSON parse failed — attempting repair")
        repaired = _repair_json(candidate)
        try:
            result = json.loads(repaired)
            return result if isinstance(result, list) else []
        except json.JSONDecodeError as e:
            logger.warning("RM LLM: JSON repair failed — %s", e)
            return []


# ---------------------------------------------------------------------------
# LLM Call with Retry + Diversity Enforcement
# ---------------------------------------------------------------------------

def _call_rm_llm(
    brief: dict,
    narrative: list[str],
    kb_context: str,
    groq_api_key: str,
    groq_model: str,
) -> list[dict]:
    from groq import Groq
    client = Groq(api_key=groq_api_key)

    signals_block = "\n".join(f"- {s}" for s in narrative)

    profile_block = "\n".join(filter(None, [
        f"  Name: {brief.get('merchant_name', 'Merchant')}",
        f"  Category: {brief.get('category', '')}",
        f"  City: {brief.get('city', '')}",
        f"  Business type: {brief.get('business_type', '')}",
    ]))

    kb_block = f"\nBank product knowledge:\n{kb_context}" if kb_context else ""

    # /no_think disables Qwen3's chain-of-thought reasoning block so the full
    # token budget goes to JSON output instead of being consumed by <think> content.
    full_user_msg = (
        f"Merchant profile:\n{profile_block}\n\n"
        f"Merchant signals (last 30 days):\n{signals_block}"
        f"{kb_block}\n\n"
        "Generate exactly 2-3 advisory cards. Return ONLY the JSON array. /no_think"
    )

    def _attempt(user_msg: str, temperature: float, max_tokens: int, label: str) -> list[dict]:
        logger.info(
            "RM LLM [%s]: calling %s — temp=%.1f max_tokens=%d prompt=%d chars",
            label, groq_model, temperature, max_tokens, len(user_msg),
        )
        t0 = time.perf_counter()
        try:
            resp = client.chat.completions.create(
                model=groq_model,
                messages=[
                    {"role": "system", "content": _RM_SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                temperature=temperature,
                max_tokens=max_tokens,
                # Note: /no_think in the user message is the Qwen3 instruction-level
                # way to suppress chain-of-thought. Groq does not expose a separate
                # API parameter for this, so we rely solely on the prompt directive.
            )
            elapsed = (time.perf_counter() - t0) * 1000
            raw = resp.choices[0].message.content or ""
            usage = resp.usage
            logger.info(
                "RM LLM [%s]: response in %.0fms — %d chars — tokens in=%s out=%s",
                label, elapsed, len(raw),
                getattr(usage, "prompt_tokens", "?"),
                getattr(usage, "completion_tokens", "?"),
            )
            return _parse_llm_response(raw)
        except Exception as exc:
            logger.warning("RM LLM [%s] failed: %s", label, exc)
            return []

    # First attempt — 2000 tokens leaves plenty of room even if a small think block slips through
    cards = _attempt(full_user_msg, temperature=0.3, max_tokens=2000, label="attempt-1")

    # Retry if needed
    if len(cards) < 2:
        logger.info("RM advisory: retrying (got %d cards)", len(cards))
        simple_signals = "\n".join(f"- {s}" for s in narrative[:6])
        simple_msg = (
            f"Merchant: {brief.get('merchant_name')}, {brief.get('category')}.\n\n"
            f"Key signals:\n{simple_signals}\n\n"
            "Generate exactly 2 cards (at least one informed about health/trends). "
            "Return ONLY JSON array. /no_think"
        )
        retry_cards = _attempt(simple_msg, temperature=0.2, max_tokens=1200, label="retry")
        # Merge unique cards
        seen = {c.get("id") for c in cards if isinstance(c, dict)}
        for c in retry_cards:
            if isinstance(c, dict) and c.get("id") not in seen:
                cards.append(c)
                seen.add(c.get("id"))
                if len(cards) >= 3:
                    break

    # Enforce diversity
    category = brief.get("category", "")
    cards = _enforce_card_diversity(cards, category)

    return cards


def _enforce_card_diversity(cards: list[dict], category: str) -> list[dict]:
    """
    Post-process to remove duplicate (lane, title) pairs from LLM output.
    Only runs when the LLM actually returned cards — does NOT inject fallback
    cards when the LLM failed entirely (that would surface generic noise).
    """
    if not cards:
        return []

    seen: set[tuple] = set()
    diverse: list[dict] = []
    for card in cards:
        if not isinstance(card, dict):
            continue
        key = (card.get("lane"), card.get("title", "")[:50])
        if key not in seen:
            seen.add(key)
            diverse.append(card)

    return diverse[:3]


# ---------------------------------------------------------------------------
# Validation (unchanged)
# ---------------------------------------------------------------------------

def _validate_rm_cards(raw_cards: list[dict]) -> list[dict]:
    logger.info("RM validation: %d raw card(s) to validate", len(raw_cards or []))
    out: list[dict] = []

    for i, raw in enumerate((raw_cards or [])[:3]):
        if not isinstance(raw, dict):
            continue

        title = str(raw.get("title") or "").strip()
        body = str(raw.get("body") or "").strip()
        if not title or not body:
            continue

        raw_id = str(raw.get("id") or title[:30])
        card_id = re.sub(r"[^a-z0-9_]", "_", raw_id.lower().strip())
        card_id = re.sub(r"_+", "_", card_id).strip("_") or "advisory_card"

        lane = str(raw.get("lane") or "growth").lower().strip()
        if lane not in _VALID_LANES:
            lane = "growth"

        card_type = str(raw.get("type") or "info").lower().strip()
        if card_type not in _VALID_TYPES:
            card_type = "info"

        intent = str(raw.get("card_intent") or "informed").lower().strip()
        if intent not in _VALID_INTENTS:
            intent = "informed"

        try:
            conf = max(0.5, min(0.9, float(raw.get("confidence") or 0.7)))
        except (TypeError, ValueError):
            conf = 0.7

        impact: float | None = None
        try:
            imp = raw.get("impact_rupees")
            if imp is not None:
                impact = float(imp)
                if impact <= 0:
                    impact = None
        except (TypeError, ValueError):
            impact = None

        actions = [str(a).strip() for a in (raw.get("actions") or []) if str(a).strip()][:3]
        drivers = [str(d).strip() for d in (raw.get("drivers") or []) if str(d).strip()][:4]
        icon = str(raw.get("icon") or "💡").strip()

        logger.info(
            "RM validation: card[%d] OK — id=%r lane=%s intent=%s conf=%.2f impact=%s title=%r",
            i, card_id, lane, intent, conf,
            f"₹{impact:,.0f}" if impact else "null", title[:60]
        )

        out.append({
            "id": card_id,
            "lane": lane,
            "title": title[:120],
            "body": body,
            "icon": icon,
            "type": card_type,
            "card_intent": intent,
            "impact_rupees": impact,
            "confidence": conf,
            "actions": actions,
            "drivers": drivers,
        })

    logger.info("RM validation: %d/%d card(s) passed", len(out), len(raw_cards or []))
    return out[:3]


# ---------------------------------------------------------------------------
# Public Entry Point
# ---------------------------------------------------------------------------

def run_rm_advisory(
    merchant_brief: dict,
    narrative_signals: list[str],
    kb: Any,
    groq_api_key: str,
    groq_model: str,
) -> list[dict]:
    merchant = merchant_brief.get("merchant_name", "?")
    logger.info(
        "RM advisory START — merchant=%r  signals=%d  kb=%s",
        merchant, len(narrative_signals), "yes" if kb else "no",
    )

    if not narrative_signals:
        logger.info("RM advisory: no narrative signals — skipping")
        return []

    logger.debug("RM advisory signals:\n%s", "\n".join(f"  • {s}" for s in narrative_signals))

    t_total = time.perf_counter()

    kb_context = _gather_rm_kb_context(kb, merchant_brief, narrative_signals)

    raw_cards = _call_rm_llm(
        merchant_brief,
        narrative_signals,
        kb_context,
        groq_api_key,
        groq_model,
    )

    validated = _validate_rm_cards(raw_cards)

    elapsed = (time.perf_counter() - t_total) * 1000
    n = len(validated)
    intents = [c["card_intent"] for c in validated]
    logger.info(
        "RM advisory DONE — %d card(s) in %.0fms — intents=%s  [%s]",
        n, elapsed, intents, merchant,
    )
    return validated