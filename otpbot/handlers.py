"""Telegram handlers: everything is driven by buttons, only /start is a command."""

import secrets
import pyotp

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from . import config, db, keyboards as kb, views


class NewEmail(StatesGroup):
    name = State()


class TotpSetup(StatesGroup):
    secret = State()


router = Router(name="owner")
router.message.filter(F.from_user.id == config.OWNER_ID)
router.callback_query.filter(F.from_user.id == config.OWNER_ID)


async def _edit(cb: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            raise


# ---------- keyboard buttons ----------
@router.message(CommandStart())
@router.message(Command("help"))
async def start(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(views.WELCOME, reply_markup=kb.main_menu())


@router.message(F.text == kb.BTN_NEW)
async def new_email(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("➕ <b>New email</b>\nHow should it be named?", reply_markup=kb.new_email_menu())


@router.message(F.text == kb.BTN_LIST)
async def my_emails(m: Message, state: FSMContext):
    await state.clear()
    aliases = db.active_aliases()
    if not aliases:
        return await m.answer("No active emails yet.", reply_markup=kb.create_first_menu())
    await m.answer(views.alias_list(aliases), reply_markup=kb.alias_list(aliases))


@router.message(F.text == kb.BTN_INBOX)
async def show_inbox(m: Message, state: FSMContext):
    await state.clear()
    messages = db.recent_messages()
    if not messages:
        return await m.answer("📭 Inbox is empty. Mails sent to your emails show up here.")
    await m.answer(views.inbox(messages), reply_markup=kb.inbox(messages))


@router.message(F.text == kb.BTN_TOTP)
async def show_totp(m: Message, state: FSMContext):
    await state.clear()
    secret = db.get_totp_secret()
    if not secret:
        return await m.answer(
            "🔐 <b>Authenticator কোড</b>\n\nশুরু করতে Authenticator app-এর setup key যোগ করুন।",
            reply_markup=kb.totp_setup(),
        )
    await m.answer(views.totp_code(pyotp.TOTP(secret).now()), reply_markup=kb.totp_code())


@router.message(F.text == kb.BTN_DELETE)
async def delete_email(m: Message, state: FSMContext):
    await state.clear()
    aliases = db.active_aliases()
    if not aliases:
        return await m.answer("Nothing to delete — you have no active emails.")
    await m.answer("🗑 <b>Delete an email</b>\nPick the one to remove:", reply_markup=kb.delete_menu(aliases))


@router.message(F.text == kb.BTN_HELP)
async def help_(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(views.help_text())


# ---------- new email flow ----------
@router.callback_query(F.data == "new:menu")
async def cb_new_menu(cb: CallbackQuery):
    await _edit(cb, "➕ <b>New email</b>\nHow should it be named?", kb.new_email_menu())
    await cb.answer()


@router.callback_query(F.data == "totp:add")
async def cb_totp_add(cb: CallbackQuery, state: FSMContext):
    await state.set_state(TotpSetup.secret)
    await _edit(
        cb,
        "🔐 <b>Authenticator key যোগ করুন</b>\n\nAuthenticator app-এর Base32 setup key পাঠান। সংরক্ষণের আগে সেটি যাচাই করা হবে।",
        kb.totp_cancel(),
    )
    await cb.answer()


@router.message(TotpSetup.secret, F.text)
async def got_totp_secret(m: Message, state: FSMContext):
    secret = "".join(m.text.split()).upper()
    try:
        totp = pyotp.TOTP(secret)
        totp.now()
    except (ValueError, TypeError):
        return await m.answer("Setup key-টি সঠিক নয়। আবার Base32 key পাঠান।", reply_markup=kb.totp_cancel())
    db.set_totp_secret(secret)
    await state.clear()
    try:
        await m.delete()
    except TelegramAPIError:
        await m.answer(
            "✅ Authenticator key সংরক্ষিত। এই chat থেকে setup key-সহ message-টি মুছে দিন।",
            reply_markup=kb.totp_code(),
        )
    else:
        await m.answer("✅ Authenticator key সংরক্ষিত; setup key-সহ message মুছে দেওয়া হয়েছে।", reply_markup=kb.totp_code())
    await m.answer(views.totp_code(totp.now()), reply_markup=kb.totp_code())


@router.callback_query(F.data == "totp:code")
async def cb_totp_code(cb: CallbackQuery):
    secret = db.get_totp_secret()
    if not secret:
        await cb.answer("কোনো Authenticator key নেই")
        return await _edit(cb, "এখনো Authenticator key যোগ করা হয়নি।", kb.totp_setup())
    await _edit(cb, views.totp_code(pyotp.TOTP(secret).now()), kb.totp_code())
    await cb.answer("কোড নতুন করা হয়েছে")


@router.callback_query(F.data == "totp:remove")
async def cb_totp_remove(cb: CallbackQuery):
    db.delete_totp_secret()
    await _edit(cb, "🗑 Authenticator key মুছে দেওয়া হয়েছে।", kb.totp_setup())
    await cb.answer("মুছে দেওয়া হয়েছে")


@router.callback_query(F.data == "new:random")
async def cb_new_random(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    alias = db.create_alias(secrets.token_hex(3))
    await _edit(cb, views.alias_ready(alias), kb.alias_card(alias))
    await cb.answer("Created")


@router.callback_query(F.data == "new:custom")
async def cb_new_custom(cb: CallbackQuery, state: FSMContext):
    await state.set_state(NewEmail.name)
    await _edit(
        cb,
        "✏️ <b>Send me the name</b>\nLetters, digits, <code>.</code> <code>_</code> <code>-</code> (max 30).",
        kb.cancel_menu(),
    )
    await cb.answer()


@router.message(NewEmail.name, F.text)
async def got_name(m: Message, state: FSMContext):
    tag = db.normalize_tag(m.text)
    if not tag:
        return await m.answer("That name has no usable characters. Try letters, digits, . _ -",
                              reply_markup=kb.cancel_menu())
    await state.clear()
    alias = db.create_alias(tag)
    await m.answer(views.alias_ready(alias), reply_markup=kb.alias_card(alias))


# ---------- delete flow ----------
@router.callback_query(F.data.startswith("del:"))
async def cb_delete(cb: CallbackQuery):
    alias = db.get_active_alias(int(cb.data.split(":")[1]))
    if not alias:
        await cb.answer("Already deleted", show_alert=False)
        return await _edit(cb, "That email no longer exists.")
    await _edit(
        cb,
        f"Delete <code>{alias['address']}</code>?\nMails sent to it will no longer be forwarded.",
        kb.confirm_delete(alias["id"]),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("delok:"))
async def cb_delete_confirm(cb: CallbackQuery):
    alias = db.get_active_alias(int(cb.data.split(":")[1]))
    if not alias:
        await cb.answer("Already deleted")
        return await _edit(cb, "That email no longer exists.")
    db.deactivate_alias(alias["id"])
    await _edit(cb, f"🗑 Deleted <code>{alias['address']}</code>")
    await cb.answer("Deleted")


@router.callback_query(F.data == "cancel")
async def cb_cancel(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await _edit(cb, "Cancelled.")
    await cb.answer()


# ---------- inbox ----------
@router.callback_query(F.data == "inbox")
async def cb_inbox(cb: CallbackQuery):
    messages = db.recent_messages()
    if not messages:
        await cb.answer("Inbox is empty")
        return
    await _edit(cb, views.inbox(messages), kb.inbox(messages))
    await cb.answer("Updated")


@router.callback_query(F.data.startswith("msg:"))
async def cb_view_message(cb: CallbackQuery):
    message = db.get_message(int(cb.data.split(":")[1]))
    if not message:
        return await cb.answer("Message not found", show_alert=True)
    await cb.message.answer(views.mail(message), reply_markup=kb.mail_card(message))
    await cb.answer()


# ---------- anything else ----------
@router.message(F.text)
async def fallback(m: Message):
    await m.answer("Please use the buttons below 👇", reply_markup=kb.main_menu())
