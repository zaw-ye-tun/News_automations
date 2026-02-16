# YLE RSS -> Burmese Telegram Bot

## What it does
- Runs hourly (you schedule it).
- Reads latest YLE RSS news.
- Skips already-sent articles (SQLite dedupe).
- Uses RSS title + description only (low token usage).
- Uses OpenAI to create a one-line Burmese summary and category.
- Sends to Telegram with:
  - publish date/time
  - original YLE link
  - Google Translate "Read more" link in Burmese

## Setup
1. Create venv and install deps:
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

2. Create `.env` from example:
```powershell
Copy-Item .env.example .env
```

3. Fill `.env`:
- `OPENAI_API_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

4. Run once:
```powershell
python bot.py
```

Dry run preview (no send, no DB update):
```powershell
python bot.py --dry-run
```

## Hourly scheduling
- Windows Task Scheduler: run `python e:\Lab_arena\News_automations\bot.py` every 1 hour.
- Linux cron example:
```bash
0 * * * * cd /path/to/News_automations && /path/to/python bot.py
```
