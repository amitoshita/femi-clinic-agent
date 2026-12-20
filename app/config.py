"""All configuration in one place, read from .env."""
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
LLM_API_KEY = os.getenv("LLM_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
DB_PATH = os.getenv("DB_PATH", "clinic.db")
PORT = int(os.getenv("PORT", "8000"))

TIMEZONE = ZoneInfo("Asia/Jerusalem")
CLINIC_PHONE = "09-7654321"  # fake
SLOT_MINUTES = 30
BOOKING_HORIZON_DAYS = 30  # how far ahead patients may book
MAX_AGENT_STEPS = 6  # guard against endless tool-call loops


def now() -> datetime:
    """Current clinic-local time as a naive datetime (all DB times are naive local)."""
    return datetime.now(TIMEZONE).replace(tzinfo=None, second=0, microsecond=0)


def timestamp() -> str:
    """Clinic-local timestamp with seconds, used for messages and logs: '2026-12-20T14:03:27'."""
    return datetime.now(TIMEZONE).replace(tzinfo=None).isoformat(timespec="seconds")
