import asyncio
from datetime import date, timedelta
from os import getenv

from sqlalchemy import delete, select

from .agents import REMINDER, classify_reminder
from .database import transaction
from .finance import create_wallet, pay, post, today
from .models import (
    Clock,
    Installment,
    Ledger,
    Notice,
    Order,
    Quote,
    Rating,
    Selection,
    User,
    Wallet,
)
from .telegram import configured_bot, send_notice


def weekly_cashflow(db, day):
    """Credit a week of the profile's monthly income, then spend a week of its
    monthly expenses, never below a zero balance."""
    for wallet in db.scalars(select(Wallet).order_by(Wallet.user_id)):
        post(db, wallet, wallet.income * 7 // 30, "salary", day)
        post(db, wallet, -min(wallet.balance, wallet.expenses * 7 // 30), "living", day)


def product_label(order):
    names = [item["name"] for item in order.items]
    return names[0] if len(names) == 1 else f"{names[0]} и ещё {len(names) - 1}"


def advance(db):
    day = today(db) + timedelta(days=7)
    db.get(Clock, 1).today = day
    pending = db.execute(
        select(Installment, Order)
        .join(Order)
        .where(Installment.paid.is_(None), Installment.due <= day + timedelta(days=7))
        .order_by(Installment.due, Installment.id)
    ).all()
    # Payments due this week are collected first; the week's income arrives after.
    for payment, order in pending:
        if payment.due <= day:
            wallet = db.get(Wallet, order.user_id)
            if wallet.balance >= payment.amount:
                pay(db, wallet, payment, day)
            else:
                payment.failed_on = payment.failed_on or day
    if getenv("PARTLY_WEEKLY_CASHFLOW", "true").lower() == "true":
        weekly_cashflow(db, day)
    existing = {
        (payment_id, kind)
        for payment_id, kind in db.execute(select(Notice.installment_id, Notice.kind))
    }
    notices = []
    for payment, order in pending:
        if payment.paid:
            continue
        kind = "overdue" if payment.failed_on else "upcoming"
        if (payment.id, kind) in existing:
            continue
        wallet = db.get(Wallet, order.user_id)
        facts = {
            "overdue": kind == "overdue",
            "amount": payment.amount,
            "balance": wallet.balance,
            "due": payment.due,
            "product": product_label(order),
        }
        state = classify_reminder(facts)
        row = Notice(
            user_id=order.user_id,
            installment_id=payment.id,
            day=day,
            kind=kind,
            text=state["reference"],
            mode="template",
        )
        db.add(row)
        db.flush()
        notices.append({"id": row.id, **facts, "due": payment.due.isoformat()})
    return {"today": day.isoformat(), "notices": notices}


def enrich_notices(engine, notices):
    for notice in notices:
        state = REMINDER.invoke({**notice, "due": date.fromisoformat(notice["due"])})
        chat = None
        with transaction(engine, write=True) as db:
            row = db.get(Notice, notice["id"])
            if not row:
                continue
            if state["mode"] == "gigachat":
                row.text, row.mode = state["text"], state["mode"]
            user = db.get(User, row.user_id)
            if configured_bot() and user.telegram_chat and not row.telegram_attempted:
                row.telegram_attempted = True
                chat = user.telegram_chat
            text = row.text
        if chat:
            asyncio.run(send_notice(chat, text))


def reset_demo(db, user: User):
    orders = select(Order.id).where(Order.user_id == user.id)
    for model in (Ledger, Notice, Rating, Quote, Selection):
        db.execute(delete(model).where(model.user_id == user.id))
    db.execute(delete(Installment).where(Installment.order_id.in_(orders)))
    db.execute(delete(Order).where(Order.user_id == user.id))
    db.execute(delete(Wallet).where(Wallet.user_id == user.id))
    create_wallet(db, user.id, demo=True)


def balance_event(db, wallet, kind, amount):
    if kind == "drain":
        post(db, wallet, -wallet.balance, "expense", today(db))
    else:
        post(db, wallet, amount if kind == "income" else -amount, kind, today(db))
    return {"balance": wallet.balance}
