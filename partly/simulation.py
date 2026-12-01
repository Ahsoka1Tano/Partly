import asyncio
from datetime import timedelta

from sqlalchemy import delete, select

from .agents import REMINDER, REMINDERS
from .database import transaction
from .finance import create_wallet, pay, post, today
from .models import (
    Clock,
    Installment,
    Ledger,
    Notice,
    Order,
    Quote,
    Selection,
    User,
    Wallet,
)
from .telegram import configured_bot, send_notice


def advance(db):
    day = today(db) + timedelta(days=7)
    db.get(Clock, 1).today = day
    notices = []
    pending = db.execute(
        select(Installment, Order.user_id)
        .join(Order)
        .where(Installment.paid.is_(None), Installment.due <= day + timedelta(days=7))
        .order_by(Installment.due, Installment.id)
    ).all()
    existing = {
        (payment_id, kind)
        for payment_id, kind in db.execute(select(Notice.installment_id, Notice.kind))
    }
    for payment, user_id in pending:
        wallet = db.get(Wallet, user_id)
        if payment.due <= day and wallet.balance >= payment.amount:
            pay(db, wallet, payment, day)
            continue
        if payment.due <= day:
            payment.failed_on = payment.failed_on or day
        kind = "overdue" if payment.failed_on else "upcoming"
        if (payment.id, kind) in existing:
            continue
        reason = (
            "low_balance"
            if kind == "upcoming" and wallet.balance < payment.amount
            else kind
        )
        row = Notice(
            user_id=user_id,
            installment_id=payment.id,
            day=day,
            kind=kind,
            text=REMINDERS[reason][0],
            mode="template",
        )
        db.add(row)
        db.flush()
        notices.append(
            {
                "id": row.id,
                "amount": payment.amount,
                "balance": wallet.balance,
                "overdue": kind == "overdue",
            }
        )
    return {"today": day.isoformat(), "notices": notices}


def enrich_notices(engine, notices):
    for notice in notices:
        state = REMINDER.invoke(notice)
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
    for model in (Ledger, Notice, Quote, Selection):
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
