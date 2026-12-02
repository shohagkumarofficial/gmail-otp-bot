"""IMAP worker: watches the inbox and forwards mail for active aliases."""

import asyncio
import logging
import time

from imap_tools import A, MailBox

from . import config, db, extract, notify

log = logging.getLogger("gmail-otp-bot")

RETRY_INTERVAL = 60  # seconds between attempts to resend undelivered mails


def recipients(msg) -> set:
    addrs = set()
    for group in (msg.to, msg.cc, msg.bcc):
        for a in group or ():
            addrs.add(a.lower())
    for key in ("delivered-to", "x-original-to"):
        for v in msg.headers.get(key, ()):
            addrs.add(v.strip().lower())
    return addrs


def deliver(message_id: int, loop, bot) -> bool:
    """Send a stored mail to Telegram; it stays queued for retry on failure."""
    message = db.get_message(message_id)
    try:
        asyncio.run_coroutine_threadsafe(notify.send_mail_card(bot, message), loop).result(timeout=30)
    except Exception as exc:  # noqa: BLE001 - any failure leaves the mail queued
        log.warning("could not deliver mail id=%s, will retry: %s", message_id, exc)
        return False
    db.mark_notified(message_id)
    return True


def retry_pending(loop, bot) -> None:
    for message in db.pending_messages():
        deliver(message["id"], loop, bot)


def handle_message(msg, loop, bot) -> None:
    alias = db.active_alias_for(recipients(msg))
    if not alias:
        return
    subject = msg.subject or "(no subject)"
    text = extract.body_text(msg)
    message_id = db.add_message(
        alias,
        msg.from_,
        subject,
        extract.extract_otp(subject, text),
        text[:400],
        extract.extract_links(msg),
    )
    deliver(message_id, loop, bot)


def mail_worker(loop, bot) -> None:
    while True:
        try:
            with MailBox(config.IMAP_HOST).login(config.GMAIL_USER, config.GMAIL_APP_PASSWORD, "INBOX") as mb:
                last = db.get_meta("last_uid")
                if last is None:
                    uids = mb.uids()
                    last = int(uids[-1]) if uids else 0
                    db.set_meta("last_uid", last)
                last = int(last)
                log.info("IMAP connected, last_uid=%s", last)
                next_retry = 0.0
                while True:
                    mb.client.noop()
                    new = [
                        m
                        for m in mb.fetch(A(uid=f"{last + 1}:*"), mark_seen=False)
                        if int(m.uid) > last
                    ]
                    for m in sorted(new, key=lambda x: int(x.uid)):
                        last = int(m.uid)
                        db.set_meta("last_uid", last)
                        try:
                            handle_message(m, loop, bot)
                        except Exception:
                            log.exception("failed to handle message uid=%s", m.uid)
                    if time.monotonic() >= next_retry:
                        retry_pending(loop, bot)
                        next_retry = time.monotonic() + RETRY_INTERVAL
                    time.sleep(config.POLL_SECONDS)
        except Exception:
            log.exception("IMAP error, reconnecting in 15s")
            time.sleep(15)
