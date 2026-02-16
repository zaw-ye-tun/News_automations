import html
import os
import sqlite3
import argparse
import sys
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import feedparser
import requests
from dotenv import load_dotenv
from openai import OpenAI


SYSTEM_PROMPT = (
    "You are a Burmese local news writer. "
    "Return strict JSON only with keys: summary_mm, category. "
    "Write summary_mm in very simple, natural Burmese that average Myanmar readers can understand fast. "
    "Do NOT translate word-by-word. Do NOT use stiff/formal or textbook wording. "
    "Use short sentence flow and common daily Burmese expressions. "
    "If a foreign name/term is hard to translate naturally, keep it in English letters. "
    "Avoid uncommon Pali/Sanskrit-heavy terms unless unavoidable. "
    "summary_mm must be one Burmese sentence, <= 28 words. "
    "category must be exactly one English label from this list only: "
    "education, economy, immigration, health, politics, society. "
)


def get_env(name: str, default: str | None = None) -> str:
    value = os.getenv(name, default)
    if not value:
        raise RuntimeError(f"Missing environment variable: {name}")
    return value


def init_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS processed_articles (
            id TEXT PRIMARY KEY,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def article_key(entry: dict) -> str:
    return (
        entry.get("id")
        or entry.get("guid")
        or entry.get("link")
        or entry.get("title")
        or ""
    ).strip()


def is_processed(conn: sqlite3.Connection, key: str) -> bool:
    cur = conn.execute("SELECT 1 FROM processed_articles WHERE id = ?", (key,))
    return cur.fetchone() is not None


def mark_processed(conn: sqlite3.Connection, key: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO processed_articles(id, created_at) VALUES (?, ?)",
        (key, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()


def parse_entry_datetime(entry: dict) -> datetime:
    for field in ("published", "updated"):
        raw = entry.get(field)
        if raw:
            try:
                dt = parsedate_to_datetime(raw)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt
            except Exception:
                pass
    return datetime.now(timezone.utc)


def summarize_with_openai(
    client: OpenAI, model: str, title: str, description: str, link: str
) -> tuple[str, str]:
    user_prompt = (
        "Rewrite this into one easy Burmese news line.\n"
        "Keep only: who/what happened + key impact.\n"
        "No formal tone, no literal translation.\n\n"
        f"Title: {title}\n"
        f"Description: {description[:1200]}\n"
        f"URL: {link}\n"
    )

    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        response_format={"type": "json_object"},
    )

    output = resp.choices[0].message.content
    import json

    data = json.loads(output)
    summary = " ".join(data["summary_mm"].split())
    category = str(data.get("category", "")).strip().lower()
    allowed = {"education", "economy", "immigration", "health", "politics", "society"}
    if category not in allowed:
        category = "society"
    return summary, category


def build_translate_link(url: str) -> str:
    return f"https://translate.google.com/translate?sl=auto&tl=my&u={quote(url, safe='')}"


def send_telegram(bot_token: str, chat_id: str, text: str) -> None:
    endpoint = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }
    r = requests.post(endpoint, json=payload, timeout=20)
    r.raise_for_status()
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API error: {data}")


def safe_console_print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8", errors="replace"))
        sys.stdout.flush()


def format_message(dt: datetime, summary: str, original_url: str, category: str) -> str:
    date_str = dt.astimezone().strftime("%Y-%m-%d %H:%M")
    safe_summary = html.escape(summary)
    safe_original = html.escape(original_url)
    translate_url = build_translate_link(original_url)
    safe_translate = html.escape(translate_url)
    safe_category = html.escape(category)

    return (
        f"{date_str} | {safe_summary}\n"
        f"Original: <a href=\"{safe_original}\">YLE</a>\n"
        f"Read more (Burmese): <a href=\"{safe_translate}\">Read more</a>\n"
        f"#{safe_category} #Finland"
    )


def run(dry_run: bool = False) -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    load_dotenv()
    openai_api_key = get_env("OPENAI_API_KEY")
    telegram_bot_token = get_env("TELEGRAM_BOT_TOKEN")
    telegram_chat_id = get_env("TELEGRAM_CHAT_ID")
    model = get_env("OPENAI_MODEL", "gpt-5-nano")
    rss_url = get_env(
        "RSS_URL", "https://feeds.yle.fi/uutiset/v1/recent.rss?publisherIds=YLE_UUTISET"
    )
    max_items = int(get_env("MAX_ITEMS", "10"))
    db_path = get_env("SQLITE_DB_PATH", "state.db")

    client = OpenAI(api_key=openai_api_key)
    conn = init_db(db_path)

    feed = feedparser.parse(rss_url)
    entries = feed.entries[:max_items]
    if not entries:
        print("No RSS entries found.")
        return

    sent_count = 0
    for entry in entries:
        key = article_key(entry)
        if not key:
            continue
        if is_processed(conn, key):
            continue

        link = entry.get("link", "").strip()
        title = entry.get("title", "").strip()
        description = entry.get("summary", "") or entry.get("description", "")
        description = description.strip()
        if not link:
            mark_processed(conn, key)
            continue

        try:
            summary, category = summarize_with_openai(
                client, model, title, description, link
            )
            dt = parse_entry_datetime(entry)
            message = format_message(dt, summary, link, category)
            if dry_run:
                safe_console_print("\n--- DRY RUN MESSAGE START ---")
                safe_console_print(message)
                safe_console_print("--- DRY RUN MESSAGE END ---\n")
            else:
                send_telegram(telegram_bot_token, telegram_chat_id, message)
                mark_processed(conn, key)
                sent_count += 1
        except Exception as exc:
            print(f"Failed article: {link}\nError: {exc}")

    if dry_run:
        print("Dry run completed. No Telegram message was sent, no DB state was changed.")
    else:
        print(f"Done. Sent {sent_count} new message(s).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview messages without sending to Telegram or updating processed state.",
    )
    args = parser.parse_args()
    run(dry_run=args.dry_run)
