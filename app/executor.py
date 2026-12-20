"""The tool-execution layer: the single choke point every tool call passes through.

    parse args -> look up tool -> validate with Pydantic -> run -> time it -> log it

Logging happens here, deterministically, for every outcome (including crashes),
so the audit trail never depends on the LLM "remembering" to report anything.
"""
import json
import time
import traceback

from pydantic import ValidationError

from app.action_log import log_action
from app.tools import FIELD_LABELS, TOOLS, ToolContext, result


def execute_tool(name: str, raw_args: str | dict | None, *, conversation_id: str | None,
                 user_message: str | None, ctx: ToolContext | None = None) -> dict:
    started = time.perf_counter()
    tool = TOOLS.get(name)
    args: dict = {}
    logged = None
    try:
        # LLMs send arguments as a JSON string.
        args = json.loads(raw_args or "{}") if isinstance(raw_args, str) else (raw_args or {})
        outcome = _run(name, args, ctx)
    except Exception as exc:  # a bug or DB problem must never crash the agent loop
        outcome = result("error", "שגיאה פנימית בביצוע הפעולה")  # what the LLM sees: no internals
        logged = result("error", outcome["message"], exception=f"{type(exc).__name__}: {exc}",
                        traceback=traceback.format_exc(limit=3))  # what the dashboard sees

    log_action(
        conversation_id=conversation_id,
        action_type=name,
        is_business_action=tool.is_business_action if tool else False,
        user_message=user_message,
        args=args if isinstance(args, dict) else {"raw": args},
        result=logged or outcome,
        latency_ms=round((time.perf_counter() - started) * 1000),
    )
    return outcome


def _run(name: str, args: dict, ctx: ToolContext | None) -> dict:
    tool = TOOLS.get(name)
    if tool is None:
        return result("error", f"Unknown tool: {name}")
    try:
        parsed = tool.args_model.model_validate(args)
    except ValidationError as exc:
        missing = [str(e["loc"][0]) for e in exc.errors() if e["type"] == "missing"]
        if missing:
            return result("needs_info", "חסרים פרטים: " + ", ".join(FIELD_LABELS.get(f, f) for f in missing),
                          missing_fields=missing)
        return result("failed", "פרמטרים לא תקינים", errors=[e["msg"] for e in exc.errors()])
    return tool.func(parsed, ctx)
