"""Call every tool directly (no LLM) through the executor, one case per business rule.

Run:  python -m scripts.smoke_tools      (reseeds the DB first)
"""
from datetime import timedelta

from app import tools
from app.config import BOOKING_HORIZON_DAYS, now
from app.db import get_conn
from app.executor import execute_tool
from app.tools import CLOSED_WEEKDAYS, TOOLS, ToolContext, normalize_phone
from scripts.seed import seed


def next_day(predicate):
    day = now().date() + timedelta(days=1)
    while not predicate(day):
        day += timedelta(days=1)
    return day


def run(label, tool, args, ctx=None):
    out = execute_tool(tool, args, conversation_id="smoke", user_message=label, ctx=ctx)
    print(f"[{out['status']:<10}] {label}\n             -> {out['message']}")
    if alts := out["data"].get("alternatives"):
        print("             alternatives:", ", ".join(f"{a['practitioner_name']} {a['display']}" for a in alts))
    return out


def main():
    seed()
    work_day = next_day(lambda d: d.weekday() not in CLOSED_WEEKDAYS)
    friday = next_day(lambda d: d.weekday() == 4)
    past_day = now().date() - timedelta(days=1)
    far_day = now().date() + timedelta(days=BOOKING_HORIZON_DAYS + 5)

    print("\n== phone normalization ==")
    for raw in ("050-1234567", "0501234567", "+972501234567", "050 123 4567", "12345", "031234567"):
        print(f"  {raw!r:>18} -> {normalize_phone(raw)}")

    print("\n== list_practitioners (helper) ==")
    run("list practitioners", "list_practitioners", {})

    print("\n== check_availability ==")
    cohen = run(f"Dr. Cohen on {work_day}", "check_availability",
                {"practitioner_or_specialty": "ד\"ר כהן", "date": work_day.isoformat()})
    run("specialty 'פיזיותרפיסטית' (fuzzy match)", "check_availability",
        {"practitioner_or_specialty": "פיזיותרפיסטית", "date": work_day.isoformat()})
    print("  ranking (match_practitioners):")
    with get_conn() as conn:
        for query in ("רופא ילדים", "רופאת משפחה", "ד\"ר לוי", "דיאטנית", "רופא"):
            print(f"    {query!r:>14} -> {[p['name'] for p in tools.match_practitioners(conn, query)]}")
    run("unknown specialty 'קרדיולוג'", "check_availability",
        {"practitioner_or_specialty": "קרדיולוג", "date": work_day.isoformat()})
    run(f"Friday {friday} (clinic closed)", "check_availability",
        {"practitioner_or_specialty": "רופאת משפחה", "date": friday.isoformat()})
    run("pediatrician 15:00-17:00 (outside hours -> no slots)", "check_availability",
        {"practitioner_or_specialty": "רופא ילדים", "date": work_day.isoformat(), "time_from": "15:00", "time_to": "17:00"})
    if now().hour >= 1:
        out = run(f"today, window already passed (00:00-{now().hour - 1:02d}:00)", "check_availability",
                  {"practitioner_or_specialty": "כהן", "date": now().date().isoformat(),
                   "time_from": "00:00", "time_to": f"{now().hour - 1:02d}:00"})
        first = out["data"]["alternatives"][0]["start_time"]
        print(f"             first alternative {first} is after now: {first > tools.iso(now())}")
    run("inverted time range 14:00-10:00", "check_availability",
        {"practitioner_or_specialty": "כהן", "date": work_day.isoformat(), "time_from": "14:00", "time_to": "10:00"})
    run("numbers instead of strings (some providers send practitioner 1 as int)", "check_availability",
        {"practitioner_or_specialty": 1, "date": work_day.isoformat()})
    run(f"past date {past_day}", "check_availability",
        {"practitioner_or_specialty": "כהן", "date": past_day.isoformat()})

    print("\n== book_appointment ==")
    free = cohen["data"]["practitioners"][0]["slots"]
    taken = f"{work_day.isoformat()}T10:00"
    run("happy path, phone as +972", "book_appointment",
        {"practitioner_id": 1, "start_time": free[0], "patient_name": "דנה לוי", "patient_phone": "+972501234567"})
    run("same slot again (now taken)", "book_appointment",
        {"practitioner_id": 1, "start_time": free[0], "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run("seeded taken slot 10:00", "book_appointment",
        {"practitioner_id": 1, "start_time": taken, "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run("missing phone", "book_appointment",
        {"practitioner_id": 1, "start_time": free[1], "patient_name": "אבי כץ"})
    run("invalid phone + missing name", "book_appointment",
        {"practitioner_id": 1, "start_time": free[1], "patient_phone": "12345"})
    run("missing practitioner_id (Pydantic)", "book_appointment",
        {"start_time": free[1], "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run("in the past", "book_appointment",
        {"practitioner_id": 1, "start_time": f"{past_day.isoformat()}T09:00", "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run("Friday", "book_appointment",
        {"practitioner_id": 1, "start_time": f"{friday.isoformat()}T09:00", "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run("outside working hours 20:00", "book_appointment",
        {"practitioner_id": 1, "start_time": f"{work_day.isoformat()}T20:00", "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run("not on the 30-min grid 09:15", "book_appointment",
        {"practitioner_id": 1, "start_time": f"{work_day.isoformat()}T09:15", "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run(f"beyond {BOOKING_HORIZON_DAYS} days", "book_appointment",
        {"practitioner_id": 1, "start_time": f"{far_day.isoformat()}T09:00", "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    run("unknown practitioner_id 99", "book_appointment",
        {"practitioner_id": 99, "start_time": free[1], "patient_name": "אבי כץ", "patient_phone": "0521112233"})

    print("\n== confirmation guard: only book a time the patient asked for or was shown ==")
    asked_10 = ToolContext(conversation_text="אני רוצה תור מחר ב-10:00")
    run("patient asked 10:00, LLM tries a substitute", "book_appointment",
        {"practitioner_id": 1, "start_time": free[2], "patient_name": "מיכל שמש", "patient_phone": "0547654321"}, ctx=asked_10)
    hour, minute = int(free[2][11:13]), free[2][14:16]
    asked_short = ToolContext(conversation_text=f"אפשר ב-{hour}:{minute}?")
    run(f"patient typed '{hour}:{minute}' (no leading zero)", "book_appointment",
        {"practitioner_id": 1, "start_time": free[2], "patient_name": "מיכל שמש", "patient_phone": "0547654321"}, ctx=asked_short)

    # Times in words. Free slots are re-read, since the bookings above took some.
    with get_conn() as conn:
        open_slots = [s for s in tools.free_slots(conn, 1, work_day)]
    half, other_half = [s for s in open_slots if s.minute == 30][:2]
    whole = next(s for s in open_slots if s.minute == 0)
    word = lambda s: tools.HOUR_WORDS[s.hour % 12 or 12]
    for text, slot in ((f"אפשר ב{word(half)} וחצי?", half),         # words, matches -> booked
                       (f"אפשר ב{word(whole)}?", whole),            # words, matches -> booked
                       (f"אפשר ב{word(other_half)}?", other_half)):  # said X:00, LLM books X:30 -> ask first
        run(f"patient wrote '{text}', booking {slot:%H:%M}", "book_appointment",
            {"practitioner_id": 1, "start_time": tools.iso(slot), "patient_name": "רון כהן", "patient_phone": "0541234567"},
            ctx=ToolContext(conversation_text=text))

    print("\n== race condition: skip the pre-check, let UNIQUE(practitioner_id, start_time) catch it ==")
    original = tools.slot_problem
    tools.slot_problem = lambda *a: None
    run("double booking via DB constraint", "book_appointment",
        {"practitioner_id": 1, "start_time": taken, "patient_name": "אבי כץ", "patient_phone": "0521112233"})
    tools.slot_problem = original

    print("\n== executor safety net ==")
    run("unknown tool", "cancel_everything", {})
    original = TOOLS["list_practitioners"].func
    TOOLS["list_practitioners"].func = lambda args: 1 / 0
    out = run("tool raises an exception", "list_practitioners", {})
    TOOLS["list_practitioners"].func = original
    with get_conn() as conn:
        logged = conn.execute("SELECT result_json FROM action_logs ORDER BY id DESC LIMIT 1").fetchone()[0]
    print("             LLM sees:   ", out)
    print("             log stores: ", logged[:110], "...")

    print("\n== action_logs (what the dashboard will show) ==")
    with get_conn() as conn:
        rows = conn.execute("SELECT id, action_type, is_business_action, status, latency_ms, summary FROM action_logs").fetchall()
    for r in rows:
        print(f"  #{r['id']:<3} {r['action_type']:<19} biz={r['is_business_action']} {r['status']:<10} {r['latency_ms']:>4}ms  {r['summary']}")


if __name__ == "__main__":
    main()
