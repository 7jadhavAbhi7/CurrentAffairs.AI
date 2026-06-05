# CurrentAffairs.AI

A Flask + SQLite web application for competitive-exam current affairs preparation.
It implements the main workflows described in `Report_Final.pdf`: secure login,
AI-assisted search and summarization, daily token limits, category/date browsing,
article pinning, and an admin upload console.

## Features

- User registration, login, logout, and 12-hour server-side sessions.
- Dashboard with date, category, relevance, and keyword filters.
- AI search with a 40-search daily token limit per user.
- Gemini integration when `GEMINI_API_KEY` is available.
- Offline deterministic summary fallback so the app runs without API keys.
- Pin/unpin summaries for revision.
- Admin summary publishing with optional image upload.
- SQLite persistence with seeded demo articles and a seeded admin account.

## Run locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:5000`.

Seeded admin credentials:

```text
admin@currentaffairs.ai
admin123
```

Optional `.env` values:

```text
SECRET_KEY=change-me
ADMIN_EMAIL=admin@currentaffairs.ai
ADMIN_PASSWORD=admin123
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-2.0-flash
GEMINI_TIMEOUT_SECONDS=12
```
