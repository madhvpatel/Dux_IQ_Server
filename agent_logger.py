"""
agent_logger.py — Structured logging for the DUX IQ agent.

Two output files written simultaneously, rotated daily:

  logs/agent_YYYY-MM-DD.jsonl  — one JSON object per line (machine-parseable)
  logs/agent_YYYY-MM-DD.log    — human-readable trace (tail -f friendly)

What is captured per agent turn:
  - session_id, merchant_id, date_anchor
  - full user question
  - full <think> block content (before stripping) — planning visibility
  - each LLM step: step number, tool_calls list
  - each tool call: name, args, ok, row_count, duration_ms, error
  - final answer text
  - total turn duration_ms
  - token usage (if returned by Groq)

Usage:
    from agent_logger import AgentLogger
    log = AgentLogger()

    # At turn start:
    turn = log.start_turn(session_id, merchant_id, question, date_anchor)

    # As agent runs:
    turn.log_think(raw_llm_content)
    tool_entry = turn.start_tool(step, name, args)
    tool_entry.finish(result_dict)     # or tool_entry.error(exc)

    # At turn end:
    turn.finish(answer_text, tool_log_list)
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any


LOG_DIR = Path(__file__).parent / "logs"
LOG_DIR.mkdir(exist_ok=True)

# ── Module-level Python logger (stderr, WARNING+) ────────────────────────────
_py_log = logging.getLogger("duxiq.agent")


def _today_str() -> str:
    return dt.date.today().isoformat()


def _jsonl_path() -> Path:
    return LOG_DIR / f"agent_{_today_str()}.jsonl"


def _text_path() -> Path:
    return LOG_DIR / f"agent_{_today_str()}.log"


# Thread lock so concurrent Streamlit sessions don't interleave file writes
_file_lock = threading.Lock()


def _write_jsonl(obj: dict) -> None:
    line = json.dumps(obj, ensure_ascii=False, default=str)
    with _file_lock:
        with open(_jsonl_path(), "a", encoding="utf-8") as f:
            f.write(line + "\n")


def _write_text(text: str) -> None:
    with _file_lock:
        with open(_text_path(), "a", encoding="utf-8") as f:
            f.write(text + "\n")


# ─────────────────────────────────────────────────────────────────────────────

class ToolCallEntry:
    """Tracks a single tool call within a turn."""

    def __init__(
        self,
        turn: "TurnLogger",
        step: int,
        name: str,
        args: dict,
    ) -> None:
        self._turn    = turn
        self.step     = step
        self.name     = name
        self.args     = args
        self._t0      = time.monotonic()
        self.duration_ms: int | None = None
        self.ok: bool | None = None
        self.row_count: int | None = None
        self.error: str | None = None
        self._summary: str = ""

        _write_text(
            f"  ├─ TOOL CALL  step={step} name={name}\n"
            f"  │  args: {json.dumps(args, default=str)}"
        )

    def finish(self, result: dict) -> None:
        """Call when tool returns successfully."""
        self.duration_ms = int((time.monotonic() - self._t0) * 1000)
        self.ok        = result.get("ok", True) if isinstance(result, dict) else True
        self.row_count = result.get("row_count") if isinstance(result, dict) else None
        self.error     = result.get("error") if isinstance(result, dict) else None

        # Build a compact result summary (avoid logging massive row arrays)
        summary_fields = {}
        if isinstance(result, dict):
            for k in ("value", "row_count", "net_amount", "mdr", "gst",
                      "uptime_pct", "disconnections", "is_anomaly", "z_score",
                      "direction", "delta_pct", "ok", "error"):
                if k in result and result[k] is not None:
                    summary_fields[k] = result[k]
        self._summary = json.dumps(summary_fields, default=str)

        ok_flag = "✓" if self.ok else "✗"
        rc_str  = f" rows={self.row_count}" if self.row_count is not None else ""
        err_str = f" error={self.error!r}" if self.error else ""
        _write_text(
            f"  │  {ok_flag} {self.duration_ms}ms{rc_str}{err_str}\n"
            f"  │  summary: {self._summary}"
        )

    def fail(self, exc: Exception) -> None:
        """Call when tool raises an exception."""
        self.duration_ms = int((time.monotonic() - self._t0) * 1000)
        self.ok    = False
        self.error = str(exc)
        _write_text(f"  │  ✗ EXCEPTION {self.duration_ms}ms: {exc}")


class TurnLogger:
    """Tracks one full question → answer cycle."""

    def __init__(
        self,
        session_id: str,
        merchant_id: str,
        question: str,
        date_anchor: dt.date,
    ) -> None:
        self.turn_id     = str(uuid.uuid4())[:8]
        self.session_id  = session_id
        self.merchant_id = merchant_id
        self.question    = question
        self.date_anchor = str(date_anchor)
        self._t0         = time.monotonic()
        self._steps: list[dict] = []
        self._tool_entries: list[ToolCallEntry] = []
        self._think_blocks: list[str] = []
        self._kb_chunks: list[dict] = []

        header = (
            f"\n{'═'*72}\n"
            f"TURN {self.turn_id}  {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"  session   : {session_id}\n"
            f"  merchant  : {merchant_id}\n"
            f"  anchor    : {date_anchor}\n"
            f"  question  : {question}\n"
            f"{'─'*72}"
        )
        _write_text(header)
        _py_log.info("TURN %s | %s | %s", self.turn_id, merchant_id, question[:80])

    def log_think(self, raw_content: str) -> None:
        """Log the raw <think>…</think> block from Qwen3."""
        import re
        blocks = re.findall(r"<think>([\s\S]*?)</think>", raw_content, re.IGNORECASE)
        if not blocks:
            # Capture open think block too
            open_match = re.search(r"<think>([\s\S]*?)$", raw_content, re.IGNORECASE)
            if open_match:
                blocks = [open_match.group(1)]

        for block in blocks:
            think_text = block.strip()
            if think_text:
                self._think_blocks.append(think_text)
                # Write first 1000 chars of think block to log
                preview = think_text[:1000] + ("…" if len(think_text) > 1000 else "")
                _write_text(
                    f"  ┌─ THINK BLOCK ({len(think_text)} chars)\n"
                    + "\n".join(f"  │ {line}" for line in preview.splitlines())
                    + "\n  └─ END THINK"
                )

    def log_step(self, step: int, has_tool_calls: bool, content_len: int) -> None:
        """Log an LLM step (called once per loop iteration)."""
        self._steps.append({
            "step": step,
            "has_tool_calls": has_tool_calls,
            "content_len": content_len,
        })
        _write_text(
            f"  ┤ STEP {step}  tool_calls={'yes' if has_tool_calls else 'no'}  "
            f"content_len={content_len}"
        )

    def start_tool(self, step: int, name: str, args: dict) -> ToolCallEntry:
        """Create and return a ToolCallEntry. Call .finish() or .fail() on it."""
        entry = ToolCallEntry(self, step, name, args)
        self._tool_entries.append(entry)
        return entry

    def log_retry(self, reason: str) -> None:
        """Log a think-only retry nudge."""
        _write_text(f"  ⟳ RETRY ({reason})")

    def log_kb(self, chunks: list[dict]) -> None:
        """Log KB retrieval results."""
        self._kb_chunks = chunks
        sources = ", ".join(f"{c['source']} ({c['score']:.2f})" for c in chunks[:4])
        _write_text(f"  🧠 KB  {len(chunks)} chunks retrieved: {sources}")

    def finish(self, answer: str, tool_log: list[dict]) -> None:
        """Finalise the turn and flush to JSONL."""
        duration_ms = int((time.monotonic() - self._t0) * 1000)

        answer_preview = answer[:500] + ("…" if len(answer) > 500 else "")
        _write_text(
            f"{'─'*72}\n"
            f"  ANSWER ({duration_ms}ms, {len(tool_log)} tool calls)\n"
            + "\n".join(f"  {line}" for line in answer_preview.splitlines())
            + f"\n{'═'*72}"
        )

        # Build JSONL record
        record = {
            "ts":           dt.datetime.now().isoformat(),
            "turn_id":      self.turn_id,
            "session_id":   self.session_id,
            "merchant_id":  self.merchant_id,
            "date_anchor":  self.date_anchor,
            "question":     self.question,
            "answer":       answer,
            "duration_ms":  duration_ms,
            "steps":        len(self._steps),
            "think_blocks": len(self._think_blocks),
            "think_chars":  sum(len(t) for t in self._think_blocks),
            "kb_chunks_retrieved": len(self._kb_chunks),
            "kb_sources": [c.get("source", "") for c in self._kb_chunks],
            "tool_calls": [
                {
                    "step":        e.step,
                    "name":        e.name,
                    "args":        e.args,
                    "ok":          e.ok,
                    "row_count":   e.row_count,
                    "duration_ms": e.duration_ms,
                    "error":       e.error,
                }
                for e in self._tool_entries
            ],
        }
        _write_jsonl(record)
        _py_log.info(
            "TURN %s done | %dms | %d tools | %d think chars",
            self.turn_id, duration_ms, len(tool_log),
            sum(len(t) for t in self._think_blocks),
        )


class AgentLogger:
    """
    Top-level logger. One instance per Streamlit session (cached in session_state).
    """

    def __init__(self, session_id: str | None = None) -> None:
        self.session_id = session_id or str(uuid.uuid4())[:12]
        _write_text(
            f"\n{'·'*72}\n"
            f"SESSION {self.session_id}  started {dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"{'·'*72}"
        )

    def start_turn(
        self,
        merchant_id: str,
        question: str,
        date_anchor: dt.date,
    ) -> TurnLogger:
        return TurnLogger(
            session_id=self.session_id,
            merchant_id=merchant_id,
            question=question,
            date_anchor=date_anchor,
        )

    @staticmethod
    def log_paths() -> tuple[Path, Path]:
        """Return (jsonl_path, text_path) for today."""
        return _jsonl_path(), _text_path()
