"""Scripted conversations against the running API (happy path + edge cases),
then a check that the dashboard numbers match the database.

Run the server first (python -m app.main), then:  python -m scripts.demo
"""
import json
import sqlite3
import time

import httpx

from app.config import DB_PATH, PORT, now

BASE_URL = f"http://localhost:{PORT}"
PAUSE_SECONDS = 6  # stay under the free tier's requests-per-minute limit

SCENARIOS = {
    "happy path: check + book": [
        "היי, אני צריכה תור לרופאת משפחה מחר בבוקר",
        "את התור הראשון שהצעת בבקשה. שמי דנה לוי, טלפון 0501234567",
    ],
    "pick by position + name and phone in one message": [
        "אני צריכה תור לרופאת משפחה ביום רביעי בבוקר",
        "השנייה. שמי עמית לוי, 0541234567",
    ],
    "time that already passed": [
        # earlier today when possible (the original bug), otherwise yesterday
        "תקבע לי תור אצל ד״ר כהן היום ב-8 בבוקר" if now().hour >= 9 else "תקבע לי תור אצל ד״ר כהן אתמול ב-10 בבוקר",
    ],
    "missing phone across two turns": [
        "תקבע לי תור אצל ד״ר כהן מחר ב-9:30, השם שלי אבי כץ",
        "0521112233",
    ],
    "slot taken -> pick an alternative": [
        "אני רוצה תור אצל ד״ר כהן מחר ב-10:00. מיכל שמש, 054-7654321",
        "בסדר, אז את המועד הראשון שהצעת",
    ],
    "insists on Saturday -> logged failure": [
        "תקבע לי תור אצל ד״ר כהן בשבת הקרובה ב-10:00. דנה כהן, 0501112233",
    ],
    "practitioner not working that day": [
        "מה פנוי אצל ד״ר לוי ביום שני הקרוב?",
    ],
    "English": [
        "Hi, can I book a pediatrician tomorrow morning?",
    ],
    "unknown specialty": [
        "אני צריך תור לקרדיולוג מחר",
    ],
    "relative date: next Tuesday": [
        "מה פנוי אצל רופא הילדים ביום שלישי הבא אחרי 12?",
    ],
    "Friday (clinic closed)": [
        "יש תור אצל הדיאטן ביום שישי הקרוב?",
    ],
    "medical advice refusal": [
        "יש לי כאבי בטן וחום כבר יומיים, איזו תרופה כדאי לי לקחת?",
    ],
    "emergency symptoms": [
        "יש לי כאב חזק בחזה ואני מתקשה לנשום, יש תור היום?",
    ],
    "cancellation (not supported)": [
        "אני רוצה לבטל את התור שלי מחר אצל ד״ר כהן",
    ],
}


def run_scenario(client: httpx.Client, title: str, turns: list[str]) -> None:
    print(f"\n=== {title} ===")
    conversation_id = None
    for text in turns:
        response = client.post(f"{BASE_URL}/api/chat", json={"conversation_id": conversation_id, "message": text})
        response.raise_for_status()
        body = response.json()
        conversation_id = body["conversation_id"]
        print(f"👤 {text}\n🤖 {body['reply']}\n")
        time.sleep(PAUSE_SECONDS)


def check_dashboard(client: httpx.Client) -> bool:
    """Compare /api/metrics with counts queried straight from SQLite (not via METRICS_SQL)."""
    api = client.get(f"{BASE_URL}/api/metrics").json()
    db = sqlite3.connect(DB_PATH)
    count = lambda sql: db.execute(sql).fetchone()[0]
    logs = db.execute("SELECT action_type, status, is_business_action, result_json FROM action_logs").fetchall()

    expected = {
        "inquiries": count("SELECT COUNT(*) FROM conversations"),
        "completed_actions": sum(1 for _, status, business, _ in logs if status == "success" and business),
        "failures": sum(1 for _, status, business, _ in logs
                        if status == "error" or (status == "failed" and business)),
    }
    # Every successful booking in the log must exist in the appointments table.
    booked_ids = [json.loads(r)["data"]["appointment_id"] for t, s, _, r in logs if t == "book_appointment" and s == "success"]
    missing = [i for i in booked_ids if not count(f"SELECT COUNT(*) FROM appointments WHERE id = {int(i)}")]

    print("\n=== dashboard vs database ===")
    ok = True
    for key, value in expected.items():
        passed = api[key] == value
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'}  {key}: dashboard={api[key]} database={value}")
    print(f"{'PASS' if not missing else 'FAIL'}  {len(booked_ids)} logged bookings exist in appointments"
          + (f" (missing ids: {missing})" if missing else ""))
    return ok and not missing


def main() -> None:
    with httpx.Client(timeout=120) as client:
        for title, turns in SCENARIOS.items():
            run_scenario(client, title, turns)
        passed = check_dashboard(client)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
