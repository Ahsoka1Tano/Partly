"""Use the original AI-Shared-Budget process as the only polling bot."""

import os
import re
import runpy
import sys
from secrets import compare_digest

from aiogram.enums import ChatType
from aiogram.methods import EditMessageText, SendMessage, SendPhoto
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    WebAppInfo,
)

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


def mini_button(base, chat, group=None):
    label = "Открыть приложение"
    if chat < 0:
        bot = os.environ["TELEGRAM_BOT_USERNAME"]
        return InlineKeyboardButton(text=label, url=f"https://t.me/{bot}?start=budget_n{-chat}")
    url = base + (f"?tgWebAppStartParam={group}" if group else "")
    return InlineKeyboardButton(text=label, web_app=WebAppInfo(url=url))


def install(legacy, dispatcher, engine=None):
    dp = legacy["dp"]
    base = os.getenv("PARTLY_AISHA_WEB")
    if engine is not None and os.getenv("PARTLY_AISHA_DB"):
        from .aisha_personal import install_personal
        install_personal(legacy, engine)

    async def add_launch(make_request, bot, method):
        if isinstance(method, (SendMessage, SendPhoto, EditMessageText)) and isinstance(method.chat_id, int):
            markup = method.reply_markup or InlineKeyboardMarkup(inline_keyboard=[])
            if isinstance(markup, InlineKeyboardMarkup) and not any(
                b.web_app or (b.url and "?start=budget_" in b.url)
                for row in markup.inline_keyboard for b in row
            ):
                method.reply_markup = InlineKeyboardMarkup(inline_keyboard=[
                    *markup.inline_keyboard, [mini_button(base, method.chat_id)]
                ])
        return await make_request(bot, method)

    @dp.startup()
    async def commands(bot):
        me = await bot.get_me()
        if me.username.lower() != os.environ["TELEGRAM_BOT_USERNAME"].lower():
            raise RuntimeError("Aisha username mismatch")
        await bot.set_my_commands(MENU, scope=BotCommandScopeAllPrivateChats())
        if base:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
                text="Бюджет", web_app=WebAppInfo(url=base)
            ))
            bot.session.middleware(add_launch)

    @dp.update.outer_middleware()
    async def route(handler, event, data):
        cb = event.callback_query
        if cb and (cb.data or "").startswith("aisha:"):
            return await dispatcher.feed_update(data["bot"], event)
        msg = event.message
        if msg and msg.chat.type == ChatType.PRIVATE and msg.text:
            text = msg.text.strip().lower()
            command = text.partition(" ")[0].partition("@")[0]
            launch = re.fullmatch(r"/start budget(?:_(n[0-9]{1,16}))?", text)
            if base and launch:
                button = mini_button(base, msg.chat.id, launch[1])
                return await msg.answer(
                    "Откройте бюджет группы в Аише.",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
                )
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


async def run(script, dispatcher, token, engine):
    if not compare_digest(os.environ.get("BOT_TOKEN", ""), token):
        raise RuntimeError("Aisha and Partly must use the same Telegram bot")
    if packages := os.getenv("PARTLY_AISHA_PACKAGES"):
        # Optional receipt, spreadsheet and chart libraries from Aisha's venv.
        sys.path.append(packages)
    os.environ.update(ENABLE_WEB="false", MINIAPP_URL="")
    legacy = runpy.run_path(script, run_name="aisha_budget")
    install(legacy, dispatcher, engine)
    await legacy["main"]()
