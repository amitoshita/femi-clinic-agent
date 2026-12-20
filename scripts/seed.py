"""Reset the DB and fill it with fake clinic data.

Run:  python -m scripts.seed
Also called by POST /api/dev/reset.
"""
import random
from datetime import timedelta

from app.config import now
from app.db import get_conn, init_db
from app.tools import working_slots

SUN, MON, TUE, WED, THU = 6, 0, 1, 2, 3  # Python weekday numbers

PRACTITIONERS = [
    # id, name, specialty, [(weekday, start, end), ...]
    (1, "ד״ר יעל כהן", "רופאת משפחה",
     [(d, "08:00", "13:00") for d in (SUN, MON, TUE, WED, THU)] + [(MON, "16:00", "19:00"), (WED, "16:00", "19:00")]),
    (2, "ד״ר אבי לוי", "רופא ילדים",
     [(d, "09:00", "14:00") for d in (SUN, TUE, THU)]),
    (3, "נועה מזרחי", "פיזיותרפיה",
     [(MON, "08:00", "15:00"), (WED, "08:00", "15:00"), (THU, "12:00", "18:00")]),
    (4, "רון אברהם", "דיאטן",
     [(TUE, "10:00", "16:00"), (THU, "08:00", "12:00")]),
]

FAKE_PATIENTS = [
    ("משה ישראלי", "050-1111111"), ("שרה גולן", "052-2222222"), ("דוד ברק", "054-3333333"),
    ("רחל אדלר", "053-4444444"), ("יוסי פרץ", "058-5555555"), ("מיכל שמש", "050-6666666"),
]


def seed() -> None:
    with get_conn() as conn:
        for table in ("action_logs", "messages", "conversations", "appointments", "working_hours", "practitioners"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
    init_db()

    rng = random.Random(42)  # fixed seed -> same data every reset
    today = now().replace(hour=0, minute=0)
    created = now().isoformat(timespec="seconds")

    with get_conn() as conn:
        for pid, name, specialty, hours in PRACTITIONERS:
            conn.execute("INSERT INTO practitioners (id, name, specialty) VALUES (?, ?, ?)", (pid, name, specialty))
            conn.executemany(
                "INSERT INTO working_hours (practitioner_id, weekday, start_time, end_time) VALUES (?, ?, ?, ?)",
                [(pid, wd, s, e) for wd, s, e in hours],
            )

        bookings = set()
        for i in range(1, 15):
            day = (today + timedelta(days=i)).date()
            for pid, *_ in PRACTITIONERS:
                for slot in working_slots(conn, pid, day):
                    # Predictable demo case: Dr. Cohen's 10:00 is always taken; plus ~15% random bookings.
                    if (pid == 1 and slot.hour == 10 and slot.minute == 0) or rng.random() < 0.15:
                        bookings.add((pid, slot))

        for pid, slot in sorted(bookings):
            patient_name, phone = rng.choice(FAKE_PATIENTS)
            conn.execute(
                "INSERT INTO appointments (practitioner_id, patient_name, patient_phone, start_time, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (pid, patient_name, phone, slot.isoformat(timespec="minutes"), created),
            )
    print(f"Seeded {len(PRACTITIONERS)} practitioners and {len(bookings)} appointments.")


if __name__ == "__main__":
    seed()
