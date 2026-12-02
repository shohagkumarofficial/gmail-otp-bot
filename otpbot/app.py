"""Application wiring: dispatcher, startup tasks and the IMAP thread."""

import asyncio
import logging
import threading

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import MenuButtonDefault

from . import config, db, keyboards, mail
from .handlers import router

log = logging.getLogger("gmail-otp-bot")

dp = Dispatcher()
dp.include_router(router)


async def setup_bot(bot: Bot) -> None:
    """Drop the old slash-command menu and show the button keyboard."""
    try:
        await bot.delete_my_commands()
        await bot.set_chat_menu_button(menu_button=MenuButtonDefault())
        await bot.send_message(
            config.OWNER_ID,
            "🟢 <b>Bot is online</b>\nUse the buttons below 👇",
            reply_markup=keyboards.main_menu(),
        )
    except TelegramAPIError as exc:
        log.warning("startup setup skipped: %s", exc)


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db.init_db()
    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await setup_bot(bot)
    loop = asyncio.get_running_loop()
    threading.Thread(target=mail.mail_worker, args=(loop, bot), daemon=True, name="imap-worker").start()
    await dp.start_polling(bot)
