"""Use AI-Shared-Budget's own persistence functions inside a Partly transaction."""

import os
import re
import runpy
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select

from .finance import post, today
from .models import (
    BudgetUpdate,
    CalendarEntry,
    CashObservation,
    Ledger,
    PostingDetail,
    ProfileEvent,
    User,
    Wallet,
)
from .risk import MAX_MONEY

_borrowed = ContextVar("aisha_connection", default=None)


class BudgetConnection:
    """The original helpers use closing() and commit(). The outer session owns both."""

    def __init__(self, db):
        connection = db.connection()
        if not connection.info.get("budget"):
            path = Path(os.environ["PARTLY_AISHA_DB"]).resolve(strict=True)
            connection.exec_driver_sql("ATTACH DATABASE ? AS budget", (str(path),))
            connection.info["budget"] = True
        self.raw = connection.connection.driver_connection

    def execute(self, sql, params=()):
        # Both applications have an operations table. Only qualify SQL from Aisha.
        sql = re.sub(r"\b(FROM|INTO|UPDATE) (operations|members|subscriptions|receipts|imports)\b",
                     r"\1 budget.\2", sql, flags=re.IGNORECASE)
        cursor = self.raw.cursor()
        cursor.row_factory = sqlite3.Row
        return cursor.execute(sql, params)

    def commit(self):
        pass

    def close(self):
        pass


def adapt_connection(namespace):
    original = namespace["db_connect"]
    namespace["db_connect"] = lambda: _borrowed.get() or original()


@lru_cache(maxsize=2)
def library(script):
    namespace = runpy.run_path(script, run_name="aisha_personal")["on_text"].__globals__
    adapt_connection(namespace)
    return namespace


def enabled():
    return bool(os.getenv("PARTLY_AISHA_DB") and os.getenv("PARTLY_AISHA_SCRIPT"))


def linked(user):
    return enabled() and user.telegram_chat and int(user.telegram_chat) > 0


@contextmanager
def budget(db):
    conn = BudgetConnection(db)
    token = _borrowed.set(conn)
    try:
        yield library(os.environ["PARTLY_AISHA_SCRIPT"]), conn
    finally:
        _borrowed.reset(token)


def kopecks(value):
    amount = Decimal(str(value)) * 100
    if not amount.is_finite() or amount != amount.to_integral_value() or not 0 < amount <= MAX_MONEY:
        raise HTTPException(422, "Проверьте сумму и точность до копейки")
    return int(amount)


def budget_amount(amount):
    rubles = amount / 100
    if kopecks(rubles) != amount:
        raise HTTPException(422, "Сумма слишком велика для бюджета Аиши")
    return rubles


def owner(bot, chat):
    member = bot["get_member"](chat, chat)
    if member:
        return member["name"]
    bot["save_member"](chat, chat, "Участник", None)
    return "Участник"


def profile_data(db, user):
    if not linked(user):
        return {}
    chat = int(user.telegram_chat)
    with budget(db) as (bot, _):
        return {
            "categories": list(bot["CATEGORIES"]),
            "subscriptions": [
                {"id": s["id"], "title": s["title"], "amount": kopecks(s["amount"]),
                 "period": bot["period_text"](s["every"], s["unit"]), "due": s["next_charge"]}
                for s in bot["list_subscriptions"](chat, chat)
            ],
        }


def change_subscription(db, user, *, data=None, sub_id=None):
    if not linked(user):
        raise HTTPException(409, "Подключите личный чат Аиши")
    chat = int(user.telegram_chat)
    with budget(db) as (bot, _):
        if data:
            title = data.title.strip()
            if bot["find_subscription"](chat, chat, title):
                raise HTTPException(409, "Такая подписка уже есть")
            return {"id": bot["save_subscription"](
                chat, chat, owner(bot, chat), title, budget_amount(data.amount), data.every, data.unit
            )}
        if not any(s["id"] == sub_id for s in bot["list_subscriptions"](chat, chat)):
            raise HTTPException(404, "Подписка не найдена")
        bot["delete_subscription"](sub_id)
        return {"deleted": True}


def publish(db, row, event, *, historical=False):
    """Only settled personal flows cross the boundary. Never export BNPL or transfers."""
    if event.kind not in ("expense", "optional", "income", "additional"):
        return
    db.flush()
    user = db.get(User, row.user_id)
    snapshot = row.event_data or event.snapshot()
    label = snapshot["label"]
    category = snapshot["category"] if row.amount < 0 else None
    detail = db.get(PostingDetail, row.id) or PostingDetail(
        ledger_id=row.id, user_id=user.id, event_id=event.id, label=label, category=category
    )
    if linked(user):
        chat = int(user.telegram_chat)
        with budget(db) as (bot, _):
            if row.amount < 0:
                category = category or bot["match_category"](label) or "Прочее"
                detail.category = category
            rubles = budget_amount(abs(row.amount))
            detail.exported = True
            detail.chat = str(chat)
            detail.operation_id = bot["save_operation"](
                chat_id=chat, user_id=chat, chat_title=None, payer=owner(bot, chat),
                counterparty=None, kind="income" if row.amount > 0 else "expense",
                amount=rubles, category=category, raw_text=label,
                **({"created_at": f"{row.day}T12:00:00"} if historical else {}),
            )
    db.add(detail)


def publish_entry(db, row, entry):
    if entry.key.startswith("@profile:"):
        event = db.get(ProfileEvent, int(entry.key.split(":")[1]))
        if event and event.user_id == row.user_id:
            publish(db, row, event)


def remove_mirrors(db, rows):
    """Discard mirrored rows on rewind/reset before SQLite can reuse a ledger ID."""
    for detail in db.scalars(select(PostingDetail).where(PostingDetail.ledger_id.in_(rows))):
        if detail.exported and detail.operation_id and enabled():
            BudgetConnection(db).execute(
                "DELETE FROM operations WHERE id=? AND chat_id=? AND user_id=?",
                (detail.operation_id, detail.chat, detail.chat),
            )
        db.delete(detail)


def receive(db, user, operation, mandatory):
    day = today(db)
    debit = operation["kind"] == "expense"
    amount = kopecks(operation["amount"])
    category = operation["category"] if debit else None
    kind = "expense" if debit else "additional"
    label = category or ("Расход" if debit else "Доход")
    if (operation["raw_text"] or "").startswith("подписка "):
        label = operation["raw_text"][9:][:80]
    event = ProfileEvent(user_id=user.id, kind=kind, label=label, day=day,
                         known_on=day, amount=amount, status="recorded", frequency="once",
                         mandatory=mandatory if debit else True, category=category)
    db.add(event)
    db.flush()
    row = post(db, db.get(Wallet, user.id), -amount if debit else amount,
               "living" if debit and mandatory else operation["kind"], day, event_data=event.snapshot())
    db.flush()
    if mandatory and debit:
        adjust_observation(db, row, amount)
    db.add(PostingDetail(
        ledger_id=row.id, user_id=user.id, event_id=event.id, chat=user.telegram_chat,
        operation_id=operation["id"], category=category, label=label,
        source_day=date.fromisoformat(operation["created_at"][:10]),
    ))


def undo(db, user, op_id):
    detail = db.scalar(select(PostingDetail).where(PostingDetail.operation_id == op_id))
    if detail is None:
        return  # Pre-existing Aisha history was never charged in Partly.
    if detail.user_id != user.id or detail.chat != user.telegram_chat:
        raise HTTPException(409, "Эта операция относится к другой привязке")
    row = db.get(Ledger, detail.ledger_id)
    event = db.get(ProfileEvent, detail.event_id)
    if not detail.source_day or row.day != today(db):
        raise HTTPException(409, "Отменить можно только запись Аиши текущего дня Partly")
    wallet = db.get(Wallet, user.id)
    if not 0 <= wallet.balance - row.amount <= MAX_MONEY:
        raise HTTPException(409, "Отмена выведет баланс за допустимые границы")
    wallet.balance -= row.amount
    if row.kind == "living":
        adjust_observation(db, row, row.amount)
    for item in (detail, row, event):
        db.delete(item)


def adjust_observation(db, row, delta):
    observation = db.get(CashObservation, (row.user_id, row.day))
    if observation:
        amount = observation.actual_expense + delta
        if row.day == today(db) and 0 <= amount <= MAX_MONEY:
            observation.actual_expense = amount
        else:
            observation.reliable = False


def classify(db, user, ledger_id, mandatory):
    detail = db.get(PostingDetail, ledger_id)
    if not detail or detail.user_id != user.id:
        raise HTTPException(404, "Операция не найдена")
    row = db.get(Ledger, ledger_id)
    event = db.get(ProfileEvent, detail.event_id)
    if not event or event.status != "recorded" or event.kind not in ("expense", "optional"):
        raise HTTPException(409, "Тип можно изменить только для личной фактической траты")
    if mandatory != (row.kind == "living"):
        adjust_observation(db, row, abs(row.amount) if mandatory else -abs(row.amount))
        row.kind = "living" if mandatory else "expense"
        event.mandatory = mandatory
        row.event_data = event.snapshot()
    return {"mandatory": mandatory}


def migrate(db, user):
    """Reconcile a linked pair once. Never infer personal spending from group shares."""
    if not linked(user):
        return
    chat = int(user.telegram_chat)
    marker = f"history:{chat}"
    if db.get(BudgetUpdate, marker):
        return
    with budget(db) as (bot, conn):
        member = owner(bot, chat)
        rows = conn.execute(
            "SELECT * FROM operations WHERE chat_id=? AND user_id=? AND payer=? "
            "AND kind IN ('income','expense') ORDER BY kind DESC, id", (chat, chat, member)
        ).fetchall()
    # Older Partly releases stored settled events separately from journal rows.
    # Match each posting at most once. Opening demo credit and top-ups are excluded.
    postings = list(db.scalars(select(Ledger).where(
        Ledger.user_id == user.id, Ledger.order_id.is_(None),
        Ledger.kind.in_(("salary", "income", "living", "expense")),
        Ledger.id.not_in(select(PostingDetail.ledger_id).where(PostingDetail.chat.is_not(None))),
    ).order_by(Ledger.id.desc())))
    pending = []
    events = {e.id: e for e in db.scalars(select(ProfileEvent).where(
        ProfileEvent.user_id == user.id,
        ProfileEvent.kind.in_(("expense", "income", "additional")),
    ).order_by(ProfileEvent.id.desc()))}
    executions = db.scalars(select(CalendarEntry).where(
        CalendarEntry.user_id == user.id, CalendarEntry.key.like("@profile:%"),
        CalendarEntry.settled_on.is_not(None),
    ))
    settled = [(e, e.day, e.amount, e.kind) for e in events.values() if e.status == "recorded"]
    for entry in executions:
        event = events.get(int(entry.key.split(":")[1]))
        if event and entry.kind in ("expense", "income", "additional"):
            settled.append((event, entry.settled_on, entry.amount, entry.kind))
    for event, day, amount, flow in settled:
        kind = {"expense": "living" if event.mandatory else "expense",
                "income": "salary", "additional": "income"}[flow]
        match = next((p for p in postings if p.day == day and abs(p.amount) == amount
                      and ((p.event_data and p.event_data["event_id"] == event.id)
                           or (not p.event_data and p.kind == kind))), None)
        if match:
            postings.remove(match)
            pending.append((match, event))
    counts = {"imported": 0, "matched": 0, "exported": 0}
    for op in rows:
        if db.scalar(select(PostingDetail).where(PostingDetail.operation_id == op["id"])):
            continue
        signed = kopecks(op["amount"]) * (-1 if op["kind"] == "expense" else 1)
        source_day = date.fromisoformat(op["created_at"][:10])
        labels = {(s or "").strip().casefold() for s in (op["category"], op["raw_text"])}
        pair = next(((p, e) for p, e in pending if p.amount == signed and p.day == source_day
                     and (p.event_data or e.snapshot())["label"].casefold() in labels), None)
        if pair:
            pending.remove(pair)
            row, event = pair
            db.merge(PostingDetail(user_id=user.id, event_id=event.id, ledger_id=row.id,
                                   chat=str(chat), operation_id=op["id"], label=(row.event_data or event.snapshot())["label"],
                                   category=op["category"]))
            counts["matched"] += 1
        else:
            receive(db, user, op, False)
            counts["imported"] += 1
    for row, event in reversed(pending):
        publish(db, row, event, historical=True)
        counts["exported"] += 1
    db.add(BudgetUpdate(key=marker, result=counts))
    return counts


def migrate_linked(engine):
    """Run once during an upgrade with both writers stopped. No identifiers in output."""
    from .database import transaction

    if not enabled():
        raise RuntimeError("Set PARTLY_AISHA_SCRIPT and PARTLY_AISHA_DB")
    total = {"profiles": 0, "matched": 0, "imported": 0, "exported": 0}
    with transaction(engine, write=True) as db:
        for user in db.scalars(select(User).where(User.telegram_chat.is_not(None))):
            counts = migrate(db, user)
            if counts is not None:
                total["profiles"] += 1
                for key, value in counts.items():
                    total[key] += value
    return total


if __name__ == "__main__":
    from dotenv import load_dotenv

    from .database import engine_from_env, initialize

    load_dotenv()
    engine = engine_from_env()
    initialize(engine)
    print(migrate_linked(engine))
    engine.dispose()
