"""Colourful keyboards. Button styles need a recent Telegram client; older
clients simply show the default look."""

from urllib.parse import urlparse

from aiogram.types import (
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

PRIMARY, SUCCESS, DANGER = "primary", "success", "danger"  # blue, green, red

BTN_NEW = "➕ New Email"
BTN_LIST = "📋 My Emails"
BTN_INBOX = "📥 Inbox"
BTN_DELETE = "🗑 Delete Email"
BTN_HELP = "ℹ️ Help"
BTN_TOTP = "🔐 2FA কোড"
MENU_LABELS = (BTN_NEW, BTN_LIST, BTN_INBOX, BTN_DELETE, BTN_TOTP, BTN_HELP)

MAX_BUTTON_URL = 512


def main_menu() -> ReplyKeyboardMarkup:
    """Persistent keyboard shown under the message box."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_NEW, style=SUCCESS), KeyboardButton(text=BTN_LIST, style=PRIMARY)],
            [KeyboardButton(text=BTN_INBOX, style=PRIMARY), KeyboardButton(text=BTN_DELETE, style=DANGER)],
            [KeyboardButton(text=BTN_TOTP, style=SUCCESS)],
            [KeyboardButton(text=BTN_HELP)],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Choose an action below",
    )


def _cb(text: str, data: str, style: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data, style=style)


def _copy(text: str, value: str, style: str | None = None) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, copy_text=CopyTextButton(text=value), style=style)


def new_email_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_cb("🎲 Random name", "new:random", SUCCESS), _cb("✏️ Custom name", "new:custom", PRIMARY)],
        [_cb("✖ Cancel", "cancel", DANGER)],
    ])


def cancel_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_cb("✖ Cancel", "cancel", DANGER)]])


def create_first_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_cb("➕ Create one", "new:menu", SUCCESS)]])


def alias_card(alias) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_copy("📋 Copy address", alias["address"], SUCCESS)],
        [_cb("🗑 Delete", f"del:{alias['id']}", DANGER)],
    ])


def alias_list(aliases) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_copy(f"📋 {a['address']}", a["address"], PRIMARY), _cb("🗑", f"del:{a['id']}", DANGER)]
        for a in aliases
    ])


def delete_menu(aliases) -> InlineKeyboardMarkup:
    rows = [[_cb(f"🗑 {a['address']}", f"del:{a['id']}", DANGER)] for a in aliases]
    rows.append([_cb("↩ Back", "cancel", PRIMARY)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_delete(alias_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        _cb("✅ Yes, delete", f"delok:{alias_id}", DANGER),
        _cb("↩ Cancel", "cancel", PRIMARY),
    ]])


def inbox(messages) -> InlineKeyboardMarkup:
    rows = []
    for m in messages:
        row = []
        if m["otp"]:
            row.append(_copy(f"📋 {m['otp']}", m["otp"], SUCCESS))
        row.append(_cb("👁 View", f"msg:{m['id']}", PRIMARY))
        rows.append(row)
    rows.append([_cb("🔄 Refresh", "inbox", PRIMARY)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def is_button_url(url: str) -> bool:
    parts = urlparse(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc) and len(url) <= MAX_BUTTON_URL


def mail_card(message) -> InlineKeyboardMarkup | None:
    """Buttons under a forwarded mail: copy the OTP, open the links."""
    rows = []
    if message["otp"]:
        rows.append([_copy(f"📋 Copy OTP  {message['otp']}", message["otp"], SUCCESS)])
    links = [u for u in (message["links"] or "").split("\n") if u]
    for i, url in enumerate(links, 1):
        if is_button_url(url):
            rows.append([InlineKeyboardButton(text=f"🔗 Open link {i}", url=url, style=PRIMARY)])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def totp_setup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_cb("➕ Authenticator key যোগ করুন", "totp:add", SUCCESS)]])


def totp_code() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_cb("🔄 কোড নতুন করুন", "totp:code", PRIMARY), _cb("🗑 Key মুছুন", "totp:remove", DANGER)],
    ])


def totp_cancel() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_cb("✖ Cancel", "cancel", DANGER)]])
