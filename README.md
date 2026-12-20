# מרפאת השרון: סוכן לזימון תורים + לוח ניהול

סוכן צ'אט מבוסס LLM לזימון תורים במרפאה קטנה, ועמוד ניהול שמציג כל פעולה שהסוכן ביצע.
הסוכן מבין שפה חופשית בעברית ובאנגלית (ועונה בשפת המטופל), בודק זמינות (קריאה מה-DB) וקובע תורים (כתיבה ל-DB). כל קריאה לכלי נרשמת ביומן פעולות.

כל הנתונים פיקטיביים.

## הרצה

דרישות: Python 3.12 ו-[uv](https://docs.astral.sh/uv/) (או pip רגיל, ראו למטה). מפתח API חינמי של Gemini מ-[Google AI Studio](https://aistudio.google.com/apikey).

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install -r requirements.txt
# בלי uv:  python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt

cp .env.example .env          # ולהכניס את המפתח ב-LLM_API_KEY
python -m scripts.seed        # יוצר clinic.db עם מטפלים, שעות עבודה ותורים קיימים
python -m app.main            # השרת עולה על http://localhost:8000
```

- צ'אט: http://localhost:8000/
- לוח ניהול: http://localhost:8000/admin

בטרמינל נוסף (עם ה-venv מופעל):

```bash
python -m scripts.demo          # 14 שיחות מתוסרטות מול ה-API, ובסוף בדיקה שהמדדים בלוח תואמים ל-DB
python -m scripts.smoke_tools   # בודק את הכלים ישירות, בלי LLM (מאפס את ה-DB)
```

הגדרות ב-`.env`:

| משתנה | ברירת מחדל | הערה |
|---|---|---|
| `LLM_BASE_URL` | Gemini (OpenAI-compatible) | כל endpoint תואם OpenAI. ב-`.env.example` יש גם דוגמאות ל-Groq ו-Ollama |
| `LLM_MODEL` | `gemini-3.5-flash-lite` | ראו "בחירת מודל" למטה |
| `LLM_API_KEY` | | |
| `PORT` | `8000` | |
| `DB_PATH` | `clinic.db` | |

איפוס הנתונים: `python -m scripts.seed`, או `POST /api/dev/reset`.

## מבנה

```
app/
  main.py        FastAPI: עמודים, /api/chat, /api/metrics, /api/actions, /api/dev/reset, מיסוך טלפונים
  agent.py       לולאת הסוכן (כתובה ידנית): LLM ← כלים ← LLM, עד 6 צעדים
  prompts.py     System prompt, נבנה מחדש בכל הודעה: תאריך/שעה, לוח 14 ימים, רשימת מטפלים, כללים
  executor.py    שכבת הביצוע: ולידציה ← הרצת הכלי ← מדידת זמן ← רישום ליומן. כל קריאה לכלי עוברת כאן
  tools.py       הכלים + כל כללי העסק + ה-registry (מקום אחד שממפה שם כלי ← סכמה + פונקציה)
  action_log.py  כתיבה ליומן, תקציר עסקי בעברית, הגדרת המדדים (METRICS_SQL), שליפת הפעילות
  db.py          סכמת SQLite (sqlite3, בלי ORM) ושמירת שיחות/הודעות
  config.py      הגדרות מ-.env, אזור זמן Asia/Jerusalem
static/
  chat.html      חלון צ'אט (RTL, JS נקי, בלי build)
  admin.html     לוח ניהול: 3 מדדים + טבלת פעילות, רענון כל 3 שניות
scripts/
  seed.py        נתוני דמו: 4 מטפלים, שעות עבודה, ~50 תורים תפוסים ב-14 הימים הקרובים
  demo.py        תרחישים מול ה-API + בדיקת מדדים מול ה-DB
  smoke_tools.py בדיקת כל מקרי הקצה של הכלים בלי LLM
```

### זרימה

```mermaid
flowchart LR
    U[מטופל<br/>chat.html] -->|POST /api/chat| A[agent.py<br/>לולאת הסוכן]
    A <-->|messages + tool schemas| L[(LLM<br/>Gemini)]
    A -->|tool call| E[executor.py<br/>ולידציה, הרצה, תזמון]
    E --> T[tools.py<br/>כללי עסק]
    T <--> DB[(SQLite<br/>appointments)]
    E -->|כל קריאה, כל תוצאה| LOG[(action_logs)]
    A -->|שגיאת LLM / חריגה ממגבלת צעדים| LOG
    LOG -->|/api/metrics, /api/actions| ADM[admin.html]
```

בכל הודעה בשיחה: ה-agent טוען את ההיסטוריה מ-SQLite, בונה system prompt עם התאריך והשעה הנוכחיים ושולח ל-LLM יחד עם סכמות הכלים.
אם המודל מבקש כלים, כל קריאה עוברת דרך ה-executor, והתוצאה חוזרת למודל לפי `tool_call_id`. כשהמודל עונה בטקסט, זו התשובה למטופל.


## סטטוסים ומדדים

| סטטוס | משמעות |
|---|---|
| `success` | הפעולה הצליחה. בדיקת זמינות בלי תורים פנויים היא success: השאילתה עבדה, ומוחזרות סיבה מדויקת (סגור / השעה עברה / אין קבלה בשעות האלה / הכול תפוס) וחלופות החל מעכשיו |
| `failed` | כלל עסקי מנע את הפעולה (תור תפוס, שבת, מטפל לא קיים...). מוחזרות סיבה וחלופות |
| `needs_info` | חסר מידע מהמטופל (טלפון, שם, אישור לשעה). הסוכן שואל. **לא נחשב כשל** |
| `error` | תקלה: חריגה בכלי, כלי לא מוכר, שגיאת LLM/API, או חריגה ממגבלת 6 הצעדים (`agent_error`) |

המדדים מוגדרים במקום אחד, `METRICS_SQL` ב-`app/action_log.py`:

- **פניות** = מספר השיחות.
- **פעולות שהושלמו** = `status = 'success'` וגם `is_business_action = 1` (בלי כלי העזר).
- **כשלים** = כל `error` (כולל כלי עזר ושגיאות סוכן), ועוד `failed` של פעולות עסקיות.

`scripts/demo.py` מסיים בבדיקה שהמספרים ב-`/api/metrics` תואמים לספירה ישירה מה-DB, ושכל הזמנה מוצלחת ביומן קיימת בטבלת התורים.

## החלטות מרכזיות (בקצרה)

- **רישום ביומן נעשה ב-executor, לא על ידי ה-LLM:** כל קריאה לכלי נרשמת בנקודה אחת, כולל קריסות.
- **כללי העסק נאכפים בקוד:** ולידציה בכלים, והגנה מפני "החלפת שעה": אפשר לקבוע רק שעה שהמטופל כתב או ראה.
- **אילוץ UNIQUE ב-DB:** תופס הזמנה כפולה שמגיעה בין הבדיקה לכתיבה (race condition).
- **לולאה כתובה ידנית, מודל מהיר:** בלי framework; `gemini-3.5-flash-lite` במקום 3.8-flash העמוס, וכללים שהוא לא ציית להם עברו לקוד.

הפירוט המלא, כולל הכלים ומקרי הקצה: [DESIGN.md](DESIGN.md).

## מה לא נעשה / מה הייתי עושה עם עוד זמן

- **כלי לביטול ושינוי תור**, עם זיהוי המטופל (למשל קוד חד-פעמי ב-SMS).
- **Evals:** סט תרחישים קבוע עם ציפיות (איזה כלי נקרא, עם אילו ארגומנטים, מה הסטטוס), שרץ על כל שינוי בפרומפט או במודל, ולאחר מכן תמלולים אמיתיים מסומנים.
- **Observability:** tracing לכל הודעה (קריאות LLM, טוקנים, עלות, זמנים), התראות על שיעור כשלים.
- **הקשחה מפני prompt injection:** הפרדה ברורה של קלט המשתמש, הגבלת אורך, בדיקת פלט.
- **מדיניות PII ושמירת מידע:** הצפנה, מחיקה אחרי תקופה, הרשאות צפייה בלוח הניהול, אימות למשתמשי ניהול.
- **Multi-tenant:** כמה מרפאות, הפרדת נתונים והגדרות לכל מרפאה.
- **חיבור ליומן אמיתי** (מערכת זימון קיימת / Google Calendar) במקום טבלה מקומית, ותזכורות SMS.
- היסטוריית שיחה ארוכה: כרגע נשלחת כולה למודל. במערכת אמיתית: חלון/סיכום.

## כלי AI שבהם השתמשתי

- **Claude Code:** פיתוח: כתיבת קוד, הרצת בדיקות ותרחישים, דיבאג מול Gemini.
- **Claude:** סקירת תכנון והחלטות.

## זמן עבודה בפועל

כ-3.5–4 שעות.

## צילומי מסך

| | |
|---|---|
| תרחיש מרכזי: בדיקת זמינות וקביעת תור | ![happy path](docs/screenshots/chat-happy-path.png) |
| מקרה קצה: טלפון חסר, נאסף בהודעה נוספת | ![missing phone](docs/screenshots/chat-missing-phone.png) |
| מקרה קצה: השעה תפוסה, הצעת חלופות | ![slot taken](docs/screenshots/chat-slot-taken.png) |
| לוח ניהול | ![admin](docs/screenshots/admin-overview.png) |
| שורה פתוחה: בחירה לפי מיקום ("השנייה") — כל הודעות המטופל בשיחה, הפרמטרים והתוצאה | ![admin expanded](docs/screenshots/admin-expanded-row.png) |
