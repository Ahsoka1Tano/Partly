import asyncio
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, exists, func, or_, select, tuple_, update

from .agents import REMINDER, classify_reminder
from .calendar import occurrences, regular_flows
from .database import transaction
from .finance import DELIVERY_TIME, create_wallet, pay, post, today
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
    SimulationWeek,
    User,
    Wallet,
)
from .personal import publish_entry, remove_mirrors
from .risk import valid_money
from .telegram import configured_bot, send_notice

WEEK = timedelta(days=7)


def run_day(db, wallet, terms, day, entries, generated):
    income, expense = regular_flows(terms, day)
    due = [
        row
        for row in entries
        if row.settled_on is None and row.known_on <= day and row.day <= day
        and not row.optional_expense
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
            posting = post(db, wallet, row.amount, kind, day, event_data=row.event_data)
            publish_entry(db, posting, row)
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
        generated.append(regular)
    held = 0
    for row in sorted(due, key=lambda entry: (entry.day, entry.key)):
        if row.kind not in ("expense", "debt") or not row.confirmed:
            continue
        if wallet.balance - held >= row.amount:
            posting = post(
                db,
                wallet,
                -row.amount,
                "living" if row.kind == "expense" else "external_debt",
                day,
                event_data=row.event_data,
            )
            publish_entry(db, posting, row)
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


def payment_reminder(db, order, payment, day):
    kind = "overdue" if payment.failed_on else "upcoming"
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
    return {"id": row.id, **facts, "due": payment.due.isoformat()}


def completion_notices(db, order, payment):
    unpaid = db.scalar(
        select(Installment.id)
        .where(Installment.order_id == order.id, Installment.paid.is_(None))
        .limit(1)
    )
    if unpaid is not None:
        return []
    row = Notice(
        user_id=order.user_id,
        installment_id=payment.id,
        day=payment.paid,
        kind="completed",
        text=f"Рассрочка по заказу №{order.id} «{product_label(order)}» полностью оплачена. Все взносы внесены.",
        mode="template",
    )
    db.add(row)
    db.flush()
    return [{"id": row.id, "kind": "completed"}]


def advance(db):
    start = today(db)
    day = start + WEEK
    pending = db.execute(
        select(Installment, Order)
        .join(Order)
        .where(Installment.paid.is_(None), Installment.due <= day + WEEK)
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
        if not entry.optional_expense:
            entries[entry.user_id].append(entry)
    schedules = db.scalars(select(ProfileEvent).where(ProfileEvent.day <= day))
    generated = []
    settled = {}
    for entry in occurrences(schedules, start + timedelta(days=1), day):
        if entry.confirmed or entry.kind in ("expense", "debt"):
            db.add(entry)
            entries[entry.user_id].append(entry)
            generated.append(entry)
    for offset in range(1, WEEK.days + 1):
        current = start + timedelta(days=offset)
        held = {
            wallet.user_id: run_day(
                db,
                wallet,
                calendars[wallet.user_id],
                current,
                entries[wallet.user_id],
                generated,
            )
            for wallet in wallets
            if wallet.user_id in calendars
        }
        missed_payment = set()
        for payment, order in pending:
            if payment.paid is not None or payment.due > current:
                continue
            wallet = db.get(Wallet, order.user_id)
            if wallet.balance - held.get(wallet.user_id, 0) >= payment.amount:
                pay(db, wallet, payment, current)
                settled[order.id] = (order, payment)
            else:
                payment.failed_on = payment.failed_on or current
                missed_payment.add(order.user_id)
        # Optional purchases never take priority over a due installment.
        for entry in generated:
            if not entry.optional_expense or entry.day != current or not entry.confirmed:
                continue
            if entry.user_id in missed_payment:
                continue
            wallet = db.get(Wallet, entry.user_id)
            if wallet.balance - held.get(entry.user_id, 0) >= entry.amount:
                posting = post(db, wallet, -entry.amount, "expense", current, event_data=entry.event_data)
                publish_entry(db, posting, entry)
                entry.settled_on = current

    db.get(Clock, 1).today = day
    arriving = select(Order).where(
        Order.day > start - DELIVERY_TIME, Order.day <= day - DELIVERY_TIME
    )
    for order in db.scalars(arriving):
        db.add(Notice(
            order_id=order.id, user_id=order.user_id, day=order.day + DELIVERY_TIME,
            kind="delivery_ready", mode="template",
            text=f"Заказ №{order.id} «{product_label(order)}» готов к получению.",
        ))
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
        notices.append(payment_reminder(db, order, payment, day))
    for order, payment in settled.values():
        notices.extend(completion_notices(db, order, payment))
    db.add(
        SimulationWeek(
            day=day,
            last_ledger_id=db.scalar(select(func.max(Ledger.id))) or 0,
            generated_entries=[(entry.user_id, entry.key) for entry in generated],
        )
    )
    return {"today": day.isoformat(), "notices": notices}


def rewind_unavailable(db, day):
    week = db.get(SimulationWeek, day)
    if week is None:
        return "Отмотать можно только недели, пройденные после обновления."

    start = day - WEEK
    # User actions use the current virtual date. The last ledger ID distinguishes
    # manual payments and postings from automatic ones on the same day.
    changed = db.scalar(
        select(
            or_(
                exists().where(Ledger.day > start, Ledger.id > week.last_ledger_id),
                exists().where(FinanceCalendar.known_on > start),
                exists().where(ProfileEvent.known_on > start),
                exists().where(CalendarEntry.known_on > start),
                exists().where(Quote.day > start),
                exists().where(Rating.day > start),
            )
        )
    )
    if changed:
        return "После перехода изменились финансовые данные. Эту неделю нельзя отмотать."
    return None


def rewind(db, expected_day):
    clock = db.get(Clock, 1)
    if clock.today != expected_day:
        raise HTTPException(409, "Виртуальная дата уже изменилась. Обновите панель.")
    if reason := rewind_unavailable(db, clock.today):
        raise HTTPException(409, reason)

    week = db.get(SimulationWeek, clock.today)
    start = week.day - WEEK
    posted = Ledger.day > start
    amounts = db.execute(
        select(Ledger.user_id, func.sum(Ledger.amount))
        .where(posted)
        .group_by(Ledger.user_id)
    ).all()
    for user_id, amount in amounts:
        db.get(Wallet, user_id).balance -= amount
    remove_mirrors(db, select(Ledger.id).where(posted))
    db.execute(delete(Ledger).where(posted))
    db.execute(update(Installment).where(Installment.paid > start).values(paid=None))
    db.execute(
        update(Installment).where(Installment.failed_on > start).values(failed_on=None)
    )
    if week.generated_entries:
        db.execute(
            delete(CalendarEntry).where(
                tuple_(CalendarEntry.user_id, CalendarEntry.key).in_(week.generated_entries)
            )
        )
    db.execute(
        update(CalendarEntry).where(CalendarEntry.settled_on > start).values(settled_on=None)
    )
    db.execute(delete(CashObservation).where(CashObservation.day > start))
    db.execute(delete(Notice).where(Notice.day > start))
    db.execute(update(Order).where(Order.received_on > start).values(received_on=None))
    db.delete(week)
    clock.today = start
    return {"today": start.isoformat()}


def enrich_notices(engine, notices):
    for notice in notices:
        state = None
        if notice.get("kind") != "completed":
            state = REMINDER.invoke({**notice, "due": date.fromisoformat(notice["due"])})
        chat = None
        with transaction(engine, write=True) as db:
            row = db.get(Notice, notice["id"])
            if not row:
                continue
            if state and state["mode"] == "gigachat":
                row.text, row.mode = state["text"], state["mode"]
            user = db.get(User, row.user_id)
            if configured_bot() and user.telegram_chat and not row.telegram_attempted:
                row.telegram_attempted = True
                chat = user.telegram_chat
            text = row.text
        if chat:
            asyncio.run(send_notice(chat, text))


def reset_demo(db, user: User):
    remove_mirrors(db, select(Ledger.id).where(Ledger.user_id == user.id))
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
