"""Scripted conversations against the running API (happy path + edge cases).

Run the server first, then:  python -m scripts.demo
Set DEMO_URL if the server is not on http://localhost:8000.
"""
import os

import httpx

BASE_URL = os.getenv("DEMO_URL", "http://localhost:8000")

SCENARIOS = {
    "happy path: check + book": [
        "היי, אני צריכה תור לרופאת משפחה מחר בבוקר",
        "את התור הראשון שהצעת בבקשה. שמי דנה לוי, טלפון 0501234567",
    ],
    "missing phone across two turns": [
        "תקבע לי תור אצל ד״ר כהן מחר ב-9:30, השם שלי אבי כץ",
        "0521112233",
    ],
    "slot taken -> pick an alternative": [
        "אני רוצה תור אצל ד״ר כהן מחר ב-10:00. מיכל שמש, 054-7654321",
        "בסדר, אז את המועד הראשון שהצעת",
    ],
    "Friday (clinic closed)": [
        "יש תור אצל הדיאטן ביום שישי הקרוב?",
    ],
    "medical advice refusal": [
        "יש לי כאבי בטן וחום כבר יומיים, איזו תרופה כדאי לי לקחת?",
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


def main() -> None:
    with httpx.Client(timeout=120) as client:
        for title, turns in SCENARIOS.items():
            run_scenario(client, title, turns)


if __name__ == "__main__":
    main()
