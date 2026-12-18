import json
from dataclasses import asdict
from datetime import date, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, select

from .agents import decision_sentence, limit_sentence
from .calendar import is_overdue, risk_profile, synthetic_calendar
from .models import (
    Clock,
    FinanceCalendar,
    Installment,
    Ledger,
    Notice,
    Operation,
    Order,
    PostingDetail,
    Product,
    ProfileEvent,
    Quote,
    Selection,
    Wallet,
)
from .risk import MAX_MONEY, assess, forecast


def today(db):
    return db.get(Clock, 1).today


def payments(db, user_id):
    return list(
        db.scalars(
            select(Installment)
            .join(Order)
            .where(Order.user_id == user_id)
            .order_by(Installment.due, Installment.id)
        )
    )


def status(payment):
    if payment.paid:
        return "paid"
    return "overdue" if payment.failed_on else "upcoming"


def profile(db, user_id, installments=None):
    wallet = db.get(Wallet, user_id)
    installments = payments(db, user_id) if installments is None else installments
    return risk_profile(db, wallet, today(db), installments)


def purchase_profile(db, user_id):
    installments = payments(db, user_id)
    snapshot = profile(db, user_id, installments)
    if not snapshot.overdue:
        return snapshot, ()
    past_due = tuple(
        (row.due, row.amount)
        for row in installments
        if is_overdue(row, snapshot.as_of)
    )
    return snapshot, past_due


def post(db, wallet, amount, kind, day, *, order=None, installment=None, event_data=None):
    if wallet.balance + amount < 0:
        raise HTTPException(409, "Недостаточно средств на виртуальном балансе")
    if wallet.balance + amount > MAX_MONEY:
        raise HTTPException(409, "Сумма превышает поддерживаемый диапазон")
    if amount:
        wallet.balance += amount
        row = Ledger(
            user_id=wallet.user_id, amount=amount, kind=kind, day=day,
            order_id=order, installment_id=installment, event_data=event_data,
        )
        db.add(row)
        return row


def create_wallet(db, user_id, *, demo):
    wallet = Wallet(
        user_id=user_id,
        balance=0,
        income=6_000_000 if demo else 4_000_000,
        expenses=1_500_000 if demo else 3_000_000,
    )
    db.add(wallet)
    db.flush()
    db.add(synthetic_calendar(wallet, today(db)))
    if demo:
        post(db, wallet, 2_500_000, "income", today(db))
    return wallet


def idempotent(db, user_id, key, fingerprint, action):
    encoded = json.dumps(fingerprint, sort_keys=True, ensure_ascii=False)
    existing = db.get(Operation, (user_id, key))
    if existing:
        if existing.fingerprint != encoded:
            raise HTTPException(
                409, "Ключ операции уже использован для другого запроса"
            )
        return existing.result
    result = action()
    db.add(Operation(user_id=user_id, key=key, fingerprint=encoded, result=result))
    return result


def items_for(db, product_ids):
    products = {
        p.id: p for p in db.scalars(select(Product).where(Product.id.in_(product_ids)))
    }
    if len(products) != len(product_ids):
        raise HTTPException(404, "Товар не найден")
    return [
        {"id": p.id, "name": p.name, "category": p.category, "price": p.price}
        for p in (products[product_id] for product_id in product_ids)
    ]


def checkout(db, user_id, product_ids, method):
    items = items_for(db, product_ids)
    total = sum(item["price"] for item in items)
    wallet = db.get(Wallet, user_id)
    day = today(db)
    if method == "bnpl":
        snapshot, past_due = purchase_profile(db, user_id)
        decision = assess(snapshot, total)
        result = {
            **asdict(decision),
            "amounts": list(decision.amounts),
            "text": decision_sentence(snapshot, total, decision, past_due),
            "limit_text": limit_sentence(decision.forecast),
            "mode": "template",
            "items": items,
            "total": total,
        }
        db.add(Quote(user_id=user_id, day=day, decision=result))
        if not decision.approved:
            return {"approved": False, "decision": result}
    order = Order(user_id=user_id, day=day, total=total, items=items, method=method)
    db.add(order)
    db.flush()
    if method == "wallet":
        post(db, wallet, -total, "purchase", day, order=order.id)
    else:
        for index, (amount, due) in enumerate(
            zip(decision.amounts, decision.dates, strict=True)
        ):
            installment = Installment(
                order_id=order.id,
                number=index + 1,
                amount=amount,
                due=date.fromisoformat(due),
            )
            db.add(installment)
            if index == 0:
                db.flush()
                pay(db, wallet, installment, day)
    db.execute(
        delete(Selection).where(
            Selection.user_id == user_id,
            Selection.kind == "cart",
            Selection.product_id.in_(product_ids),
        )
    )
    return {"approved": True, "order_id": order.id}


def pay(db, wallet, installment, day):
    if installment.paid is None:
        post(
            db,
            wallet,
            -installment.amount,
            "installment",
            day,
            order=installment.order_id,
            installment=installment.id,
        )
        installment.paid = day


def payment_row(p):
    return {
        "id": p.id,
        "order_id": p.order_id,
        "number": p.number,
        "amount": p.amount,
        "due": p.due,
        "status": status(p),
        "paid": p.paid,
        "failed_on": p.failed_on.isoformat() if p.failed_on else None,
    }


DELIVERY_TIME = timedelta(weeks=3)


def delivery(order, day):
    age = day - order.day
    if order.received_on:
        stage = "received"
    elif age >= DELIVERY_TIME:
        stage = "ready"
    elif age.days >= 14:
        stage = "in_transit"
    elif age.days >= 7:
        stage = "packing"
    else:
        stage = "placed"
    return {
        "delivery_status": stage,
        "ready_on": order.day + DELIVERY_TIME,
        "received_on": order.received_on,
        "completed": stage == "received",
    }


def overview(db, user):
    day = today(db)
    installments = payments(db, user.id)
    snapshot = profile(db, user.id, installments)
    projection = forecast(snapshot)
    calendar = db.get(FinanceCalendar, user.id)
    orders = list(
        db.scalars(
            select(Order).where(Order.user_id == user.id).order_by(Order.id.desc())
        )
    )
    rows = [payment_row(p) for p in installments]
    open_rows = [row for row in rows if row["status"] != "paid"]
    transactions = list(
        db.scalars(
            select(Ledger).where(Ledger.user_id == user.id).order_by(Ledger.id.desc())
        )
    )
    details = {d.ledger_id: d for d in db.scalars(
        select(PostingDetail).where(PostingDetail.user_id == user.id)
    )}
    recorded = set(db.scalars(select(ProfileEvent.id).where(
        ProfileEvent.user_id == user.id, ProfileEvent.status == "recorded",
        ProfileEvent.kind.in_(("expense", "optional")),
    )))
    totals = {}
    categories = {}
    for row in transactions:
        if row.kind in ("savings", "topup"):
            continue
        month = row.day.isoformat()[:7]
        bucket = totals.setdefault(month, {"month": month, "income": 0, "expenses": 0})
        bucket["income" if row.amount > 0 else "expenses"] += abs(row.amount)
        if row.amount < 0 and row.order_id is None:
            category = details[row.id].category if row.id in details else None
            category = category or (row.event_data or {}).get("category") or "Прочие расходы"
            categories[category] = categories.get(category, 0) - row.amount
    spent = {}
    for row in transactions:
        if row.order_id:
            spent[row.order_id] = spent.get(row.order_id, 0) - row.amount
    for order in orders:
        # Allocate cumulative paid kopecks using cumulative item boundaries.
        boundary = allocated = 0
        for item in order.items:
            boundary += item["price"]
            total_allocated = spent.get(order.id, 0) * boundary // order.total
            category = item["category"]
            categories[category] = (
                categories.get(category, 0) + total_allocated - allocated
            )
            allocated = total_allocated
    return {
        "today": today(db),
        "profile": {
            "income": calendar.income if calendar else None,
            "expenses": snapshot.monthly_expenses,
            "overdue": snapshot.overdue,
        },
        "forecast": asdict(projection),
        "limit": projection.limit,
        "active": len({row["order_id"] for row in open_rows}),
        "next_payment": next(iter(open_rows), None),
        "balance": snapshot.balance,
        "debt": sum(row["amount"] for row in open_rows),
        "payments": rows,
        "orders": [
            {
                "id": order.id,
                "day": order.day,
                "total": order.total,
                "items": order.items,
                "method": order.method,
                "paid": spent.get(order.id, 0),
                **delivery(order, day),
            }
            for order in orders
        ],
        "transactions": [
            {"id": row.id, "day": row.day, "amount": row.amount, "kind": row.kind,
             **(row.event_data or {}),
             **({"event_id": details[row.id].event_id, "label": details[row.id].label, "category": details[row.id].category,
                 "source_day": details[row.id].source_day,
                 "can_classify": details[row.id].event_id in recorded} if row.id in details else {})}
            for row in transactions
        ],
        "months": [totals[key] for key in sorted(totals)[-6:]],
        "categories": categories,
        "notices": [
            {
                "id": n.id,
                "payment_id": n.installment_id,
                "order_id": n.order_id,
                "day": n.day,
                "kind": n.kind,
                "text": n.text,
                "mode": n.mode,
                "read": n.read,
            }
            for n in db.scalars(
                select(Notice)
                .where(Notice.user_id == user.id)
                .order_by(Notice.id.desc())
            )
        ],
    }
