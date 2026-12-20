"""The agent's tools: business actions over the clinic DB.

Every tool takes a validated Pydantic args object and returns the same shape:
    {"status": "success" | "failed" | "needs_info", "message": <Hebrew text>, "data": {...}}
("error" is added by the executor when a tool crashes.)

Business rules are enforced HERE, in code, not only in the prompt.

To add a tool: write an args model + a function, then add one entry to TOOLS at the bottom.
"""
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Callable

from pydantic import BaseModel, ConfigDict, Field

from app.config import BOOKING_HORIZON_DAYS, SLOT_MINUTES, TIMEZONE, now
from app.db import get_conn

CLOSED_WEEKDAYS = {4, 5}  # Friday, Saturday
HEB_DAYS = ["שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת", "ראשון"]  # indexed by date.weekday()
FIELD_LABELS = {"patient_name": "שם מלא", "patient_phone": "טלפון נייד", "practitioner_id": "מטפל", "start_time": "מועד",
                "patient_confirmation": "אישור המטופל למועד"}


@dataclass
class ToolContext:
    """Server-side facts passed to tools. Unlike tool arguments, the LLM cannot change these."""
    conversation_text: str | None = None  # everything the patient typed or was shown; None = not called from a chat


class ToolArgs(BaseModel):
    """Base for all tool argument models. Some providers send numbers where we expect strings
    (practitioner id 1, a phone as an int), so coerce them instead of rejecting the call."""
    model_config = ConfigDict(coerce_numbers_to_str=True)


def result(status: str, message: str, **data) -> dict:
    return {"status": status, "message": message, "data": data}


# ---------- small helpers ----------

def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="minutes")


def fmt_day(d: date) -> str:
    """Human-friendly Hebrew date, e.g. 'יום שלישי 22/12'."""
    return f"יום {HEB_DAYS[d.weekday()]} {d:%d/%m}"


def fmt(dt: datetime) -> str:
    """Human-friendly Hebrew date+time, e.g. 'יום שלישי 22/12 10:30'."""
    return f"{fmt_day(dt)} {dt:%H:%M}"


def last_bookable_day() -> date:
    return now().date() + timedelta(days=BOOKING_HORIZON_DAYS)


def parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def parse_datetime(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo:  # the LLM sometimes adds an offset; convert to clinic-local
        dt = dt.astimezone(TIMEZONE)
    return dt.replace(tzinfo=None)


def parse_time(value: str) -> time | None:
    try:
        return time.fromisoformat(value.strip())
    except ValueError:
        return None


def normalize_phone(raw: str) -> str | None:
    """Accept 050-1234567 / 0501234567 / +972501234567 -> '050-1234567'. None if not an Israeli mobile."""
    digits = re.sub(r"[\s\-()]", "", raw or "")
    if digits.startswith("+972"):
        digits = "0" + digits[4:]
    elif digits.startswith("972"):
        digits = "0" + digits[3:]
    if not re.fullmatch(r"05\d{8}", digits):
        return None
    return f"{digits[:3]}-{digits[3:]}"


# ---------- practitioners & slots ----------

def all_practitioners(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT id, name, specialty FROM practitioners ORDER BY id")]


def _words(text: str) -> list[str]:
    text = re.sub(r"ד[\"״׳']ר", " ", text)  # drop the 'Dr.' title
    return [w for w in re.findall(r"\w+", text) if len(w) >= 3]


def match_practitioners(conn, query: str) -> list[dict]:
    """Find practitioners by id, name or specialty.

    Fuzzy on purpose but simple: words are compared by their first 4 letters, so
    'פיזיותרפיסטית' matches 'פיזיותרפיה' and 'רופא' matches 'רופאת'.
    Candidates are ranked by how many query words they match; only the top score wins.
    'רופא ילדים' -> pediatrician only (2 matches vs 1). A real tie ('רופא') returns both.
    """
    practitioners = all_practitioners(conn)
    query = query.strip()
    if query.isdigit():
        return [p for p in practitioners if p["id"] == int(query)]

    def score(p):
        haystack = _words(p["name"] + " " + p["specialty"])
        return sum(any(w[:4] == h[:4] for h in haystack) for w in _words(query))

    scores = [(score(p), p) for p in practitioners]
    best = max(s for s, _ in scores)
    return [p for s, p in scores if s == best] if best > 0 else []


def working_slots(conn, practitioner_id: int, day: date) -> list[datetime]:
    """All slot start times the practitioner works on that day (booked or not)."""
    rows = conn.execute(
        "SELECT start_time, end_time FROM working_hours WHERE practitioner_id = ? AND weekday = ?",
        (practitioner_id, day.weekday()),
    )
    slots = []
    for row in rows:
        t = datetime.combine(day, time.fromisoformat(row["start_time"]))
        end = datetime.combine(day, time.fromisoformat(row["end_time"]))
        while t < end:
            slots.append(t)
            t += timedelta(minutes=SLOT_MINUTES)
    return slots


def free_slots(conn, practitioner_id: int, day: date) -> list[datetime]:
    booked = {
        r["start_time"]
        for r in conn.execute(
            "SELECT start_time FROM appointments WHERE practitioner_id = ? AND start_time LIKE ?",
            (practitioner_id, f"{day.isoformat()}%"),
        )
    }
    current = now()
    return [s for s in working_slots(conn, practitioner_id, day) if s > current and iso(s) not in booked]


def nearest_free_slots(conn, practitioners: list[dict], around: datetime, limit: int = 3) -> list[dict]:
    """Up to `limit` free slots closest to `around` (same day onwards, within the booking horizon).
    A past `around` is moved to now, so later slots today come first."""
    around = max(around, now())
    around = min(around, datetime.combine(last_bookable_day(), time.max))  # don't search beyond the horizon
    candidates = []
    day = max(around.date(), now().date())
    while day <= last_bookable_day():
        for p in practitioners:
            candidates += [(slot, p) for slot in free_slots(conn, p["id"], day)]
        day += timedelta(days=1)
    closest = sorted(candidates, key=lambda c: abs(c[0] - around))[:limit]
    return [
        {"practitioner_id": p["id"], "practitioner_name": p["name"], "start_time": iso(slot), "display": fmt(slot)}
        for slot, p in sorted(closest, key=lambda c: c[0])
    ]


def slot_problem(conn, practitioner: dict, start: datetime) -> str | None:
    """Why this slot can't be booked, or None if it can."""
    if start <= now():
        return "המועד המבוקש כבר עבר"
    if start.date() > last_bookable_day():
        return f"ניתן לקבוע תורים עד {BOOKING_HORIZON_DAYS} יום מראש"
    if start.weekday() in CLOSED_WEEKDAYS:
        return "המרפאה סגורה בימי שישי ושבת"
    if start.minute % SLOT_MINUTES or start.second:
        return "תורים נקבעים בחלונות של 30 דקות (למשל 10:00 או 10:30)"
    if start not in working_slots(conn, practitioner["id"], start.date()):
        hours = hours_text(conn, practitioner["id"], start.weekday())
        return (f"אין ל{practitioner['name']} קבלת קהל במועד הזה. "
                + (f"שעות הקבלה ב{fmt_day(start.date())}: {hours}" if hours else f"ימי הקבלה: {hours_text(conn, practitioner['id'])}"))
    taken = conn.execute(
        "SELECT 1 FROM appointments WHERE practitioner_id = ? AND start_time = ?", (practitioner["id"], iso(start))
    ).fetchone()
    if taken:
        return "התור הזה כבר תפוס"
    return None


def hours_text(conn, practitioner_id: int, weekday: int | None = None) -> str:
    """Working hours as Hebrew text, Sunday first: 'ראשון 09:00-14:00, שלישי 09:00-14:00'.
    With `weekday`, only that day and without the day name: '08:00-13:00, 16:00-19:00'."""
    rows = conn.execute(
        "SELECT weekday, start_time, end_time FROM working_hours WHERE practitioner_id = ?", (practitioner_id,)
    ).fetchall()
    rows = [r for r in rows if weekday is None or r["weekday"] == weekday]
    rows.sort(key=lambda r: ((r["weekday"] + 1) % 7, r["start_time"]))  # Israeli week: Sunday first
    day = (lambda r: "") if weekday is not None else (lambda r: HEB_DAYS[r["weekday"]] + " ")
    return ", ".join(f"{day(r)}{r['start_time']}-{r['end_time']}" for r in rows)


# ---------- tool 0 (helper): list_practitioners ----------

class ListPractitionersArgs(ToolArgs):
    pass


def list_practitioners(args: ListPractitionersArgs, ctx: ToolContext | None = None) -> dict:
    with get_conn() as conn:
        practitioners = all_practitioners(conn)
        for p in practitioners:
            p["working_hours"] = hours_text(conn, p["id"])
    return result("success", f"{len(practitioners)} מטפלים במרפאה", practitioners=practitioners)


# ---------- tool 1: check_availability ----------

class CheckAvailabilityArgs(ToolArgs):
    practitioner_or_specialty: str = Field(
        description="Practitioner name, specialty (e.g. 'רופא ילדים') or practitioner id")
    date: str = Field(description="Date to check, YYYY-MM-DD")
    time_from: str = Field("", description="Optional earliest time, HH:MM")
    time_to: str = Field("", description="Optional latest time, HH:MM")


def check_availability(args: CheckAvailabilityArgs, ctx: ToolContext | None = None) -> dict:
    day = parse_date(args.date)
    if day is None:
        return result("failed", "תאריך לא תקין (נדרש YYYY-MM-DD)")
    t_from = parse_time(args.time_from) if args.time_from else time.min
    t_to = parse_time(args.time_to) if args.time_to else time.max
    if t_from is None or t_to is None:
        return result("failed", "שעה לא תקינה (נדרש HH:MM)")
    if t_from > t_to:
        return result("failed", "טווח שעות לא תקין: שעת ההתחלה אחרי שעת הסיום")

    with get_conn() as conn:
        matches = match_practitioners(conn, args.practitioner_or_specialty)
        if not matches:
            return result("failed", f"לא נמצא מטפל או תחום בשם '{args.practitioner_or_specialty}'",
                          valid_options=all_practitioners(conn))

        around = datetime.combine(day, t_from)
        # Name for the dashboard summary when the query resolved to a single practitioner.
        name = {"practitioner_name": matches[0]["name"]} if len(matches) == 1 else {}
        if day < now().date() or day > last_bookable_day():
            reason = "התאריך כבר עבר" if day < now().date() else f"ניתן לקבוע תורים עד {BOOKING_HORIZON_DAYS} יום מראש"
            return result("failed", reason, **name, alternatives=nearest_free_slots(conn, matches, around))

        found = []
        for p in matches:
            slots = [s for s in free_slots(conn, p["id"], day) if t_from <= s.time() <= t_to]
            if slots:
                found.append({"practitioner_id": p["id"], "practitioner_name": p["name"],
                              "specialty": p["specialty"], "slots": [iso(s) for s in slots]})
        count = sum(len(f["slots"]) for f in found)
        if found:
            return result("success", f"נמצאו {count} תורים פנויים ב{fmt_day(day)}",
                          **name, practitioners=found, slots_found=count)

        # The query worked, there is just nothing free -> success with the precise reason + alternatives.
        reason = _empty_reason(conn, matches, day, t_from, t_to)
        return result("success", f"{reason}. אלה המועדים הפנויים הקרובים.", **name, practitioners=[], slots_found=0,
                      alternatives=nearest_free_slots(conn, matches, around))


def _empty_reason(conn, practitioners: list[dict], day: date, t_from: time, t_to: time) -> str:
    """Why a valid query found nothing. Same order as slot_problem(): closed / passed / not working / taken."""
    if day.weekday() in CLOSED_WEEKDAYS:
        return "המרפאה סגורה בימי שישי ושבת"
    in_window = [s for p in practitioners for s in working_slots(conn, p["id"], day) if t_from <= s.time() <= t_to]
    if not in_window:
        if len(practitioners) > 1:
            return "אין קבלת קהל בשעות שביקשת ביום הזה"
        p = practitioners[0]
        if not working_slots(conn, p["id"], day):
            return f"אין ל{p['name']} קבלת קהל ב{fmt_day(day)}. ימי הקבלה: {hours_text(conn, p['id'])}"
        return f"אין ל{p['name']} קבלת קהל בשעות שביקשת. שעות הקבלה ב{fmt_day(day)}: {hours_text(conn, p['id'], day.weekday())}"
    if all(s <= now() for s in in_window):
        return "השעות שביקשת היום כבר עברו"
    return "כל התורים בשעות שביקשת תפוסים"


# ---------- tool 2: book_appointment ----------

class BookAppointmentArgs(ToolArgs):
    practitioner_id: int = Field(description="Practitioner id (from list_practitioners / check_availability)")
    start_time: str = Field(description="Slot start, local time, YYYY-MM-DDTHH:MM")
    patient_name: str = Field("", description="Patient full name, as given by the user")
    patient_phone: str = Field("", description="Patient mobile phone, as given by the user")


def book_appointment(args: BookAppointmentArgs, ctx: ToolContext | None = None) -> dict:
    start = parse_datetime(args.start_time)
    if start is None:
        return result("failed", "מועד לא תקין (נדרש YYYY-MM-DDTHH:MM)")

    with get_conn() as conn:
        practitioner = next((p for p in all_practitioners(conn) if p["id"] == args.practitioner_id), None)
        if practitioner is None:
            return result("failed", "מטפל לא קיים", valid_options=all_practitioners(conn))

        # 1) Is the slot bookable at all? (no point asking for a phone number for a taken slot)
        problem = slot_problem(conn, practitioner, start)
        if problem:
            return result("failed", problem, practitioner_name=practitioner["name"],
                          alternatives=nearest_free_slots(conn, [practitioner], start))

        # 2) Did the patient ask for / see this exact time? The LLM must not pick a substitute on its own.
        if ctx and ctx.conversation_text is not None and not _time_mentioned(start, ctx.conversation_text):
            return result("needs_info", f"יש לוודא מול המטופל שהמועד {fmt(start)} מתאים, לפני הקביעה",
                          missing_fields=["patient_confirmation"], practitioner_name=practitioner["name"])

        # 3) Do we have valid patient details?
        name = args.patient_name.strip()
        phone = normalize_phone(args.patient_phone)
        problems = {}
        if len(name) < 2:
            problems["patient_name"] = "חסר שם מלא"
        if phone is None:
            problems["patient_phone"] = "חסר מספר נייד" if not args.patient_phone.strip() else "מספר נייד לא תקין (למשל 050-1234567)"
        if problems:
            return result("needs_info", "חסרים פרטים לקביעת התור: " + ", ".join(problems.values()),
                          missing_fields=list(problems), practitioner_name=practitioner["name"])

        # 4) Book. The UNIQUE constraint catches a race between the check above and this insert.
        try:
            cursor = conn.execute(
                "INSERT INTO appointments (practitioner_id, patient_name, patient_phone, start_time, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (practitioner["id"], name, phone, iso(start), now().isoformat(timespec="seconds")),
            )
        except sqlite3.IntegrityError:
            return result("failed", "התור נתפס זה עתה", practitioner_name=practitioner["name"],
                          alternatives=nearest_free_slots(conn, [practitioner], start))

    return result("success", f"התור נקבע: {name} אצל {practitioner['name']}, {fmt(start)}",
                  appointment_id=cursor.lastrowid, practitioner_name=practitioner["name"],
                  start_time=iso(start), patient_name=name, patient_phone=phone)


HOUR_WORDS = {1: "אחת", 2: "שתיים", 3: "שלוש", 4: "ארבע", 5: "חמש", 6: "שש", 7: "שבע", 8: "שמונה",
              9: "תשע", 10: "עשר", 11: "אחת עשרה", 12: "שתיים עשרה"}


def _time_mentioned(start: datetime, text: str) -> bool:
    """Did the patient type, or get shown, this time? Accepts '09:30', '9:30', 'ב-10', 'בעשר', 'בעשר וחצי'.

    Anything we don't recognise returns False, which is safe: the agent just asks the patient to confirm.
    """
    if f"{start:%H:%M}" in text or re.search(rf"(?<!\d){start.hour}:{start:%M}", text):
        return True
    if start.minute not in (0, 30):
        return False
    h12 = start.hour % 12 or 12
    hour = (rf"(?:ב-?|בשעה\s*|ל-?)(?:{start.hour}|{h12})(?![\d:/.])"         # "ב-10", "בשעה 14"
            rf"|(?<![^\s\-])[בל]?{HOUR_WORDS[h12]}(?!\s*עשרה)(?!\w)")       # "בעשר", "בשתיים עשרה"
    half = r"\s*וחצי"
    pattern = rf"(?:{hour}){half}" if start.minute == 30 else rf"(?:{hour})(?!{half})"
    return re.search(pattern, text) is not None


# ---------- registry: the single place the agent learns about tools ----------

@dataclass
class Tool:
    func: Callable[[BaseModel, ToolContext | None], dict]
    args_model: type[BaseModel]
    description: str
    is_business_action: bool = True  # False = read-only helper, logged but not counted as a "completed action"


TOOLS: dict[str, Tool] = {
    "list_practitioners": Tool(
        list_practitioners, ListPractitionersArgs,
        "List all clinic practitioners with id, specialty and weekly working hours.",
        is_business_action=False,
    ),
    "check_availability": Tool(
        check_availability, CheckAvailabilityArgs,
        "Find free appointment slots for a practitioner or specialty on a given date, optionally within a time range.",
    ),
    "book_appointment": Tool(
        book_appointment, BookAppointmentArgs,
        "Book an appointment. Requires practitioner_id, start_time, patient full name and Israeli mobile phone. "
        "start_time must be exactly the time the patient asked for or explicitly agreed to - never a substitute you chose.",
    ),
}


def openai_tool_specs() -> list[dict]:
    """Registry -> the `tools` list the OpenAI-compatible API expects."""
    specs = []
    for name, tool in TOOLS.items():
        schema = tool.args_model.model_json_schema()
        schema.pop("title", None)
        specs.append({"type": "function", "function": {"name": name, "description": tool.description, "parameters": schema}})
    return specs
