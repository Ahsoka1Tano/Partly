"""Private Partly views for Aisha, shared by commands and inline buttons."""

import re
from os import getenv

from aiogram.types import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import select

from .agents import human_day, limit_sentence, rub
from .database import transaction
from .finance import overview, profile
from .models import Quote, User
from .risk import forecast

TRIGGER = "аиша"
BUTTON_LOOK = {
    "balance": ("💳", "Баланс"),
    "limit": ("📊", "Лимит"),
    "plans": ("🛍", "Рассрочки"),
    "payments": ("📅", "Платежи"),
    "decision": ("💬", "Последнее решение"),
}
COMMANDS = [
    BotCommand(command="help", description="Меню Аиши"),
    *(BotCommand(command=key, description=label) for key, (_, label) in BUTTON_LOOK.items()),
]
ALIASES = {
    "": "help", "меню": "help", "помощь": "help", "итоги": "balance",
    "решение": "decision", "почему": "decision", "почему отказ": "decision",
    "почему такой лимит": "limit", "график": "payments", "рассрочка": "plans",
    **{label.lower(): key for key, (_, label) in BUTTON_LOOK.items()},
}
WELCOME = (
    "Я Аиша, ваш помощник в Partly. Чем могу помочь?\n\n"
    "Нажмите кнопку или напишите «Аиша, баланс», «Аиша платежи» "
    "или «Аиша, почему такой лимит?». Все суммы виртуальные."
)
CONNECT = (
    "Откройте профиль Partly → «Подключить Telegram» и нажмите Start "
    "по одноразовой ссылке. Она действует 10 минут."
)


def command_for(text):
    normalized = text.lower().replace("ё", "е").strip()
    if normalized.startswith("/"):
        command = normalized.split()[0].split("@")[0][1:]
        return command if command in BUTTON_LOOK else "help"
    request = re.sub(rf"^{TRIGGER}\b[\s,:!]*", "", normalized).rstrip("?!.")
    return ALIASES.get(request, "help")


def site_button(section):
    base = getenv("PARTLY_PUBLIC_URL") or "https://partly.mooo.com"
    return InlineKeyboardButton(text="Открыть Partly ↗", url=f"{base.rstrip('/')}#{section}")


def menu_button(key):
    emoji, label = BUTTON_LOOK[key]
    return InlineKeyboardButton(text=f"{emoji} {label}", callback_data=f"aisha:{key}")


def help_keyboard(linked=True):
    rows = [
        [menu_button("balance"), menu_button("limit")],
        [menu_button("plans"), menu_button("payments")],
        [menu_button("decision")],
    ] if linked else []
    rows.append([site_button("finance" if linked else "settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def latest_decision(db, user_id):
    quote = db.scalar(
        select(Quote).where(Quote.user_id == user_id).order_by(Quote.id.desc()).limit(1)
    )
    if not quote:
        return "Пока нет решений. Выберите товар в Partly и запросите оплату частями."
    result = quote.decision
    status = "Одобрено" if result["approved"] else "Отказ"
    source = "GigaChat" if result.get("mode") == "gigachat" else "Шаблонный режим"
    return (
        f"{status} · {human_day(quote.day)} · {rub(result['total'])}\n"
        f"{result['text']}\n{source}"
    )


def schedule(data, plans):
    orders = {order["id"]: order for order in data["orders"]}
    lines = []
    seen = set()
    for payment in data["payments"]:
        if payment["status"] == "paid":
            continue
        order_id = payment["order_id"]
        if plans and order_id in seen:
            continue
        seen.add(order_id)
        order = orders[order_id]
        name = order["items"][0]["name"]
        if len(order["items"]) > 1:
            name += f" и ещё {len(order['items']) - 1}"
        label = "Просрочен" if payment["status"] == "overdue" else "Взнос"
        lines.append(
            f"№{order_id} · {name}\n{label} {human_day(payment['due'])} · {rub(payment['amount'])}"
        )
    if not lines:
        return "Активных рассрочек нет." if plans else "Неоплаченных взносов нет."
    title = f"Рассрочки: {data['active']} · долг {rub(data['debt'])}" if plans else "Ближайшие платежи"
    if len(lines) > 10:
        lines = lines[:10] + ["Полный список доступен в Partly."]
    return "\n\n".join([title, *lines])


def reply(engine, chat, command):
    with transaction(engine) as db:
        user = db.scalar(select(User).where(User.telegram_chat == str(chat)))
        if not user:
            return f"Я Аиша, ваш помощник в Partly.\n\n{CONNECT}", help_keyboard(False)
        if command == "decision":
            text = latest_decision(db, user.id)
        elif command == "limit":
            text = limit_sentence(forecast(profile(db, user.id)))
        elif command in ("plans", "payments", "balance"):
            data = overview(db, user)
            if command == "balance":
                text = (
                    f"Виртуальный баланс: {rub(data['balance'])}\n"
                    f"Лимит оплаты частями: {rub(data['limit'])}\n"
                    f"Долг по рассрочкам: {rub(data['debt'])}"
                )
            else:
                text = schedule(data, command == "plans")
        else:
            text = WELCOME
        return text, help_keyboard()
