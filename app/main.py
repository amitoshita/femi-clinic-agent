"""FastAPI app: chat API (+ chat page and admin dashboard in later milestones)."""
from fastapi import FastAPI
from pydantic import BaseModel

from app.agent import run_agent
from app.config import PORT
from app.db import init_db

app = FastAPI(title="מרפאת השרון - booking agent")
init_db()


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    message: str


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str


@app.post("/api/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    # Plain `def` (not async): FastAPI runs it in a thread pool, so the blocking LLM call is fine.
    conversation_id, reply = run_agent(request.conversation_id, request.message)
    return ChatResponse(conversation_id=conversation_id, reply=reply)


if __name__ == "__main__":  # python -m app.main  (port from .env)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=PORT)
