"""Offline end-to-end tests.

The real dispatcher, handlers, SQLite storage and mail pipeline run here; only
the two external services (Telegram HTTP and IMAP) are replaced by fakes, so the
suite needs no credentials or network.

Run with:  .venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="otpbot-tests-")
os.environ.update(
    BOT_TOKEN="111111:test-token",
    OWNER_ID="42",
    GMAIL_USER="shohag@gmail.com",
    GMAIL_APP_PASSWORD="test app password",
    DB_PATH=os.path.join(_TMP, "bot.db"),
    POLL_SECONDS="1",
)

from aiogram import Bot  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.exceptions import TelegramBadRequest  # noqa: E402
from aiogram.methods import (  # noqa: E402
    AnswerCallbackQuery, DeleteMessage, DeleteMyCommands, EditMessageText, SendMessage, SetChatMenuButton,
)
from aiogram.types import CallbackQuery, Chat, Message, Update, User  # noqa: E402
from imap_tools import MailMessage  # noqa: E402
import pyotp  # noqa: E402

from otpbot import config, db, extract, keyboards as kb, mail, views  # noqa: E402
from otpbot.app import dp, setup_bot  # noqa: E402

OWNER = 42
STRANGER = 99
ALIAS = "shohag+promo@gmail.com"
VALID_STYLES = {"primary", "success", "danger", None}


def raw_mail(to, subject, body, extra_headers="", content_type="text/plain"):
    return (
        "From: Security <noreply@service.com>\r\n"
        f"To: {to}\r\n"
        f"Subject: {subject}\r\n"
        f"{extra_headers}"
        f"Content-Type: {content_type}; charset=utf-8\r\n"
        "\r\n"
        f"{body}\r\n"
    ).encode()


def make_mail(raw, uid):
    msg = MailMessage.from_bytes(raw)
    msg.uid = uid
    return msg


def _message(text, user_id, message_id=1):
    return Message(
        message_id=message_id,
        date=dt.datetime.now(dt.timezone.utc),
        chat=Chat(id=user_id, type="private"),
        from_user=User(id=user_id, is_bot=False, first_name="Tester"),
        text=text,
    )


def text_update(text, user_id=OWNER):
    return Update(update_id=1, message=_message(text, user_id))


def callback_update(data, user_id=OWNER):
    return Update(
        update_id=2,
        callback_query=CallbackQuery(
            id="cb1",
            from_user=User(id=user_id, is_bot=False, first_name="Tester"),
            chat_instance="ci",
            data=data,
            message=_message("old", user_id, message_id=7),
        ),
    )


def flatten(markup):
    return [b for row in markup.inline_keyboard for b in row] if markup else []


class FakeSession(BaseSession):
    """Records every Bot API call instead of talking to Telegram."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.fail_next_send = None  # exception raised by the next sendMessage

    async def close(self):
        pass

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, SendMessage) and self.fail_next_send:
            exc, self.fail_next_send = self.fail_next_send, None
            raise exc
        self.calls.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            return Message(message_id=len(self.calls), date=dt.datetime.now(dt.timezone.utc),
                           chat=Chat(id=OWNER, type="private"))
        if isinstance(method, (AnswerCallbackQuery, DeleteMessage, DeleteMyCommands, SetChatMenuButton)):
            return True
        raise AssertionError(f"unexpected Bot API call: {type(method).__name__}")

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536,
                             raise_for_status=True):
        raise AssertionError(f"unexpected file download: {url}")
        yield b""


class BotTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db.init_db()
        for table in ("aliases", "messages", "meta"):
            db.run(f"DELETE FROM {table}")
        self.session = FakeSession()
        self.bot = Bot(token=os.environ["BOT_TOKEN"], session=self.session)
        # A fresh FSM state per test.
        dp.fsm.storage.storage.clear()

    async def asyncTearDown(self):
        await self.bot.session.close()

    async def press(self, text, user_id=OWNER):
        await dp.feed_update(self.bot, text_update(text, user_id))

    async def tap(self, data, user_id=OWNER):
        await dp.feed_update(self.bot, callback_update(data, user_id))

    def calls_of(self, kind):
        return [c for c in self.session.calls if isinstance(c, kind)]

    @property
    def last(self):
        """Last message sent or edited."""
        shown = [c for c in self.session.calls if isinstance(c, (SendMessage, EditMessageText))]
        return shown[-1]

    def last_buttons(self):
        return flatten(self.last.reply_markup)


class TestKeyboards(unittest.TestCase):
    def test_main_menu_is_persistent_and_colourful(self):
        menu = kb.main_menu()
        self.assertTrue(menu.is_persistent)
        buttons = [b for row in menu.keyboard for b in row]
        self.assertEqual({b.text for b in buttons}, set(kb.MENU_LABELS))
        self.assertEqual({b.style for b in buttons if b.style}, {"primary", "success", "danger"})
        self.assertTrue(all(b.style in VALID_STYLES for b in buttons))

    def test_inline_buttons_use_only_valid_styles_and_short_copy_text(self):
        alias = {"id": 1, "address": ALIAS}
        message = {"id": 1, "otp": "439-729", "links": "https://s.com/verify?t=1"}
        markups = [
            kb.new_email_menu(), kb.cancel_menu(), kb.create_first_menu(), kb.alias_card(alias),
            kb.alias_list([alias]), kb.delete_menu([alias]), kb.confirm_delete(1),
            kb.inbox([message]), kb.mail_card(message),
        ]
        for markup in markups:
            for b in flatten(markup):
                self.assertIn(b.style, VALID_STYLES, b.text)
                if b.copy_text:
                    self.assertTrue(1 <= len(b.copy_text.text) <= 256)

    def test_mail_card_skips_unusable_links(self):
        message = {"otp": None, "links": "ftp://x.com/verify\nhttps://ok.com/verify\n" + "https://a.com/" + "x" * 600}
        urls = [b.url for b in flatten(kb.mail_card(message))]
        self.assertEqual(urls, ["https://ok.com/verify"])
        self.assertIsNone(kb.mail_card({"otp": None, "links": ""}))


class TestOwnerOnly(BotTestCase):
    async def test_strangers_are_ignored(self):
        await self.press("/start", user_id=STRANGER)
        await self.press(kb.BTN_NEW, user_id=STRANGER)
        await self.tap("new:random", user_id=STRANGER)
        self.assertEqual(self.session.calls, [])
        self.assertEqual(db.active_aliases(), [])


class TestButtonFlows(BotTestCase):
    async def test_start_shows_welcome_with_the_keyboard(self):
        await self.press("/start")
        self.assertIn("Temp Mail OTP Bot", self.last.text)
        self.assertEqual(self.last.reply_markup.keyboard[0][0].text, kb.BTN_NEW)

    async def test_random_email_flow(self):
        await self.press(kb.BTN_NEW)
        self.assertEqual({b.callback_data for b in self.last_buttons()},
                         {"new:random", "new:custom", "cancel"})
        await self.tap("new:random")
        alias = db.active_aliases()[0]
        self.assertIn(alias["address"], self.last.text)
        self.assertIn(alias["address"], [b.copy_text.text for b in self.last_buttons() if b.copy_text])
        self.assertTrue(alias["address"].startswith("shohag+") and alias["address"].endswith("@gmail.com"))

    async def test_custom_name_flow_and_invalid_name(self):
        await self.press(kb.BTN_NEW)
        await self.tap("new:custom")
        await self.press("!!!")
        self.assertIn("no usable characters", self.last.text)
        self.assertEqual(db.active_aliases(), [])
        await self.press("Promo")
        self.assertEqual([a["address"] for a in db.active_aliases()], [ALIAS])
        self.assertIn(ALIAS, self.last.text)
        # The flow is finished: further text is not taken as a name.
        await self.press("other")
        self.assertEqual(len(db.active_aliases()), 1)
        self.assertIn("buttons", self.last.text)

    async def test_menu_button_during_naming_cancels_it(self):
        await self.press(kb.BTN_NEW)
        await self.tap("new:custom")
        await self.press(kb.BTN_HELP)
        self.assertIn("How it works", self.last.text)
        await self.press("shouldnotbecreated")
        self.assertEqual(db.active_aliases(), [])

    async def test_recreating_a_name_reactivates_instead_of_duplicating(self):
        alias = db.create_alias("promo")
        db.deactivate_alias(alias["id"])
        await self.press(kb.BTN_NEW)
        await self.tap("new:custom")
        await self.press("promo")
        self.assertEqual(len(db.run("SELECT id FROM aliases")), 1)
        self.assertEqual(len(db.active_aliases()), 1)

    async def test_my_emails_empty_and_populated(self):
        await self.press(kb.BTN_LIST)
        self.assertIn("No active emails", self.last.text)
        self.assertEqual(self.last_buttons()[0].callback_data, "new:menu")
        db.create_alias("promo")
        await self.press(kb.BTN_LIST)
        self.assertIn(ALIAS, self.last.text)
        self.assertEqual(self.last_buttons()[0].copy_text.text, ALIAS)

    async def test_delete_flow_confirm_and_cancel(self):
        alias = db.create_alias("promo")
        await self.press(kb.BTN_DELETE)
        self.assertIn(f"del:{alias['id']}", [b.callback_data for b in self.last_buttons()])
        await self.tap(f"del:{alias['id']}")
        self.assertIn("Delete", self.last.text)
        await self.tap("cancel")
        self.assertEqual(len(db.active_aliases()), 1, "cancel must not delete")
        await self.tap(f"del:{alias['id']}")
        await self.tap(f"delok:{alias['id']}")
        self.assertEqual(db.active_aliases(), [])
        self.assertIn("Deleted", self.last.text)

    async def test_deleting_a_stale_alias_is_harmless(self):
        await self.tap("del:999")
        self.assertIn("no longer exists", self.last.text)
        await self.tap("delok:999")
        self.assertIn("no longer exists", self.last.text)

    async def test_delete_with_nothing_to_delete(self):
        await self.press(kb.BTN_DELETE)
        self.assertIn("Nothing to delete", self.last.text)

    async def test_inbox_empty_populated_view_and_refresh(self):
        await self.press(kb.BTN_INBOX)
        self.assertIn("empty", self.last.text)
        mid = db.add_message(ALIAS, "a@b.com", "Your code", "483920", "body", ["https://s.com/verify"])
        await self.press(kb.BTN_INBOX)
        self.assertIn("483920", self.last.text)
        copy = [b.copy_text.text for b in self.last_buttons() if b.copy_text]
        self.assertEqual(copy, ["483920"])
        await self.tap(f"msg:{mid}")
        self.assertIn("🔑 OTP: <code>483920</code>", self.last.text)
        await self.tap("inbox")
        self.assertIsInstance(self.last, EditMessageText)
        await self.tap("msg:12345")  # unknown id must not crash
        self.assertEqual(len(self.calls_of(AnswerCallbackQuery)), 3)

    async def test_authenticator_key_generates_and_removes_totp_code(self):
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            config, "DB_PATH", os.path.join(tmp, "totp.db")
        ):
            db.init_db()
            await self.press(kb.BTN_TOTP)
            await self.tap("totp:add")
            await self.press("NOT-A-VALID-KEY!!")
            self.assertIn("সঠিক নয়", self.last.text)
            self.assertIsNone(db.get_totp_secret())
            await self.press(secret)
            self.assertEqual(db.get_totp_secret(), secret)
            code = re.search(r"<code>(\d{6})</code>", self.last.text).group(1)
            self.assertTrue(pyotp.TOTP(secret).verify(code, valid_window=1))
            stored = db.run("SELECT secret FROM totp_accounts WHERE id=1")[0]["secret"]
            self.assertNotEqual(stored, secret)
            self.assertTrue(self.calls_of(DeleteMessage))
            key_path = os.path.join(tmp, "totp.db.totp.key")
            self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)
            await self.tap("totp:remove")
            self.assertIsNone(db.get_totp_secret())
            self.assertFalse(os.path.exists(key_path))

    async def test_help_reports_live_numbers(self):
        db.create_alias("promo")
        await self.press(kb.BTN_HELP)
        self.assertIn("Active emails: <b>1</b>", self.last.text)
        self.assertIn("shohag@gmail.com", self.last.text)

    async def test_old_slash_commands_point_to_the_buttons(self):
        await self.press("/new promo")
        self.assertEqual(db.active_aliases(), [])
        self.assertIn("buttons", self.last.text)

    async def test_startup_removes_commands_and_shows_keyboard(self):
        await setup_bot(self.bot)
        self.assertEqual(len(self.calls_of(DeleteMyCommands)), 1)
        self.assertEqual(self.last.chat_id, OWNER)
        self.assertEqual(self.last.reply_markup.keyboard[0][0].text, kb.BTN_NEW)


class TestMailPipeline(BotTestCase):
    async def deliver(self, msg):
        await asyncio.to_thread(mail.handle_message, msg, asyncio.get_running_loop(), self.bot)

    async def test_otp_mail_is_stored_and_forwarded_with_buttons(self):
        db.create_alias("promo")
        await self.deliver(make_mail(
            raw_mail(ALIAS, "Your verification code",
                     "Your verification code is 483920. Verify: https://service.com/verify?t=abc"), "11"))
        row = db.run("SELECT * FROM messages")[0]
        self.assertEqual((row["address"], row["otp"], row["notified"]), (ALIAS, "483920", 1))
        self.assertIn("483920", self.last.text)
        buttons = self.last_buttons()
        self.assertEqual(buttons[0].copy_text.text, "483920")
        self.assertEqual(buttons[1].url, "https://service.com/verify?t=abc")
        self.assertTrue(self.last.link_preview_options.is_disabled)

    async def test_inactive_alias_is_ignored(self):
        alias = db.create_alias("promo")
        db.deactivate_alias(alias["id"])
        await self.deliver(make_mail(raw_mail(ALIAS, "Code", "123456 is your code"), "12"))
        self.assertEqual(db.run("SELECT id FROM messages"), [])
        self.assertEqual(self.session.calls, [])

    async def test_delivered_to_header_is_matched(self):
        db.create_alias("promo")
        await self.deliver(make_mail(
            raw_mail("forwarded@example.com", "Login code", "123456 is your code",
                     extra_headers=f"Delivered-To: {ALIAS}\r\n"), "13"))
        self.assertEqual([r["otp"] for r in db.run("SELECT otp FROM messages")], ["123456"])

    async def test_failed_telegram_delivery_is_retried(self):
        db.create_alias("promo")
        self.session.fail_next_send = TelegramBadRequest(
            method=SendMessage(chat_id=OWNER, text="x"), message="chat not found")
        await self.deliver(make_mail(raw_mail(ALIAS, "Code", "Your code is 777888"), "14"))
        self.assertEqual(db.run("SELECT notified FROM messages")[0]["notified"], 0)
        self.assertEqual(self.session.calls, [])
        await asyncio.to_thread(mail.retry_pending, asyncio.get_running_loop(), self.bot)
        self.assertEqual(db.run("SELECT notified FROM messages")[0]["notified"], 1)
        self.assertIn("777888", self.last.text)
        await asyncio.to_thread(mail.retry_pending, asyncio.get_running_loop(), self.bot)
        self.assertEqual(len(self.calls_of(SendMessage)), 1, "delivered mail must not be resent")

    async def test_rejected_buttons_fall_back_to_plain_text(self):
        db.create_alias("promo")
        self.session.fail_next_send = TelegramBadRequest(
            method=SendMessage(chat_id=OWNER, text="x"), message="BUTTON_URL_INVALID")
        await self.deliver(make_mail(raw_mail(ALIAS, "Code", "Your code is 777888"), "15"))
        self.assertEqual(db.run("SELECT notified FROM messages")[0]["notified"], 1)
        self.assertIn("777888", self.last.text)
        self.assertIsNone(self.last.reply_markup)


class StopWorker(BaseException):
    """Escapes the worker's `except Exception` retry loop to end a test."""


class FakeMailBox:
    uids_result = ()
    messages = []
    logins = []
    fetches = []

    @classmethod
    def reset(cls):
        cls.uids_result, cls.messages, cls.logins, cls.fetches = (), [], [], []

    def __init__(self, host):
        self.host = host
        self.client = SimpleNamespace(noop=lambda: None)

    def login(self, user, password, folder="INBOX"):
        FakeMailBox.logins.append((user, password, folder))
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def uids(self):
        return FakeMailBox.uids_result

    def fetch(self, criteria, mark_seen=False, **kwargs):
        FakeMailBox.fetches.append(str(criteria))
        return list(FakeMailBox.messages)


def _stop_sleep(_seconds):
    raise StopWorker


class TestMailWorker(BotTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        FakeMailBox.reset()
        db.create_alias("promo")

    async def run_worker(self, mailbox=FakeMailBox):
        with mock.patch.object(mail, "MailBox", mailbox), mock.patch.object(mail.time, "sleep", _stop_sleep):
            with self.assertRaises(StopWorker):
                await asyncio.to_thread(mail.mail_worker, asyncio.get_running_loop(), self.bot)

    async def test_worker_logs_in_and_processes_new_mail(self):
        FakeMailBox.uids_result = ("9",)
        FakeMailBox.messages = [make_mail(raw_mail(ALIAS, "Your code", "Your code is 778899"), "10")]
        await self.run_worker()
        self.assertEqual(FakeMailBox.logins, [("shohag@gmail.com", "testapppassword", "INBOX")])
        self.assertIn("UID 10:*", FakeMailBox.fetches[0])
        self.assertEqual(db.get_meta("last_uid"), "10")
        self.assertIn("778899", self.last.text)

    async def test_first_run_skips_mail_older_than_latest_uid(self):
        FakeMailBox.uids_result = ("5",)
        FakeMailBox.messages = [make_mail(raw_mail(ALIAS, "Old", "Your code is 111111"), "3")]
        await self.run_worker()
        self.assertEqual(db.get_meta("last_uid"), "5")
        self.assertEqual(db.run("SELECT id FROM messages"), [])

    async def test_worker_resends_undelivered_mail_on_start(self):
        db.add_message(ALIAS, "a@b.com", "Earlier", "424242", "body", [])
        FakeMailBox.uids_result = ("1",)
        await self.run_worker()
        self.assertIn("424242", self.last.text)
        self.assertEqual(db.run("SELECT notified FROM messages")[0]["notified"], 1)

    async def test_imap_failure_is_retried_not_fatal(self):
        def boom(*_a, **_k):
            raise OSError("imap down")
        await self.run_worker(mailbox=boom)


class TestStorage(unittest.TestCase):
    def test_old_database_is_migrated_and_old_rows_count_as_delivered(self):
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY AUTOINCREMENT, address TEXT NOT NULL,"
                     " sender TEXT, subject TEXT, otp TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("INSERT INTO messages(address, otp) VALUES('a@b.com','1234')")
        conn.commit()
        conn.close()
        with mock.patch.object(config, "DB_PATH", path):
            db.init_db()
            db.init_db()  # idempotent
            row = db.run("SELECT * FROM messages")[0]
            self.assertEqual(row["notified"], 1)
            self.assertEqual(db.pending_messages(), [])
            self.assertIn("body", row.keys())

    def test_normalize_tag(self):
        self.assertEqual(db.normalize_tag("  Te$st.Tag_1 "), "test.tag_1")
        self.assertEqual(db.normalize_tag("x" * 50), "x" * 30)
        self.assertEqual(db.normalize_tag("!!!"), "")

    def test_totp_secret_is_encrypted_in_sqlite(self):
        secret = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            config, "DB_PATH", os.path.join(tmp, "totp.db")
        ):
            db.init_db()
            db.set_totp_secret(secret)
            self.assertEqual(db.get_totp_secret(), secret)
            self.assertNotEqual(db.run("SELECT secret FROM totp_accounts WHERE id=1")[0]["secret"], secret)
            os.unlink(os.path.join(tmp, "totp.db.totp.key"))
            with self.assertRaisesRegex(RuntimeError, "encryption key is missing or invalid"):
                db.get_totp_secret()
            self.assertFalse(os.path.exists(os.path.join(tmp, "totp.db.totp.key")))


class TestConfig(unittest.TestCase):
    def test_env_config_is_parsed(self):
        self.assertEqual(config.OWNER_ID, OWNER)
        self.assertEqual((config.BASE, config.DOMAIN), ("shohag", "gmail.com"))
        self.assertEqual(config.GMAIL_APP_PASSWORD, "testapppassword")
        self.assertEqual(config.POLL_SECONDS, 1)


class TestExtraction(unittest.TestCase):
    def test_extract_otp(self):
        self.assertEqual(extract.extract_otp("Your verification code",
                                             "Your verification code is 483920."), "483920")
        self.assertEqual(extract.extract_otp("", "123456 is your code"), "123456")
        self.assertEqual(extract.extract_otp("", "আপনার কোড ৯৮৭৬৫৪"), "৯৮৭৬৫৪")
        self.assertIsNone(extract.extract_otp("Hello", "no digits in this message"))

    def test_codes_with_separators_are_extracted_intact(self):
        for code in ("439-729", "439 729", "1234-5678", "839475", "83947521"):
            with self.subTest(code=code):
                self.assertEqual(extract.extract_otp("", f"Your confirmation code: {code}"), code)

    def test_dates_are_not_mistaken_for_codes(self):
        self.assertIsNone(extract.extract_otp("", "Your code expired on 2026-12-02."))

    def test_extract_links_keeps_verification_links_only(self):
        msg = MailMessage.from_bytes(raw_mail(
            ALIAS, "Verify",
            "Open https://service.com/verify?t=abc or https://service.com/confirm "
            "or https://cdn.example.com/logo.png"))
        self.assertEqual(extract.extract_links(msg),
                         ["https://service.com/verify?t=abc", "https://service.com/confirm"])

    def test_links_inside_href_attributes_are_found(self):
        html = ("<style>a { background: url(https://cdn.com/verify.png) }</style>"
                "<p><a href=\"https://service.com/verify?token=abc&amp;x=1\">Verify</a>"
                "<a href='https://service.com/reset?t=9'>Reset</a></p>")
        msg = MailMessage.from_bytes(raw_mail(ALIAS, "Hi", html, content_type="text/html"))
        self.assertEqual(extract.extract_links(msg),
                         ["https://service.com/verify?token=abc&x=1", "https://service.com/reset?t=9"])

    def test_body_text_strips_html_and_unescapes(self):
        msg = MailMessage.from_bytes(raw_mail(ALIAS, "Hi", "<p>Hello&nbsp;&amp; welcome</p>",
                                              content_type="text/html"))
        self.assertEqual(extract.body_text(msg), "Hello & welcome")

    def test_body_text_drops_stylesheet_and_script_content(self):
        html = ("<html><head><style>td { color: #333333; } a { color: #0867ec }</style>"
                "<script>var x = 888888;</script></head><body><p>Hello&nbsp;&amp; welcome</p></body></html>")
        msg = MailMessage.from_bytes(raw_mail(ALIAS, "Hi", html, content_type="text/html"))
        self.assertEqual(extract.body_text(msg), "Hello & welcome")

    def test_html_only_mail_with_css_colors_uses_the_real_code(self):
        # Regression: a real Grok mail is HTML-only and styled with color:#333333.
        html = ("<html><head><style>body { color: #333333; line-height: 24px; } a { color: #0867ec; }"
                ".footer { color: #888888; }</style></head><body>"
                "<table><tr><td style=\"font-weight: bold\">439-729</td></tr></table>"
                "<p>Enter this code to confirm your account.</p></body></html>")
        msg = MailMessage.from_bytes(raw_mail(ALIAS, "Grok confirmation code: 439-729", html,
                                              content_type="text/html"))
        self.assertFalse(msg.text)
        self.assertEqual(extract.extract_otp(msg.subject, extract.body_text(msg)), "439-729")


class TestViews(unittest.TestCase):
    def test_mail_text_escapes_html(self):
        row = {"address": ALIAS, "sender": "<b>x</b>", "subject": "<i>s</i>", "otp": None,
               "body": "a < b & c", "links": ""}
        text = views.mail(row)
        self.assertNotIn("<b>x</b>", text)
        self.assertIn("a &lt; b &amp; c", text)


if __name__ == "__main__":
    unittest.main()
