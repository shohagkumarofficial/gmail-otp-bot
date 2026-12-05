"""SQLite storage for aliases, received messages and worker state."""

import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import config


def run(sql, args=()):
    with closing(sqlite3.connect(config.DB_PATH, timeout=10)) as c:
        c.row_factory = sqlite3.Row
        rows = c.execute(sql, args).fetchall()
        c.commit()
        return rows


def init_db():
    os.makedirs(os.path.dirname(config.DB_PATH) or ".", exist_ok=True)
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
    run(
        """CREATE TABLE IF NOT EXISTS totp_accounts(
            id INTEGER PRIMARY KEY CHECK(id = 1),
            secret TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"""
    )
    # Columns added after the first release. Rows that predate `notified`
    # were already delivered, hence the default of 1.
    existing = {r["name"] for r in run("PRAGMA table_info(messages)")}
    for column, ddl in (
        ("body", "TEXT"),
        ("links", "TEXT"),
        ("notified", "INTEGER NOT NULL DEFAULT 1"),
    ):
        if column not in existing:
            run(f"ALTER TABLE messages ADD COLUMN {column} {ddl}")


def get_totp_secret():
    rows = run("SELECT secret FROM totp_accounts WHERE id=1")
    if not rows:
        return None
    try:
        return _totp_cipher(create=False).decrypt(rows[0]["secret"].encode("ascii")).decode("ascii")
    except (FileNotFoundError, InvalidToken, ValueError, UnicodeError) as exc:
        raise RuntimeError("The TOTP encryption key is missing or invalid; restore it before using stored codes.") from exc


def _totp_cipher(*, create: bool = True):
    """Load a private key stored separately from the encrypted SQLite value."""
    db_path = Path(config.DB_PATH)
    key_path = db_path.with_name(db_path.name + ".totp.key")
    key_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        key = key_path.read_bytes()
    else:
        if not create:
            os.close(fd)
            key_path.unlink(missing_ok=True)
            raise FileNotFoundError(key_path)
        key = Fernet.generate_key()
        with os.fdopen(fd, "wb") as key_file:
            key_file.write(key)
            key_file.flush()
            os.fsync(key_file.fileno())
    return Fernet(key)


def set_totp_secret(secret: str):
    encrypted = _totp_cipher().encrypt(secret.encode("ascii")).decode("ascii")
    run("INSERT OR REPLACE INTO totp_accounts(id, secret) VALUES(1, ?)", (encrypted,))


def delete_totp_secret():
    run("DELETE FROM totp_accounts WHERE id=1")
    db_path = Path(config.DB_PATH)
    db_path.with_name(db_path.name + ".totp.key").unlink(missing_ok=True)


# ---------- meta ----------
def get_meta(key, default=None):
    rows = run("SELECT value FROM meta WHERE key=?", (key,))
    return rows[0]["value"] if rows else default


def set_meta(key, value):
    run("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value)))


# ---------- aliases ----------
def normalize_tag(raw: str) -> str:
    return re.sub(r"[^a-z0-9._-]", "", (raw or "").strip().lower())[:30]


def create_alias(tag: str):
    """Create the alias, or reactivate it if it already exists."""
    address = f"{config.BASE}+{tag}@{config.DOMAIN}"
    if run("SELECT id FROM aliases WHERE address=?", (address,)):
        run("UPDATE aliases SET active=1 WHERE address=?", (address,))
    else:
        run("INSERT INTO aliases(address, tag) VALUES(?,?)", (address, tag))
    return run("SELECT * FROM aliases WHERE address=?", (address,))[0]


def active_aliases():
    return run("SELECT * FROM aliases WHERE active=1 ORDER BY id")


def get_active_alias(alias_id: int):
    rows = run("SELECT * FROM aliases WHERE id=? AND active=1", (alias_id,))
    return rows[0] if rows else None


def deactivate_alias(alias_id: int):
    run("UPDATE aliases SET active=0 WHERE id=?", (alias_id,))


def active_alias_for(addresses):
    """First active alias among the given recipient addresses, or None."""
    addresses = tuple(addresses)
    if not addresses:
        return None
    marks = ",".join("?" * len(addresses))
    rows = run(
        f"SELECT address FROM aliases WHERE active=1 AND address IN ({marks})",
        addresses,
    )
    return rows[0]["address"] if rows else None


# ---------- messages ----------
def add_message(address, sender, subject, otp, body, links) -> int:
    """Store a received mail as not yet delivered to Telegram."""
    with closing(sqlite3.connect(config.DB_PATH, timeout=10)) as c:
        cur = c.execute(
            "INSERT INTO messages(address, sender, subject, otp, body, links, notified)"
            " VALUES(?,?,?,?,?,?,0)",
            (address, sender, subject, otp, body, "\n".join(links)),
        )
        c.commit()
        return cur.lastrowid


def get_message(message_id: int):
    rows = run("SELECT * FROM messages WHERE id=?", (message_id,))
    return rows[0] if rows else None


def recent_messages(limit: int = 10):
    return run("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,))


def pending_messages():
    return run("SELECT * FROM messages WHERE notified=0 ORDER BY id")


def mark_notified(message_id: int):
    run("UPDATE messages SET notified=1 WHERE id=?", (message_id,))


def count_active_aliases() -> int:
    return run("SELECT COUNT(*) AS n FROM aliases WHERE active=1")[0]["n"]


def count_messages() -> int:
    return run("SELECT COUNT(*) AS n FROM messages")[0]["n"]
