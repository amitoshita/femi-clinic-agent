"""FastAPI app: chat API, admin API, and the two HTML pages."""
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.action_log import get_actions, get_metrics
from app.agent import run_agent
from app.config import PORT
from app.db import conversation_exists, get_conn, init_db
from app.tools import normalize_phone

STATIC = Path(__file__).parent.parent / "static"

app = FastAPI(title="מרפאת השרון - booking agent")
init_db()
with get_conn() as conn:
    has_data = conn.execute("SELECT 1 FROM practitioners").fetchone() is not None
if not has_data:  # first run without `python -m scripts.seed`
    from scripts.seed import seed

    seed()


# ---------- pages ----------

@app.get("/", include_in_schema=False)
def chat_page():
    return FileResponse(STATIC / "chat.html")


@app.get("/admin", include_in_schema=False)
def admin_page():
    return FileResponse(STATIC / "admin.html")


# ---------- chat ----------

class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str = Field(min_length=1, max_length=2000)  # empty/huge input never reaches the LLM


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    # Plain `def` (not async): FastAPI runs it in a thread pool, so the blocking LLM call is fine.
    if request.conversation_id and not conversation_exists(request.conversation_id):
        # E.g. the DB was reseeded while the chat tab stayed open. Starting a fresh conversation silently
        # would answer "השנייה" with no context, so tell the client instead.
        raise HTTPException(404, "conversation not found")
    conversation_id, reply = run_agent(request.conversation_id, request.message)
    return ChatResponse(conversation_id=conversation_id, reply=reply)


# ---------- admin ----------

@app.get("/api/metrics")
def metrics() -> dict:
    return get_metrics()


@app.get("/api/actions")
def actions() -> list[dict]:
    # Logs keep real data (audit trail); the dashboard only ever sees masked phones.
    return mask_phones(get_actions())


@app.post("/api/dev/reset")
def reset() -> dict:
    from scripts.seed import seed  # dev-only helper

    seed()
    return {"ok": True}


PHONE_RE = re.compile(r"(?:\+?972[\s-]?|0)5\d(?:[\s-]?\d){7}")


def mask_phones(value):
    """Recursively replace Israeli mobile numbers in any string: 0501234567 -> 050-***-4567."""
    if isinstance(value, str):
        def mask(match):
            phone = normalize_phone(match.group())
            return f"{phone[:3]}-***-{phone[-4:]}" if phone else match.group()
        return PHONE_RE.sub(mask, value)
    if isinstance(value, list):
        return [mask_phones(v) for v in value]
    if isinstance(value, dict):
        return {k: mask_phones(v) for k, v in value.items()}
    return value


if __name__ == "__main__":  # python -m app.main  (port from .env)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=PORT)
