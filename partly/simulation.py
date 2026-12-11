import asyncio
from datetime import date, timedelta

from sqlalchemy import delete, select

from .agents import REMINDER, classify_reminder
from .calendar import occurrences, regular_flows
from .database import transaction
from .finance import create_wallet, pay, post, today
from .models import (
    CalendarEntry,
    CashObservation,
    Clock,
    FinanceCalendar,
    Installment,
    Ledger,
    Notice,
    Order,
    ProfileEvent,
    Quote,
    Rating,
    Selection,
    User,
    Wallet,
)
from .risk import valid_money
from .telegram import configured_bot, send_notice


def run_day(db, wallet, terms, day, entries):
    income, expense = regular_flows(terms, day)
    due = [
        row
        for row in entries
        if row.settled_on is None and row.known_on <= day and row.day <= day
    ]
    income_rows = [
        row for row in due if row.kind == "income" and row.day == day and row.confirmed
    ]
    planned_income = [row for row in income_rows if row.known_on < day]
    accrued = [
        row for row in due if row.kind == "expense" and row.day == day and row.confirmed
    ]
    planned_expense = [row for row in accrued if row.known_on < day]
    post(db, wallet, income, "salary", day)
    for row in due:
        if row.confirmed and (
            row.kind == "savings"
            or (row.kind in ("income", "additional") and row.day == day)
        ):
            kind = {"income": "salary", "additional": "income", "savings": "savings"}[
                row.kind
            ]
            post(db, wallet, row.amount, kind, day)
            row.settled_on = day
    if expense:
        regular = CalendarEntry(
            user_id=wallet.user_id,
            key=f"@regular:{day}",
            kind="expense",
            day=day,
            amount=expense,
            known_on=terms.known_on,
            confirmed=True,
        )
        db.add(regular)
        entries.append(regular)
        due.append(regular)
    held = 0
    for row in sorted(due, key=lambda entry: (entry.day, entry.key)):
        if row.kind not in ("expense", "debt") or not row.confirmed:
            continue
        if wallet.balance - held >= row.amount:
            post(
                db,
                wallet,
                -row.amount,
                "living" if row.kind == "expense" else "external_debt",
                day,
            )
            row.settled_on = day
        else:
            held += row.amount
    observation = {
        "plan_income": income + sum(row.amount for row in planned_income),
        "actual_income": income + sum(row.amount for row in income_rows),
        "plan_expense": expense + sum(row.amount for row in planned_expense),
        "actual_expense": expense + sum(row.amount for row in accrued),
    }
    if (
        terms.income is not None
        and terms.monthly_expenses is not None
        and terms.obligations_complete
        and not any(row.kind == "expense" and not row.confirmed for row in due)
        and all(valid_money(amount) for amount in observation.values())
    ):
        db.add(
            CashObservation(
                user_id=wallet.user_id,
                day=day,
                plan_known_on=max(
                    [
                        terms.known_on,
                        *(row.known_on for row in planned_income + planned_expense),
                    ]
                ),
                **observation,
            )
        )
    return held


def product_label(order):
    names = [item["name"] for item in order.items]
    return names[0] if len(names) == 1 else f"{names[0]} и ещё {len(names) - 1}"


def advance(db):
    start = today(db)
    day = start + timedelta(days=7)
    pending = db.execute(
        select(Installment, Order)
        .join(Order)
        .where(Installment.paid.is_(None), Installment.due <= day + timedelta(days=7))
        .order_by(Installment.due, Installment.id)
    ).all()
    wallets = list(db.scalars(select(Wallet).order_by(Wallet.user_id)))
    calendars = {terms.user_id: terms for terms in db.scalars(select(FinanceCalendar))}
    entries = {wallet.user_id: [] for wallet in wallets}
    for entry in db.scalars(
        select(CalendarEntry).where(
            CalendarEntry.settled_on.is_(None), CalendarEntry.day <= day
        )
    ):
        entries[entry.user_id].append(entry)
    schedules = db.scalars(select(ProfileEvent).where(ProfileEvent.day <= day))
    for entry in occurrences(schedules, start + timedelta(days=1), day):
        if entry.confirmed or entry.kind in ("expense", "debt"):
            db.add(entry)
            entries[entry.user_id].append(entry)
    for offset in range(1, 8):
        current = start + timedelta(days=offset)
        held = {
            wallet.user_id: run_day(
                db, wallet, calendars[wallet.user_id], current, entries[wallet.user_id]
            )
            for wallet in wallets
            if wallet.user_id in calendars
        }
        for payment, order in pending:
            if payment.paid is not None or payment.due > current:
                continue
            wallet = db.get(Wallet, order.user_id)
            if wallet.balance - held.get(wallet.user_id, 0) >= payment.amount:
                pay(db, wallet, payment, current)
            else:
                payment.failed_on = payment.failed_on or current
    db.get(Clock, 1).today = day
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
    for model in (
        Ledger,
        Notice,
        Rating,
        Quote,
        Selection,
        CashObservation,
        CalendarEntry,
        ProfileEvent,
        FinanceCalendar,
    ):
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
