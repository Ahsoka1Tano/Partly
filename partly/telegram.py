import asyncio
import logging
import re
from os import getenv
from secrets import token_urlsafe
from time import time

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import Message
from dotenv import load_dotenv
from sqlalchemy import select

from .auth import session_digest
from .database import engine_from_env, initialize, transaction
from .models import TelegramLink, User

logger = logging.getLogger(__name__)


def configured_bot():
    name = getenv("TELEGRAM_BOT_USERNAME", "")
    return (
        name
        if getenv("TELEGRAM_BOT_TOKEN") and re.fullmatch(r"[a-zA-Z0-9_]{5,32}", name)
        else ""
    )


def pairing_link(db, user, bot):
    code = token_urlsafe(24)
    db.merge(
        TelegramLink(
            user_id=user.id, digest=session_digest(code), expires=int(time()) + 600
        )
    )
    return f"https://t.me/{bot}?start={code}"


def bind(engine, code, chat):
    with transaction(engine, write=True) as db:
        link = db.scalar(
            select(TelegramLink).where(TelegramLink.digest == session_digest(code))
        )
        if not link or link.expires <= time():
            return "Ссылка недействительна. Создайте новую в настройках Partly."
        owner = db.scalar(select(User).where(User.telegram_chat == str(chat)))
        if owner and owner.id != link.user_id:
            return "Этот чат уже подключён к другому профилю Partly."
        db.get(User, link.user_id).telegram_chat = str(chat)
        db.delete(link)
        return "Partly подключён. Здесь будут появляться напоминания о виртуальных платежах."


async def send_notice(chat, text):
    token = getenv("TELEGRAM_BOT_TOKEN")
    if token:
        try:
            async with Bot(token) as bot:
                await bot.send_message(int(chat), text)
        except (TelegramAPIError, ValueError, TimeoutError, OSError) as error:
            logger.warning("Telegram delivery error (%s)", type(error).__name__)


async def poll():
    load_dotenv()
    token = getenv("TELEGRAM_BOT_TOKEN")
    if not configured_bot() or not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME")
    engine = engine_from_env()
    initialize(engine)
    dispatcher = Dispatcher()

    @dispatcher.message(CommandStart(), F.chat.type == ChatType.PRIVATE)
    async def start(message: Message, command: CommandObject):
        instruction = (
            "Чтобы подключить уведомления, откройте ссылку из настроек Partly."
        )
        if command.args and len(command.args) == 32:
            instruction = await asyncio.to_thread(
                bind, engine, command.args, message.chat.id
            )
        await message.answer(instruction)

    try:
        async with Bot(token) as bot:
            await dispatcher.start_polling(bot, close_bot_session=False)
    finally:
        engine.dispose()


if __name__ == "__main__":
    asyncio.run(poll())
