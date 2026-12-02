"""Deliver a stored mail to the owner."""

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import LinkPreviewOptions

from . import config, keyboards, views

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


async def send_mail_card(bot: Bot, message) -> None:
    text = views.mail(message)
    try:
        await bot.send_message(
            config.OWNER_ID, text,
            reply_markup=keyboards.mail_card(message),
            link_preview_options=NO_PREVIEW,
        )
    except TelegramBadRequest as exc:
        # An unusual link can make Telegram reject the buttons; the text still goes out.
        if "BUTTON" not in str(exc).upper():
            raise
        await bot.send_message(config.OWNER_ID, text, link_preview_options=NO_PREVIEW)
