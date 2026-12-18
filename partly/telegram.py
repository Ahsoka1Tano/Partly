import asyncio
import logging
import re
from os import getenv
from secrets import token_urlsafe
from time import time

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import (
    BotCommandScopeAllPrivateChats,
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
)
from dotenv import load_dotenv
from sqlalchemy import select

from . import aisha, personal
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
    invalid = "Ссылка недействительна. Создайте новую в настройках Partly."
    if not re.fullmatch(r"[a-zA-Z0-9_-]{32}", code):
        return invalid
    with transaction(engine, write=True) as db:
        link = db.scalar(
            select(TelegramLink).where(TelegramLink.digest == session_digest(code))
        )
        if not link or link.expires <= time():
            return invalid
        owner = db.scalar(select(User).where(User.telegram_chat == str(chat)))
        if owner and owner.id != link.user_id:
            return "Этот чат уже подключён к другому профилю Partly."
        user = db.get(User, link.user_id)
        user.telegram_chat = str(chat)
        personal.migrate(db, user)
        db.delete(link)
        return "Partly подключён. Здесь будут появляться напоминания о виртуальных платежах."


async def send_notice(chat, text):
    token = getenv("TELEGRAM_BOT_TOKEN")
    if token:
        try:
            async with Bot(token) as bot:
                await bot.send_message(
                    int(chat), f"Аиша · Partly\n\n{text}",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[aisha.site_button("payments")]]),
                )
        except (TelegramAPIError, ValueError, TimeoutError, OSError) as error:
            logger.warning("Telegram delivery error (%s)", type(error).__name__)


def create_dispatcher(engine):
    dispatcher = Dispatcher()

    @dispatcher.message(CommandStart(), F.chat.type == ChatType.PRIVATE)
    async def start(message: Message, command: CommandObject):
        if command.args:
            result = await asyncio.to_thread(bind, engine, command.args, message.chat.id)
            _, keyboard = await asyncio.to_thread(aisha.reply, engine, message.chat.id, "help")
            await message.answer(f"Аиша · {result}", reply_markup=keyboard, parse_mode=None)
            return
        text, keyboard = await asyncio.to_thread(aisha.reply, engine, message.chat.id, "help")
        await message.answer(text, reply_markup=keyboard, parse_mode=None)

    @dispatcher.message(F.chat.type == ChatType.PRIVATE, F.text)
    async def request(message: Message):
        command = aisha.command_for(message.text)
        text, keyboard = await asyncio.to_thread(aisha.reply, engine, message.chat.id, command)
        await message.answer(text, reply_markup=keyboard, parse_mode=None)

    @dispatcher.callback_query(F.data.startswith("aisha:"))
    async def edit_menu(callback: CallbackQuery):
        await callback.answer()
        message = callback.message
        if (not isinstance(message, Message) or message.chat.type != ChatType.PRIVATE
                or callback.from_user.id != message.chat.id):
            return
        command = callback.data.split(":", 1)[1]
        text, keyboard = await asyncio.to_thread(aisha.reply, engine, message.chat.id, command)
        try:
            await message.edit_text(text, reply_markup=keyboard, parse_mode=None)
        except TelegramBadRequest as exc:
            if "message is not modified" not in exc.message.lower():
                raise

    return dispatcher


async def poll():
    load_dotenv()
    token = getenv("TELEGRAM_BOT_TOKEN")
    if not configured_bot() or not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_BOT_USERNAME")
    engine = engine_from_env()
    initialize(engine)
    dispatcher = create_dispatcher(engine)

    try:
        if script := getenv("PARTLY_AISHA_SCRIPT"):
            from .aisha_bridge import run

            await run(script, dispatcher, token, engine)
            return
        async with Bot(token) as bot:
            await bot.set_my_commands(aisha.COMMANDS, scope=BotCommandScopeAllPrivateChats())
            await dispatcher.start_polling(bot, close_bot_session=False)
    finally:
        engine.dispose()


if __name__ == "__main__":
    asyncio.run(poll())
