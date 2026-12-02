import asyncio
import html
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from dotenv import load_dotenv
from imap_tools import A, MailBox

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("gmail-otp-bot")

# Loads the .env file next to bot.py; real environment variables win over it.
load_dotenv(Path(__file__).resolve().with_name(".env"))

BOT_TOKEN = os.environ["BOT_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
GMAIL_USER = os.environ["GMAIL_USER"].strip().lower()
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "")
DB_PATH = os.environ.get("DB_PATH", "data/bot.db")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "10"))
IMAP_HOST = os.environ.get("IMAP_HOST", "imap.gmail.com")

LOCAL, DOMAIN = GMAIL_USER.split("@")
BASE = LOCAL.split("+")[0]


# ---------- database ----------
def run(sql, args=()):
    with closing(sqlite3.connect(DB_PATH, timeout=10)) as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(sql, args).fetchall()
        c.commit()
        return rows


def init_db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    run(
        """CREATE TABLE IF NOT EXISTS aliases(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            address TEXT UNIQUE NOT NULL,
            tag TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"""
    )
    run(
        """CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            address TEXT NOT NULL,
            sender TEXT,
            subject TEXT,
            otp TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"""
    )
    run("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")


def get_meta(key, default=None):
    rows = run("SELECT value FROM meta WHERE key=?", (key,))
    return rows[0]["value"] if rows else default


def set_meta(key, value):
    run("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value)))


# ---------- OTP / link extraction ----------
# A code is 4-8 digits, optionally split by a space or dash ("439-729", "1234-5678").
# Alternation order matters: the grouped forms are tried before the bare digits so a
# whole split code is captured instead of only its first half.
SEP = r"[\s\u2013\u2014-]"
CODE = rf"\d{{4}}{SEP}\d{{4}}|\d{{4,8}}|\d{{3}}{SEP}?\d{{3}}(?:{SEP}?\d{{2,3}})?"
OTP_PATTERNS = [
    re.compile(rf"(?i)(?:code|otp|pin|passcode|verification|কোড)[^\d]{{0,40}}({CODE})"),
    re.compile(rf"(?i)({CODE})[^\d]{{0,20}}(?:is your|is the)"),
    re.compile(r"\b(\d{6})\b"),
    re.compile(r"\b(\d{4,8})\b"),
]
LINK_RE = re.compile(r"https?://[^\s<>\"')]+")
LINK_KEYWORDS = ("verify", "confirm", "activate", "token", "auth", "login", "reset")
YEAR_RE = re.compile(r"(?:19|20)\d{2}")

# Stylesheets and scripts carry digits (e.g. "color: #333333") that are not codes.
STYLE_SCRIPT_RE = re.compile(r"(?is)<(?:script|style)\b[^>]*>.*?</(?:script|style)>")
COMMENT_RE = re.compile(r"(?s)<!--.*?-->")
TAG_RE = re.compile(r"<[^>]+>")


def html_to_text(raw: str) -> str:
    raw = COMMENT_RE.sub(" ", raw)
    raw = STYLE_SCRIPT_RE.sub(" ", raw)
    return html.unescape(TAG_RE.sub(" ", raw))


def body_text(msg) -> str:
    text = msg.text or html_to_text(msg.html or "")
    return re.sub(r"\s+", " ", text).strip()


def extract_otp(subject: str, text: str):
    for source in (subject or "", text):
        for pat in OTP_PATTERNS:
            for m in pat.finditer(source):
                code = m.group(1)
                # A 19xx/20xx number in a mail is a date or copyright line, not a code.
                if YEAR_RE.fullmatch(code):
                    continue
                return code
    return None


def extract_links(msg):
    raw = html.unescape(msg.text or "") + " " + html_to_text(msg.html or "")
    out = []
    for url in LINK_RE.findall(raw):
        if any(k in url.lower() for k in LINK_KEYWORDS) and url not in out:
            out.append(url)
    return out[:2]


# ---------- mail worker (runs in a thread) ----------
def recipients(msg) -> set:
    addrs = set()
    for group in (msg.to, msg.cc, msg.bcc):
        for a in group or ():
            addrs.add(a.lower())
    for key in ("delivered-to", "x-original-to"):
        for v in msg.headers.get(key, ()):
            addrs.add(v.strip().lower())
    return addrs


def handle_message(msg, loop, bot):
    addrs = recipients(msg)
    if not addrs:
        return
    marks = ",".join("?" * len(addrs))
    rows = run(
        f"SELECT address FROM aliases WHERE active=1 AND address IN ({marks})",
        tuple(addrs),
    )
    if not rows:
        return
    alias = rows[0]["address"]
    subject = msg.subject or "(no subject)"
    text = body_text(msg)
    otp = extract_otp(subject, text)
    links = extract_links(msg)
    run(
        "INSERT INTO messages(address, sender, subject, otp) VALUES(?,?,?,?)",
        (alias, msg.from_, subject, otp),
    )
    parts = [
        f"\U0001F4E7 <b>{html.escape(alias)}</b>",
        f"From: {html.escape(msg.from_ or '')}",
        f"Subject: {html.escape(subject)}",
    ]
    if otp:
        parts.append(f"\n\U0001F511 OTP: <code>{html.escape(otp)}</code>")
    else:
        parts.append(f"\n{html.escape(text[:400])}")
    for link in links:
        parts.append(f"\n\U0001F517 {html.escape(link[:500])}")
    out = "\n".join(parts)[:4000]
    asyncio.run_coroutine_threadsafe(
        bot.send_message(OWNER_ID, out, disable_web_page_preview=True), loop
    ).result(timeout=30)


def mail_worker(loop, bot):
    while True:
        try:
            with MailBox(IMAP_HOST).login(GMAIL_USER, GMAIL_APP_PASSWORD, "INBOX") as mb:
                last = get_meta("last_uid")
                if last is None:
                    uids = mb.uids()
                    last = int(uids[-1]) if uids else 0
                    set_meta("last_uid", last)
                last = int(last)
                log.info("IMAP connected, last_uid=%s", last)
                while True:
                    mb.client.noop()
                    new = [
                        m
                        for m in mb.fetch(A(uid=f"{last + 1}:*"), mark_seen=False)
                        if int(m.uid) > last
                    ]
                    for m in sorted(new, key=lambda x: int(x.uid)):
                        last = int(m.uid)
                        set_meta("last_uid", last)
                        try:
                            handle_message(m, loop, bot)
                        except Exception:
                            log.exception("failed to handle message uid=%s", m.uid)
                    time.sleep(POLL_SECONDS)
        except Exception:
            log.exception("IMAP error, reconnecting in 15s")
            time.sleep(15)


# ---------- telegram handlers ----------
dp = Dispatcher()
dp.message.filter(F.from_user.id == OWNER_ID)


def active_aliases():
    return run("SELECT * FROM aliases WHERE active=1 ORDER BY id")


@dp.message(Command("start", "help"))
async def cmd_help(m: Message):
    await m.answer(
        "<b>Temp Mail OTP Bot</b>\n\n"
        "/new [tag] - new temp email\n"
        "/list - active emails\n"
        "/inbox - last 10 received mails\n"
        "/delete &lt;number|tag|address&gt; - remove an email"
    )


@dp.message(Command("new"))
async def cmd_new(m: Message, command: CommandObject):
    tag = (command.args or "").strip().lower() or secrets.token_hex(3)
    tag = re.sub(r"[^a-z0-9._-]", "", tag)[:30]
    if not tag:
        return await m.answer("Invalid tag. Use a-z, 0-9, . _ -")
    address = f"{BASE}+{tag}@{DOMAIN}"
    exists = run("SELECT id FROM aliases WHERE address=?", (address,))
    if exists:
        run("UPDATE aliases SET active=1 WHERE address=?", (address,))
    else:
        run("INSERT INTO aliases(address, tag) VALUES(?,?)", (address, tag))
    await m.answer(f"✅ <code>{html.escape(address)}</code>")


@dp.message(Command("list"))
async def cmd_list(m: Message):
    rows = active_aliases()
    if not rows:
        return await m.answer("No active emails. Use /new")
    lines = [f"{i}. <code>{html.escape(r['address'])}</code>" for i, r in enumerate(rows, 1)]
    await m.answer("\n".join(lines))


@dp.message(Command("inbox"))
async def cmd_inbox(m: Message):
    rows = run("SELECT * FROM messages ORDER BY id DESC LIMIT 10")
    if not rows:
        return await m.answer("Inbox empty.")
    lines = []
    for r in rows:
        otp = f" - <code>{html.escape(r['otp'])}</code>" if r["otp"] else ""
        lines.append(
            f"• {html.escape(r['address'])}\n  {html.escape(r['subject'] or '')}{otp}"
        )
    await m.answer("\n".join(lines))


@dp.message(Command("delete"))
async def cmd_delete(m: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if not arg:
        return await m.answer("Usage: /delete &lt;number|tag|address&gt;")
    rows = active_aliases()
    target = None
    if arg.isdigit() and 1 <= int(arg) <= len(rows):
        target = rows[int(arg) - 1]["address"]
    else:
        for r in rows:
            if arg in (r["address"], r["tag"]):
                target = r["address"]
    if not target:
        return await m.answer("Not found.")
    run("UPDATE aliases SET active=0 WHERE address=?", (target,))
    await m.answer(f"\U0001F5D1 Deleted <code>{html.escape(target)}</code>")


async def main():
    init_db()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    loop = asyncio.get_running_loop()
    threading.Thread(target=mail_worker, args=(loop, bot), daemon=True).start()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
