"""Writing to (and later reading from) the action_logs table.

Only the executor calls log_action(), so every tool call is logged the same way
no matter what the LLM does.
"""
import json
from datetime import datetime

from app.config import TIMEZONE
from app.db import get_conn
from app.tools import FIELD_LABELS


def _short_when(value: str) -> str:
    """'2026-12-22T10:30' -> '22/12 10:30', '2026-12-22' -> '22/12'."""
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    return f"{dt:%d/%m %H:%M}" if "T" in value else f"{dt:%d/%m}"


def _short_name(name: str) -> str:
    """'דנה לוי' -> 'דנה ל.' (less PII on the dashboard)."""
    parts = name.split()
    return f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else name


def build_summary(args: dict, result: dict) -> str:
    """Short Hebrew business summary, e.g. 'ד״ר יעל כהן · 22/12 10:30 · דנה ל.'.

    Generic on purpose: it reads common fields, so a new tool gets a sensible summary for free.
    """
    data = result.get("data") or {}
    parts = []
    if who := data.get("practitioner_name") or args.get("practitioner_or_specialty"):
        parts.append(str(who))
    if when := args.get("start_time") or args.get("date"):
        parts.append(_short_when(str(when)))
    if name := str(args.get("patient_name", "")).strip():
        parts.append(_short_name(name))
    if "slots_found" in data:
        parts.append(f"{data['slots_found']} תורים פנויים")
    if missing := data.get("missing_fields"):
        parts.append("חסר: " + ", ".join(FIELD_LABELS.get(f, f) for f in missing))
    if result.get("status") in ("failed", "error"):
        parts.append(result.get("message", ""))
    return " · ".join(parts) or result.get("message", "")


def log_action(*, conversation_id: str | None, action_type: str, is_business_action: bool,
               user_message: str | None, args: dict, result: dict, latency_ms: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO action_logs (conversation_id, created_at, action_type, is_business_action, status, "
            "user_message, args_json, result_json, summary, latency_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                conversation_id,
                datetime.now(TIMEZONE).replace(tzinfo=None).isoformat(timespec="seconds"),
                action_type,
                int(is_business_action),
                result["status"],
                user_message,
                json.dumps(args, ensure_ascii=False),
                json.dumps(result, ensure_ascii=False),
                build_summary(args, result),
                latency_ms,
            ),
        )
