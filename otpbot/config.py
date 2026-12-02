"""Runtime configuration, read once from the environment (and an optional .env)."""

import os
from pathlib import Path

from dotenv import load_dotenv

# The .env sits next to bot.py; real environment variables take precedence.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"Missing required setting {name}. See .env.example.")
    return value


BOT_TOKEN = _require("BOT_TOKEN")
OWNER_ID = int(_require("OWNER_ID"))
GMAIL_USER = _require("GMAIL_USER").lower()
GMAIL_APP_PASSWORD = _require("GMAIL_APP_PASSWORD").replace(" ", "")
DB_PATH = os.environ.get("DB_PATH", "data/bot.db")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "10"))
IMAP_HOST = os.environ.get("IMAP_HOST", "imap.gmail.com")

LOCAL, DOMAIN = GMAIL_USER.split("@")
BASE = LOCAL.split("+")[0]
