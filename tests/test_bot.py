"""Offline end-to-end tests for bot.py.

Everything inside bot.py runs for real here: config parsing, the SQLite
storage, the aiogram handlers and the IMAP message pipeline. Only the two
external services are stubbed, so the suite needs no credentials, no network
and touches no production database.

Run with:  .venv/bin/python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import datetime as dt
import os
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

import bot  # noqa: E402  (env must be set before importing the bot)
from aiogram import Bot  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.methods import SendMessage  # noqa: E402
from aiogram.types import Chat, Message, Update, User  # noqa: E402
from imap_tools import MailMessage  # noqa: E402

OWNER = 42
STRANGER = 99
ALIAS = "shohag+promo@gmail.com"


def raw_mail(to: str, subject: str, body: str, extra_headers: str = "",
             content_type: str = "text/plain") -> bytes:
    return (
        "From: Security <noreply@service.com>\r\n"
        f"To: {to}\r\n"
        f"Subject: {subject}\r\n"
        f"{extra_headers}"
        f"Content-Type: {content_type}; charset=utf-8\r\n"
        "\r\n"
        f"{body}\r\n"
    ).encode()


def make_mail(raw: bytes, uid: str) -> MailMessage:
    msg = MailMessage.from_bytes(raw)
    msg.uid = uid
    return msg


def make_update(text: str, user_id: int = OWNER) -> Update:
    return Update(
        update_id=1,
        message=Message(
            message_id=1,
            date=dt.datetime.now(dt.timezone.utc),
            chat=Chat(id=user_id, type="private"),
            from_user=User(id=user_id, is_bot=False, first_name="Tester"),
            text=text,
        ),
    )


class FakeSession(BaseSession):
    """Stands in for the aiohttp session and records outgoing sendMessage calls."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[SendMessage] = []

    async def close(self) -> None:
        pass

    async def make_request(self, bot: Bot, method, timeout: int | None = None):
        if not isinstance(method, SendMessage):
            raise AssertionError(f"unexpected Bot API call: {type(method).__name__}")
        self.sent.append(method)
        return Message(
            message_id=len(self.sent),
            date=dt.datetime.now(dt.timezone.utc),
            chat=Chat(id=method.chat_id, type="private"),
        )

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536,
                             raise_for_status=True):
        raise AssertionError(f"unexpected file download: {url}")
        yield b""  # unreachable: keeps this an async generator, as aiogram requires


class BotTestCase(unittest.IsolatedAsyncioTestCase):
    """Real dispatcher, real handlers, empty database per test."""

    async def asyncSetUp(self) -> None:
        bot.init_db()
        for table in ("aliases", "messages", "meta"):
            bot.run(f"DELETE FROM {table}")
        self.session = FakeSession()
        self.bot = Bot(token=os.environ["BOT_TOKEN"], session=self.session)

    async def asyncTearDown(self) -> None:
        await self.bot.session.close()

    async def send(self, text: str, user_id: int = OWNER) -> None:
        await bot.dp.feed_update(self.bot, make_update(text, user_id))

    @property
    def replies(self) -> list[str]:
        return [m.text for m in self.session.sent]


class TestCommandsOverTelegram(BotTestCase):
    async def test_help_answers_owner_and_ignores_everyone_else(self):
        await self.send("/start")
        self.assertEqual(len(self.replies), 1)
        self.assertIn("Temp Mail OTP Bot", self.replies[0])

        await self.send("/start", user_id=STRANGER)
        self.assertEqual(len(self.replies), 1, "non-owner messages must be ignored")

    async def test_alias_lifecycle(self):
        await self.send("/new TestTag")
        self.assertIn("shohag+testtag@gmail.com", self.replies[-1],
                      "tag should be lowercased and prefixed")
        self.assertEqual(len(bot.active_aliases()), 1)

        await self.send("/new")
        self.assertEqual(len(bot.active_aliases()), 2, "random tag should be generated")
        random_addr = bot.active_aliases()[1]["address"]

        await self.send("/list")
        self.assertIn("shohag+testtag@gmail.com", self.replies[-1])
        self.assertIn(random_addr, self.replies[-1])

        await self.send("/delete 1")
        self.assertIn("Deleted", self.replies[-1])
        self.assertEqual([r["address"] for r in bot.run("SELECT address FROM aliases WHERE active=0")],
                         ["shohag+testtag@gmail.com"])
        self.assertEqual([r["address"] for r in bot.active_aliases()], [random_addr])

        await self.send("/list")
        self.assertNotIn("testtag", self.replies[-1])

    async def test_delete_reactivates_and_error_paths(self):
        await self.send("/inbox")
        self.assertEqual(self.replies[-1], "Inbox empty.")

        await self.send("/delete")
        self.assertIn("Usage", self.replies[-1])

        await self.send("/delete nope")
        self.assertEqual(self.replies[-1], "Not found.")

        await self.send("/new promo")
        await self.send("/delete promo")
        self.assertEqual(len(bot.active_aliases()), 0)

        await self.send("/new promo")
        rows = bot.active_aliases()
        self.assertEqual([r["address"] for r in rows], [ALIAS],
                         "re-creating an existing tag must reactivate, not duplicate")
        self.assertEqual(len(bot.run("SELECT id FROM aliases")), 1)


class TestMailPipeline(BotTestCase):
    async def test_otp_mail_is_stored_and_forwarded_to_owner(self):
        await self.send("/new promo")
        msg = make_mail(
            raw_mail(ALIAS, "Your verification code",
                     "Your verification code is 483920. "
                     "Verify: https://service.com/verify?t=abc"),
            uid="11",
        )

        await asyncio.to_thread(bot.handle_message, msg, asyncio.get_running_loop(), self.bot)

        rows = bot.run("SELECT address, subject, otp FROM messages")
        self.assertEqual([(r["address"], r["subject"], r["otp"]) for r in rows],
                         [(ALIAS, "Your verification code", "483920")])
        note = self.replies[-1]
        self.assertIn(ALIAS, note)
        self.assertIn("483920", note)
        self.assertIn("https://service.com/verify?t=abc", note)

    async def test_mail_for_inactive_alias_is_ignored(self):
        await self.send("/new promo")
        await self.send("/delete promo")
        self.session.sent.clear()
        msg = make_mail(raw_mail(ALIAS, "Code", "123456 is your code"), uid="12")

        await asyncio.to_thread(bot.handle_message, msg, asyncio.get_running_loop(), self.bot)

        self.assertEqual(bot.run("SELECT id FROM messages"), [])
        self.assertEqual(self.replies, [])

    async def test_delivered_to_header_is_matched(self):
        # Gmail rewrites To: for forwarded mail, so delivered-to is checked too.
        await self.send("/new promo")
        msg = make_mail(
            raw_mail("forwarded@example.com", "Login code", "123456 is your code",
                     extra_headers=f"Delivered-To: {ALIAS}\r\n"),
            uid="13",
        )

        await asyncio.to_thread(bot.handle_message, msg, asyncio.get_running_loop(), self.bot)

        self.assertEqual([r["otp"] for r in bot.run("SELECT otp FROM messages")], ["123456"])


class StopWorker(BaseException):
    """Escapes the worker's `except Exception` retry loop to finish the test."""


class FakeMailBox:
    """imap_tools.MailBox stand-in that serves one deterministic poll cycle."""

    uids_result: tuple[str, ...] = ()
    messages: list[MailMessage] = []
    logins: list[tuple[str, str, str]] = []
    fetches: list[str] = []

    @classmethod
    def reset(cls) -> None:
        cls.uids_result = ()
        cls.messages = []
        cls.logins = []
        cls.fetches = []

    def __init__(self, host: str) -> None:
        self.host = host
        self.client = SimpleNamespace(noop=lambda: None)

    def login(self, user: str, password: str, folder: str = "INBOX") -> "FakeMailBox":
        FakeMailBox.logins.append((user, password, folder))
        return self

    def __enter__(self) -> "FakeMailBox":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def uids(self) -> tuple[str, ...]:
        return FakeMailBox.uids_result

    def fetch(self, criteria, mark_seen: bool = False, **kwargs):
        FakeMailBox.fetches.append(str(criteria))
        return list(FakeMailBox.messages)


def _stop_sleep(_seconds: float) -> None:
    raise StopWorker


class TestMailWorker(BotTestCase):
    async def run_worker(self) -> None:
        self.session.sent.clear()
        fake_time = SimpleNamespace(sleep=_stop_sleep)
        with mock.patch.object(bot, "MailBox", FakeMailBox), \
                mock.patch.object(bot, "time", fake_time):
            with self.assertRaises(StopWorker):
                await asyncio.to_thread(bot.mail_worker, asyncio.get_running_loop(), self.bot)

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        FakeMailBox.reset()
        await self.send("/new promo")

    async def test_worker_logs_in_and_processes_new_mail(self):
        FakeMailBox.uids_result = ("9",)
        FakeMailBox.messages = [
            make_mail(raw_mail(ALIAS, "Your code", "Your code is 778899"), uid="10")
        ]

        await self.run_worker()

        self.assertEqual(FakeMailBox.logins,
                         [("shohag@gmail.com", "testapppassword", "INBOX")],
                         "app password must be used with spaces stripped")
        self.assertIn("UID 10:*", FakeMailBox.fetches[0], "must resume past the last uid")
        self.assertEqual(bot.get_meta("last_uid"), "10")
        self.assertEqual([r["otp"] for r in bot.run("SELECT otp FROM messages")], ["778899"])
        self.assertIn("778899", self.replies[-1])

    async def test_first_run_skips_mail_older_than_latest_uid(self):
        FakeMailBox.uids_result = ("5",)
        FakeMailBox.messages = [
            make_mail(raw_mail(ALIAS, "Old code", "Your code is 111111"), uid="3")
        ]

        await self.run_worker()

        self.assertEqual(bot.get_meta("last_uid"), "5")
        self.assertEqual(bot.run("SELECT id FROM messages"), [], "old mail must not be imported")
        self.assertEqual(self.replies, [])

    async def test_imap_failure_is_retried_not_fatal(self):
        fake_time = SimpleNamespace(sleep=_stop_sleep)

        def boom(*_args, **_kwargs):
            raise OSError("imap down")

        with mock.patch.object(bot, "MailBox", boom), mock.patch.object(bot, "time", fake_time):
            with self.assertRaises(StopWorker):
                await asyncio.to_thread(bot.mail_worker, asyncio.get_running_loop(), self.bot)


class TestConfigAndParsing(unittest.TestCase):
    def test_env_config_is_parsed(self):
        self.assertEqual(bot.OWNER_ID, OWNER)
        self.assertEqual(bot.BASE, "shohag")
        self.assertEqual(bot.DOMAIN, "gmail.com")
        self.assertEqual(bot.GMAIL_APP_PASSWORD, "testapppassword")
        self.assertEqual(bot.POLL_SECONDS, 1)

    def test_extract_otp(self):
        self.assertEqual(bot.extract_otp("Your verification code",
                                         "Your verification code is 483920."), "483920")
        self.assertEqual(bot.extract_otp("", "123456 is your code"), "123456")
        self.assertEqual(bot.extract_otp("", "আপনার কোড ৯৮৭৬৫৪"), "৯৮৭৬৫৪")
        self.assertIsNone(bot.extract_otp("Hello", "no digits in this message"))

    def test_extract_links_keeps_verification_links_only(self):
        msg = MailMessage.from_bytes(raw_mail(
            ALIAS, "Verify",
            "Open https://service.com/verify?t=abc or https://service.com/confirm "
            "or https://cdn.example.com/logo.png",
        ))
        self.assertEqual(bot.extract_links(msg),
                         ["https://service.com/verify?t=abc", "https://service.com/confirm"])

    def test_body_text_strips_html_and_unescapes(self):
        msg = MailMessage.from_bytes(raw_mail(
            ALIAS, "Hi", "<p>Hello&nbsp;&amp; welcome</p>", content_type="text/html"))
        self.assertEqual(bot.body_text(msg), "Hello & welcome")

    def test_body_text_drops_stylesheet_and_script_content(self):
        html = (
            "<html><head><style>td { color: #333333; } a { color: #0867ec }</style>"
            "<script>var x = 888888;</script></head>"
            "<body><p>Hello&nbsp;&amp; welcome</p></body></html>"
        )
        msg = MailMessage.from_bytes(raw_mail(ALIAS, "Hi", html, content_type="text/html"))
        text = bot.body_text(msg)
        self.assertEqual(text, "Hello & welcome")
        for css_digit in ("333333", "0867", "888888"):
            self.assertNotIn(css_digit, text, f"CSS/script content leaked into body text")

    def test_html_only_mail_with_css_colors_uses_the_real_code(self):
        # Regression: this is the shape of a real Grok confirmation mail, which is
        # HTML-only and styles text with color:#333333. The bot used to report the
        # colour as the OTP instead of the dashed code.
        html = (
            "<html><head><style>"
            "body { color: #333333; line-height: 24px; } a { color: #0867ec; }"
            ".footer { color: #888888; }</style></head><body>"
            "<table><tr><td style=\"font-weight: bold\">439-729</td></tr></table>"
            "<p>Enter this code to confirm your account.</p>"
            "</body></html>"
        )
        msg = MailMessage.from_bytes(raw_mail(
            ALIAS, "Grok confirmation code: 439-729", html, content_type="text/html"))
        self.assertFalse(msg.text, "the regression depends on an HTML-only mail")
        self.assertEqual(
            bot.extract_otp(msg.subject, bot.body_text(msg)), "439-729")

    def test_codes_with_separators_are_extracted_intact(self):
        for code in ("439-729", "439 729", "1234-5678", "839475", "83947521"):
            with self.subTest(code=code):
                self.assertEqual(
                    bot.extract_otp("", f"Your confirmation code: {code}"), code)

    def test_dates_are_not_mistaken_for_codes(self):
        self.assertIsNone(bot.extract_otp("", "Your code expired on 2026-12-02."))


if __name__ == "__main__":
    unittest.main()
