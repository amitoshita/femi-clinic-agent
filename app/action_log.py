"""Writing to (and later reading from) the action_logs table.

Only the executor calls log_action(), so every tool call is logged the same way
no matter what the LLM does.
"""
import json
from datetime import datetime

from app.config import timestamp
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
        n = data["slots_found"]
        parts.append("תור פנוי אחד" if n == 1 else f"{n} תורים פנויים")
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
                timestamp(),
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


# ---------- reading: metrics + activity (the dashboard's only data source) ----------

# The single definition of the three dashboard metrics.
METRICS_SQL = """
SELECT
    (SELECT COUNT(*) FROM conversations) AS inquiries,
    (SELECT COUNT(*) FROM action_logs
      WHERE status = 'success' AND is_business_action = 1) AS completed_actions,
    (SELECT COUNT(*) FROM action_logs
      WHERE status = 'error'                                   -- any crash: tool, helper or agent-level
         OR (status = 'failed' AND is_business_action = 1)) AS failures
"""


def get_metrics() -> dict:
    with get_conn() as conn:
        return dict(conn.execute(METRICS_SQL).fetchone())


def get_actions(limit: int = 200) -> list[dict]:
    """Newest first. Each row carries the conversation's user messages up to that action,
    so a booking triggered by "0501234567" still shows the original request."""
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM action_logs ORDER BY id DESC LIMIT ?", (limit,))]
        for row in rows:
            row["args"] = json.loads(row.pop("args_json") or "{}")
            row["result"] = json.loads(row.pop("result_json") or "{}")
            row["conversation_user_messages"] = [
                json.loads(m["message_json"])["content"]
                for m in conn.execute(
                    "SELECT message_json FROM messages WHERE conversation_id = ? AND role = 'user' "
                    "AND created_at <= ? ORDER BY id",
                    (row["conversation_id"], row["created_at"]),
                )
            ]
    return rows
