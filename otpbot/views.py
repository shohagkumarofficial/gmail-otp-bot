"""Message texts (Telegram HTML)."""

from html import escape
import time

from . import config, db

WELCOME = (
    "👋 <b>Temp Mail OTP Bot</b>\n\n"
    "Create a throwaway email, use it to sign up anywhere, and the verification "
    "code lands right here.\n\n"
    "Use the buttons below 👇"
)


def help_text() -> str:
    return (
        "ℹ️ <b>How it works</b>\n\n"
        "1. Tap <b>➕ New Email</b> and pick a name.\n"
        "2. Use that address on any website.\n"
        "3. The OTP or verification link is forwarded to this chat.\n"
        "4. Add an Authenticator setup key from <b>🔐 2FA Code</b> to generate TOTP codes.\n\n"
        f"📬 Mailbox: <code>{escape(config.BASE)}@{escape(config.DOMAIN)}</code>\n"
        f"📋 Active emails: <b>{db.count_active_aliases()}</b>\n"
        f"📥 Mails received: <b>{db.count_messages()}</b>\n"
        f"⏱ Checked every {config.POLL_SECONDS}s"
    )


def totp_code(code: str, interval: int = 30) -> str:
    remaining = interval - (int(time.time()) % interval)
    return f"🔐 <b>Authenticator কোড</b>\n\n<code>{escape(code)}</code>\n\n⏳ নতুন কোড আসবে {remaining}s পরে"


def alias_ready(alias) -> str:
    return (
        "✅ <b>Your email is ready</b>\n"
        f"<code>{escape(alias['address'])}</code>\n\n"
        "Tap the address to copy it, then use it to sign up."
    )


def alias_list(aliases) -> str:
    lines = [f"{i}. <code>{escape(a['address'])}</code>" for i, a in enumerate(aliases, 1)]
    return f"📋 <b>Your active emails ({len(aliases)})</b>\n\n" + "\n".join(lines)


def inbox(messages) -> str:
    lines = ["📥 <b>Last mails</b>\n"]
    for m in messages:
        otp = f" — <code>{escape(m['otp'])}</code>" if m["otp"] else ""
        lines.append(f"• {escape(m['address'])}\n  {escape((m['subject'] or '')[:80])}{otp}")
    return "\n".join(lines)


def mail(message) -> str:
    parts = [
        f"📧 <b>{escape(message['address'])}</b>",
        f"From: {escape(message['sender'] or '')}",
        f"Subject: {escape((message['subject'] or '')[:200])}",
    ]
    if message["otp"]:
        parts.append(f"\n🔑 OTP: <code>{escape(message['otp'])}</code>")
    else:
        parts.append(f"\n{escape(message['body'] or '')}")
    for link in (message["links"] or "").split("\n"):
        if link:
            parts.append(f"\n🔗 {escape(link[:500])}")
    return "\n".join(parts)
