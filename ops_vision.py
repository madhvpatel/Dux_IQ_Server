"""
ops_vision.py — Terminal-error image understanding for the Bank Ops Agent.

A bank ops user photographs a POS terminal / soundbox showing an error (or pastes
a screenshot). This module runs that image through Groq's Llama-4-Scout vision
model and extracts the structured facts an RCA needs — most importantly the
response/decline code and any visible terminal ID — then hands them to the ops
agent, which looks up the code, measures its fleet blast radius, and diagnoses
the root cause.

Two public functions:
  extract_terminal_error(image_bytes, content_type, user_note) -> dict
  compose_diagnosis_question(extracted, user_note) -> str
"""
from __future__ import annotations

import base64
import json
import logging
import re
from typing import Any

from agent_app import GROQ_API_KEY

logger = logging.getLogger("ops_vision")

# Same vision model the merchant receipt-OCR path uses (enabled on the Groq acct).
VISION_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"
_FALLBACK_VISION_MODEL = "meta-llama/llama-4-maverick-17b-128e-instruct"

_ALLOWED_MIME = ("image/jpeg", "image/png", "image/webp", "image/gif")

_EXTRACT_PROMPT = """\
You are a payment-terminal forensics expert for a bank's operations team. The image is a photo \
or screenshot of a POS card machine, soundbox, or payment kiosk — it may show a declined \
transaction, an error screen, a receipt printout, a settlement report, or a status/boot screen.

YOUR TASK: Read EVERY piece of text visible on screen and extract ALL of the fields below. \
Return ONLY a single valid JSON object — no markdown fences, no commentary, nothing else.

{
  "response_code":      "<2–4 digit decline/response code near words DECLINED/RESPONSE/RC/ERROR, e.g. 91, 51, 05 — NOT the amount, date, or RRN. null if absent>",
  "error_message":      "<exact verbatim on-screen error or status text, e.g. 'ISSUER INOPERATIVE' or 'TRANSACTION DECLINED'. null if absent>",
  "terminal_id":        "<TID / terminal ID label, e.g. EP006013, T8899001. null if absent>",
  "merchant_id":        "<MID / merchant ID if printed, e.g. SP0000000005346. null if absent>",
  "merchant_name":      "<merchant or store name shown on screen or receipt. null if absent>",
  "device_serial":      "<hardware serial number (S/N) if visible. null if absent>",
  "device_type":        "<POS | SOUNDBOX | KIOSK | UNKNOWN>",
  "transaction_date":   "<date of the transaction shown on screen, ISO format YYYY-MM-DD if possible, else as printed, e.g. '27/04/2026'. null if absent>",
  "transaction_time":   "<time of the transaction shown on screen, HH:MM:SS or HH:MM, e.g. '11:37:49'. null if absent>",
  "amount":             "<transaction amount, digits and decimal only, no currency symbol, e.g. '9124.03'. null if absent>",
  "currency":           "<currency code if visible, e.g. INR, USD. null if absent>",
  "transaction_type":   "<SALE | REFUND | VOID | REVERSAL | BALANCE_INQUIRY | SETTLEMENT | UNKNOWN>",
  "card_last4":         "<last 4 digits of card number if shown, e.g. '7883'. null if absent>",
  "card_type":          "<VISA | MASTERCARD | RUPAY | AMEX | MAESTRO | UNKNOWN — from card logo or label. null if absent>",
  "rrn":                "<Retrieval Reference Number (RRN) — the 12-digit number near 'RRN' or 'REF NO'. null if absent>",
  "stan":               "<System Trace Audit Number (STAN/TRACE) — the shorter audit trace number. null if absent>",
  "invoice_number":     "<invoice or slip number if shown. null if absent>",
  "batch_number":       "<batch number if shown. null if absent>",
  "approval_code":      "<approval/authorisation code if shown (only present on approved transactions). null if absent>",
  "bank_name":          "<issuing or acquiring bank name if visible on screen, e.g. 'ICICI BANK'. null if absent>",
  "app_version":        "<terminal app or firmware version if shown, e.g. '1.0.0.1'. null if absent>",
  "network_status":     "<network/connectivity indicator if visible, e.g. 'Good', 'Bad', 'No Signal', bars count. null if absent>",
  "battery_level":      "<battery percentage or indicator if visible, e.g. '80%', 'Low'. null if absent>",
  "screen_context":     "<one short phrase describing what type of screen this is, e.g. 'declined transaction receipt', 'boot error', 'settlement report', 'network error', 'idle screen'>",
  "all_visible_text":   "<every other readable text on screen not captured above, as a single string — useful for context clues. null if nothing extra>",
  "confidence":         "<high | medium | low — your confidence that the key fields (response_code, terminal_id, amount, date/time) were read correctly>"
}

RULES:
- A response/decline code is ALWAYS a short number (1–4 digits) appearing near words like DECLINED, \
RESPONSE CODE, RC, ERROR CODE, RESULT. NEVER confuse it with: the amount, the RRN (12 digits), \
the date, the batch number, or the invoice number.
- If a date and time are both visible, extract them separately.
- Masked card numbers like 543210XXXXXX7883 — extract last 4 digits ('7883') into card_last4.
- If text is partially obscured or unclear, make your best attempt and lower confidence accordingly.
- If a field is not visible at all, use null — do NOT guess or hallucinate values.
- Return ONLY the JSON object. No explanation, no markdown, no extra text.\
"""


def _parse_json_blob(raw: str) -> dict[str, Any]:
    """Tolerantly pull a JSON object out of a vision model response."""
    cleaned = re.sub(r"```(?:json)?", "", raw or "").strip().strip("`").strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    raise ValueError("no parseable JSON in vision response")


def extract_terminal_error(
    image_bytes: bytes,
    content_type: str | None = "image/jpeg",
    user_note: str = "",
) -> dict[str, Any]:
    """
    Run the terminal-error image through the vision model.

    Returns: {ok, error, extracted: {response_code, error_message, terminal_id,
              merchant_id, merchant_name, device_serial, device_type,
              transaction_date, transaction_time, amount, currency,
              transaction_type, card_last4, card_type, rrn, stan,
              invoice_number, batch_number, approval_code, bank_name,
              app_version, network_status, battery_level,
              screen_context, all_visible_text},
              confidence, raw}
    """
    from groq import Groq as GroqClient

    if not image_bytes:
        return {"ok": False, "error": "Empty image", "extracted": {}, "confidence": None}
    if len(image_bytes) > 10 * 1024 * 1024:
        return {"ok": False, "error": "File too large (max 10MB)", "extracted": {}, "confidence": None}

    mime = content_type if content_type in _ALLOWED_MIME else "image/jpeg"
    image_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode('utf-8')}"

    prompt = _EXTRACT_PROMPT
    if user_note:
        prompt += f"\nThe ops user added this note about the image: {user_note}"

    client = GroqClient(api_key=GROQ_API_KEY)
    content = [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": image_url}},
    ]

    raw = ""
    last_exc: Exception | None = None
    for model in (VISION_MODEL, _FALLBACK_VISION_MODEL):
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": content}],
                max_tokens=800,      # expanded — 22-field schema needs room
                temperature=0.05,    # near-zero for forensic accuracy
            )
            raw = completion.choices[0].message.content or ""
            break
        except Exception as exc:  # model not enabled / transient — try fallback
            last_exc = exc
            logger.warning("vision model %s failed: %s", model, exc)
    else:
        return {"ok": False, "error": f"Vision model unavailable: {last_exc}",
                "extracted": {}, "confidence": None}

    try:
        parsed = _parse_json_blob(raw)
    except ValueError:
        logger.warning("vision JSON parse failed: %r", raw[:200])
        return {"ok": True, "error": None, "extracted": {}, "confidence": "low",
                "raw": raw[:500],
                "note": "Could not structure the image; ask the user to type the code/error."}

    confidence = parsed.pop("confidence", "medium")

    # All known fields — coerce empty strings / "null" strings to None.
    keys = (
        "response_code", "error_message",
        "terminal_id", "merchant_id", "merchant_name", "device_serial", "device_type",
        "transaction_date", "transaction_time", "amount", "currency",
        "transaction_type", "card_last4", "card_type",
        "rrn", "stan", "invoice_number", "batch_number", "approval_code",
        "bank_name", "app_version", "network_status", "battery_level",
        "screen_context", "all_visible_text",
    )
    extracted: dict[str, Any] = {}
    for k in keys:
        v = parsed.get(k)
        # Treat empty string, "null", "N/A", "n/a", "unknown", "UNKNOWN" as absent.
        if v in (None, "", "null", "N/A", "n/a", "unknown", "UNKNOWN", "None"):
            extracted[k] = None
        else:
            extracted[k] = v

    # ── Normalise response_code: strip label prefixes, keep bare digits ────────
    if extracted.get("response_code"):
        m = re.search(r"\b(\d{1,4})\b", str(extracted["response_code"]))
        if m:
            extracted["response_code"] = m.group(1)

    # ── Upper-case IDs ─────────────────────────────────────────────────────────
    for id_field in ("terminal_id", "merchant_id"):
        if extracted.get(id_field):
            extracted[id_field] = str(extracted[id_field]).strip().upper()

    # ── Normalise date: try to coerce DD/MM/YYYY → YYYY-MM-DD ─────────────────
    if extracted.get("transaction_date"):
        raw_date = str(extracted["transaction_date"]).strip()
        # Common terminal format: DD/MM/YYYY or DD-MM-YYYY
        m = re.match(r"^(\d{1,2})[/\-\.](\d{1,2})[/\-\.](\d{4})$", raw_date)
        if m:
            d, mo, y = m.groups()
            extracted["transaction_date"] = f"{y}-{mo.zfill(2)}-{d.zfill(2)}"

    # ── Normalise amount: digits + decimal only ────────────────────────────────
    if extracted.get("amount"):
        amt_clean = re.sub(r"[^\d.]", "", str(extracted["amount"]))
        extracted["amount"] = amt_clean if amt_clean else None

    # ── Normalise RRN: digits only ────────────────────────────────────────────
    if extracted.get("rrn"):
        rrn_clean = re.sub(r"\D", "", str(extracted["rrn"]))
        extracted["rrn"] = rrn_clean if rrn_clean else None

    logger.info(
        "terminal-error extraction: code=%s tid=%s date=%s time=%s amount=%s "
        "card_last4=%s rrn=%s ctx=%s conf=%s",
        extracted.get("response_code"), extracted.get("terminal_id"),
        extracted.get("transaction_date"), extracted.get("transaction_time"),
        extracted.get("amount"), extracted.get("card_last4"),
        extracted.get("rrn"), extracted.get("screen_context"), confidence,
    )

    return {"ok": True, "error": None, "extracted": extracted,
            "confidence": confidence, "raw": raw[:800]}


def compose_diagnosis_question(extracted: dict[str, Any], user_note: str = "") -> str:
    """
    Turn the full vision extraction into a precise RCA instruction for the ops agent.

    Uses every extracted field — including date/time, amount, RRN, card last-4 —
    to ask the agent to pinpoint the exact transaction in the backend and then
    diagnose it.
    """
    # ── Pull all fields ────────────────────────────────────────────────────────
    code     = extracted.get("response_code")
    msg      = extracted.get("error_message")
    tid      = extracted.get("terminal_id")
    mid      = extracted.get("merchant_id")
    serial   = extracted.get("device_serial")
    dtype    = extracted.get("device_type")
    screen   = extracted.get("screen_context")
    name     = extracted.get("merchant_name")
    txn_date = extracted.get("transaction_date")
    txn_time = extracted.get("transaction_time")
    amount   = extracted.get("amount")
    currency = extracted.get("currency")
    txn_type = extracted.get("transaction_type")
    card4    = extracted.get("card_last4")
    card_type= extracted.get("card_type")
    rrn      = extracted.get("rrn")
    stan     = extracted.get("stan")
    invoice  = extracted.get("invoice_number")
    batch    = extracted.get("batch_number")
    approval = extracted.get("approval_code")
    bank     = extracted.get("bank_name")
    app_ver  = extracted.get("app_version")
    net_stat = extracted.get("network_status")
    battery  = extracted.get("battery_level")
    extra    = extracted.get("all_visible_text")

    # ── Build the fact summary ─────────────────────────────────────────────────
    facts: list[str] = []
    if code:     facts.append(f"response/decline code = {code}")
    if msg:      facts.append(f'on-screen message = "{msg}"')
    if tid:      facts.append(f"terminal ID = {tid}")
    if mid:      facts.append(f"merchant ID = {mid}")
    if name:     facts.append(f"merchant name = {name}")
    if serial:   facts.append(f"device serial = {serial}")
    if dtype and dtype != "UNKNOWN":
                 facts.append(f"device type = {dtype}")
    if txn_date: facts.append(f"transaction date = {txn_date}")
    if txn_time: facts.append(f"transaction time = {txn_time}")
    if amount:
        cur = currency or "INR"
        facts.append(f"transaction amount = {cur} {amount}")
    if txn_type and txn_type != "UNKNOWN":
                 facts.append(f"transaction type = {txn_type}")
    if card4:    facts.append(f"card last 4 = {card4}")
    if card_type and card_type != "UNKNOWN":
                 facts.append(f"card network = {card_type}")
    if rrn:      facts.append(f"RRN = {rrn}")
    if stan:     facts.append(f"STAN = {stan}")
    if invoice:  facts.append(f"invoice number = {invoice}")
    if batch:    facts.append(f"batch number = {batch}")
    if approval: facts.append(f"approval code = {approval}")
    if bank:     facts.append(f"bank on screen = {bank}")
    if app_ver:  facts.append(f"app version = {app_ver}")
    if net_stat: facts.append(f"network status = {net_stat}")
    if battery:  facts.append(f"battery = {battery}")
    if screen:   facts.append(f"screen context = {screen}")
    if extra:    facts.append(f"other visible text = {extra[:200]}")

    fact_str = "; ".join(facts) if facts else \
        "no fields could be read clearly — the image may be too blurry or at an angle"

    # ── Build the step-by-step RCA instruction ─────────────────────────────────
    steps: list[str] = []

    # 1. Try to locate the exact transaction in the DB if we have enough anchors
    can_pinpoint = bool(tid or rrn or (txn_date and amount))
    if can_pinpoint:
        txn_filters: list[str] = []
        if tid:      txn_filters.append(f"terminal_id={tid}")
        if txn_date: txn_filters.append(f"date={txn_date}")
        if code:     txn_filters.append(f"response_code={code}")
        filter_desc = ", ".join(txn_filters) if txn_filters else "the extracted fields"

        if rrn:
            steps.append(
                f"- FIRST: look up the exact transaction using RRN {rrn} "
                f"to retrieve its full record (amount, card, channel, settlement status, timestamps)."
            )
        else:
            steps.append(
                f"- FIRST: search the transaction log using {filter_desc} "
                f"to find the specific failed transaction(s). "
                f"{'Filter by amount ' + amount + ' to narrow to the exact record.' if amount else ''} "
                f"Show the transaction ID, full timestamp, amount, card type, channel, and settlement status."
            )

    # 2. Terminal drilldown
    if tid:
        steps.append(
            f"- Drill into terminal {tid} to confirm which merchant it belongs to, "
            f"its recent success rate, and whether this failure is an isolated event or a pattern."
        )
    elif mid:
        steps.append(
            f"- Drill into merchant {mid} to understand its terminal fleet and failure history."
        )

    # 3. Error code lookup and blast radius
    if code:
        steps.append(
            f"- Look up response code {code} to get its definition and current fleet-wide blast radius. "
            f"Determine whether this is a systemic issuer/network failure or an isolated terminal issue."
        )

    # 4. RCA doctrine
    steps.append("- Apply the RCA doctrine: assess breadth (how many terminals/merchants) vs nature of the code.")

    # 5. Connectivity / device health clues
    if net_stat and net_stat.lower() in ("bad", "poor", "no signal", "offline", "0"):
        steps.append(
            f"- The screen shows network status = '{net_stat}'. "
            f"Factor this into the RCA — a connectivity failure can trigger issuer-unreachable codes (91, 96)."
        )

    # 6. Approved transaction? Different analysis path
    if approval:
        steps.append(
            f"- NOTE: an approval code ({approval}) is visible — this transaction was APPROVED. "
            f"The issue may be a post-authorisation failure (settlement, reversal, or printing) rather than a decline."
        )

    # 7. If almost nothing was extracted
    if not code and not tid and not rrn and not txn_date:
        steps.append(
            "- The image extraction was limited. Ask the user to provide: "
            "the decline code, terminal ID, approximate time of the failure, "
            "and whether it affects one card or all cards on that terminal."
        )
    else:
        steps.append(
            "- After the analysis: if anything critical for a confident diagnosis is still missing, "
            "ask one focused follow-up question."
        )

    q = (
        "A bank ops user uploaded a photo of a payment terminal. "
        f"Full image extraction results: {fact_str}.\n\n"
        "Perform a complete RCA as a senior ops engineer:\n"
        + "\n".join(steps)
    )
    if user_note:
        q += f"\n\nThe ops user also noted: {user_note}"
    return q
