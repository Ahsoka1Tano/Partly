"""Use the original AI-Shared-Budget process as the only polling bot."""

import os
import runpy
import sys
from secrets import compare_digest

from aiogram.enums import ChatType
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats

from .aisha import COMMANDS


MENU = [
    BotCommand(command="budget", description="Аиша · общий бюджет"),
    BotCommand(command="partly", description="Partly · виртуальные рассрочки"),
    *COMMANDS,
]
PRIVATE = {"/" + item.command for item in MENU} | {"/start"}
INTRO = (
    "Я Аиша. Для общего бюджета напишите «Аиша» или /budget. "
    "Для виртуальных рассрочек Partly используйте /partly. "
    "Данные бюджета и Partly хранятся отдельно."
)


def install(legacy, dispatcher):
    dp = legacy["dp"]

    @dp.startup()
    async def commands(bot):
        me = await bot.get_me()
        if me.username.lower() != os.environ["TELEGRAM_BOT_USERNAME"].lower():
            raise RuntimeError("Aisha username mismatch")
        await bot.set_my_commands(MENU, scope=BotCommandScopeAllPrivateChats())

    @dp.update.outer_middleware()
    async def route(handler, event, data):
        cb = event.callback_query
        if cb and (cb.data or "").startswith("aisha:"):
            return await dispatcher.feed_update(data["bot"], event)
        msg = event.message
        if msg and msg.chat.type == ChatType.PRIVATE and msg.text:
            text = msg.text.strip().lower()
            command = text.partition(" ")[0].partition("@")[0]
            if command == "/budget":
                return await legacy["on_text"](msg.model_copy(update={"text": "Аиша"}))
            if command == "/start" and " " not in text:
                await msg.answer(INTRO)
            if command in PRIVATE or text in {
                "аиша partly", "аиша, partly", "аиша, баланс", "аиша платежи",
                "аиша, почему такой лимит?", "аиша решение",
            }:
                return await dispatcher.feed_update(data["bot"], event)
        return await handler(event, data)


async def run(script, dispatcher, token):
    if not compare_digest(os.environ.get("BOT_TOKEN", ""), token):
        raise RuntimeError("Aisha and Partly must use the same Telegram bot")
    if packages := os.getenv("PARTLY_AISHA_PACKAGES"):
        # Optional receipt, spreadsheet and chart libraries from Aisha's venv.
        sys.path.append(packages)
    os.environ.update(ENABLE_WEB="false", MINIAPP_URL="")
    legacy = runpy.run_path(script, run_name="aisha_budget")
    install(legacy, dispatcher)
    await legacy["main"]()
