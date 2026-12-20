"""SQLite access: schema + a tiny connection helper. No ORM on purpose."""
import json
import sqlite3
from contextlib import contextmanager

from app.config import DB_PATH

# Times are stored as naive clinic-local ISO strings: "2026-12-22T10:30".
SCHEMA = """
CREATE TABLE IF NOT EXISTS practitioners (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    specialty   TEXT NOT NULL
);

-- weekday uses Python's convention: Monday=0 ... Sunday=6
CREATE TABLE IF NOT EXISTS working_hours (
    practitioner_id INTEGER NOT NULL REFERENCES practitioners(id),
    weekday         INTEGER NOT NULL,
    start_time      TEXT NOT NULL,   -- "08:00"
    end_time        TEXT NOT NULL    -- "13:00"
);

CREATE TABLE IF NOT EXISTS appointments (
    id              INTEGER PRIMARY KEY,
    practitioner_id INTEGER NOT NULL REFERENCES practitioners(id),
    patient_name    TEXT NOT NULL,
    patient_phone   TEXT NOT NULL,
    start_time      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (practitioner_id, start_time)   -- last line of defence against double booking
);

CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    created_at  TEXT NOT NULL
);

-- Each row is one message in OpenAI chat format, stored as JSON,
-- so the exact history (incl. tool calls) can be replayed to the LLM.
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    role            TEXT NOT NULL,    -- user | assistant | tool
    message_json    TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_logs (
    id               INTEGER PRIMARY KEY,
    conversation_id  TEXT,
    created_at       TEXT NOT NULL,
    action_type      TEXT NOT NULL,
    is_business_action INTEGER NOT NULL,  -- 0 = read-only helper (not counted in "completed actions")
    status           TEXT NOT NULL,   -- success | failed | needs_info | error
    user_message     TEXT,
    args_json        TEXT,
    result_json      TEXT,
    summary          TEXT,
    latency_ms       INTEGER
);
"""


@contextmanager
def get_conn():
    """Open a connection, commit on success, always close."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)


# ---------- conversations & messages ----------

def create_conversation(conversation_id: str, created_at: str) -> None:
    with get_conn() as conn:
        conn.execute("INSERT INTO conversations (id, created_at) VALUES (?, ?)", (conversation_id, created_at))


def conversation_exists(conversation_id: str) -> bool:
    with get_conn() as conn:
        return conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)).fetchone() is not None


def save_message(conversation_id: str, message: dict, created_at: str) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO messages (conversation_id, role, message_json, created_at) VALUES (?, ?, ?, ?)",
            (conversation_id, message["role"], json.dumps(message, ensure_ascii=False), created_at),
        )


def load_messages(conversation_id: str) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT message_json FROM messages WHERE conversation_id = ? ORDER BY id",
                            (conversation_id,)).fetchall()
    return [json.loads(r["message_json"]) for r in rows]
