"""The agent loop, written by hand (no framework).

    load history -> [system prompt + history + new user message]
    loop (max MAX_AGENT_STEPS):
        call LLM with tool schemas
        no tool calls?  -> that's the reply, done
        tool calls?     -> run each via the executor, append results, loop again

Every message (user, assistant, tool) is saved to SQLite, so conversations survive restarts.
"""
import json
import time
import uuid

import openai
from openai import OpenAI

from app import db
from app.action_log import log_action
from app.config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL, MAX_AGENT_STEPS, timestamp
from app.executor import execute_tool
from app.prompts import build_system_prompt
from app.tools import ListPractitionersArgs, ToolContext, list_practitioners, openai_tool_specs, result

FRIENDLY_ERROR = "מצטערים, נתקלנו בתקלה זמנית. אפשר לנסות שוב בעוד רגע או להתקשר למרפאה."

# max_retries=0: we do our own single, visible retry below.
client = OpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY or "missing", max_retries=0, timeout=30)


def run_agent(conversation_id: str | None, user_text: str) -> tuple[str, str]:
    """Handle one user turn. Returns (conversation_id, reply)."""
    if conversation_id is None:  # an unknown id is rejected in main.py, never silently replaced
        conversation_id = str(uuid.uuid4())
        db.create_conversation(conversation_id, timestamp())

    history = db.load_messages(conversation_id)
    user_message = {"role": "user", "content": user_text}
    _save(conversation_id, user_message)

    # The practitioner list goes into the prompt (not a logged action - it's context, like the date).
    practitioners = list_practitioners(ListPractitionersArgs())["data"]["practitioners"]
    messages = [{"role": "system", "content": build_system_prompt(practitioners)}, *history, user_message]
    ctx = ToolContext(conversation_text=_visible_text(messages))

    for _ in range(MAX_AGENT_STEPS):
        try:
            response = _call_llm(messages)
        except Exception as exc:
            return conversation_id, _agent_error(conversation_id, user_text, f"LLM API error: {type(exc).__name__}: {exc}")

        reply = response.choices[0].message
        if not reply.tool_calls and not reply.content:
            return conversation_id, _agent_error(conversation_id, user_text, "LLM returned an empty reply")
        # model_dump keeps provider-specific fields (Gemini's thought signatures) that must be sent back as-is.
        assistant_message = reply.model_dump(exclude_none=True)
        messages.append(assistant_message)
        _save(conversation_id, assistant_message)

        if not reply.tool_calls:
            return conversation_id, reply.content

        # The model may request several tools at once; answer each one, matched by its tool_call_id.
        for call in reply.tool_calls:
            outcome = execute_tool(call.function.name, call.function.arguments,
                                   conversation_id=conversation_id, user_message=user_text, ctx=ctx)
            tool_message = {"role": "tool", "tool_call_id": call.id, "content": json.dumps(outcome, ensure_ascii=False)}
            messages.append(tool_message)
            _save(conversation_id, tool_message)

    return conversation_id, _agent_error(conversation_id, user_text, f"Reached the {MAX_AGENT_STEPS}-step limit")


def _visible_text(messages: list[dict]) -> str:
    """What the patient actually typed or saw: user messages + final assistant replies (not tool traffic)."""
    return "\n".join(
        m.get("content") or "" for m in messages
        if m["role"] == "user" or (m["role"] == "assistant" and not m.get("tool_calls"))
    )


def _call_llm(messages: list[dict]):
    """One retry with a short backoff for rate limits (free tier 429s) and transient server errors."""
    retryable = (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError)
    try:
        return client.chat.completions.create(model=LLM_MODEL, messages=messages, tools=openai_tool_specs())
    except retryable:
        time.sleep(5)
        return client.chat.completions.create(model=LLM_MODEL, messages=messages, tools=openai_tool_specs())


def _agent_error(conversation_id: str, user_text: str, details: str) -> str:
    """Log an agent-level failure (not tied to a tool) and return a friendly reply.
    The log gets the technical details; the patient gets the friendly message."""
    log_action(conversation_id=conversation_id, action_type="agent_error", is_business_action=False,
               user_message=user_text, args={}, result=result("error", details, reply_to_user=FRIENDLY_ERROR),
               latency_ms=0)
    _save(conversation_id, {"role": "assistant", "content": FRIENDLY_ERROR})
    return FRIENDLY_ERROR


def _save(conversation_id: str, message: dict) -> None:
    db.save_message(conversation_id, message, timestamp())
