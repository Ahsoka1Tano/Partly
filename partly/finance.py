import json
from dataclasses import asdict
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, select

from .models import (
    Clock,
    Installment,
    Ledger,
    Notice,
    Operation,
    Order,
    Product,
    Quote,
    Selection,
    Wallet,
)
from .agents import decision_sentence, limit_sentence
from .risk import Profile, assess, available_limit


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
    return Profile(
        wallet.income,
        wallet.expenses,
        wallet.balance,
        sum(p.amount for p in installments if not p.paid),
        any(p.failed_on and not p.paid for p in installments),
        sum(1 for p in installments if p.failed_on and p.paid and p.paid > p.due),
    )


def post(db, wallet, amount, kind, day, *, order=None, installment=None):
    if wallet.balance + amount < 0:
        raise HTTPException(409, "Недостаточно средств на виртуальном балансе")
    if amount:
        wallet.balance += amount
        db.add(
            Ledger(
                user_id=wallet.user_id,
                amount=amount,
                kind=kind,
                day=day,
                order_id=order,
                installment_id=installment,
            )
        )


def create_wallet(db, user_id, *, demo):
    wallet = Wallet(
        user_id=user_id,
        balance=0,
        income=6_000_000 if demo else 4_000_000,
        expenses=3_500_000 if demo else 3_000_000,
    )
    db.add(wallet)
    db.flush()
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


def checkout(db, user_id, product_ids, method, rules):
    items = items_for(db, product_ids)
    total = sum(item["price"] for item in items)
    wallet = db.get(Wallet, user_id)
    day = today(db)
    if method == "bnpl":
        snapshot = profile(db, user_id)
        decision = assess(snapshot, total, rules)
        result = {
            **asdict(decision),
            "amounts": list(decision.amounts),
            "text": decision_sentence(snapshot, total, decision),
            "limit_text": limit_sentence(snapshot, decision.limit),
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
        for index, amount in enumerate(decision.amounts):
            installment = Installment(
                order_id=order.id,
                number=index + 1,
                amount=amount,
                due=day + timedelta(days=index * rules.interval_days),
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
    }


def overview(db, user):
    installments = payments(db, user.id)
    snapshot = profile(db, user.id, installments)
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
    totals = {}
    categories = {}
    for row in transactions:
        month = row.day.isoformat()[:7]
        bucket = totals.setdefault(month, {"month": month, "income": 0, "expenses": 0})
        bucket["income" if row.amount > 0 else "expenses"] += abs(row.amount)
        if row.amount < 0 and row.order_id is None:
            categories["Прочие расходы"] = (
                categories.get("Прочие расходы", 0) - row.amount
            )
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
            **asdict(snapshot),
            "paid_late": snapshot.paid_late_count > 0,
            "discipline_percent": snapshot.discipline_percent,
        },
        "limit": available_limit(snapshot),
        "active": len({row["order_id"] for row in open_rows}),
        "next_payment": next(iter(open_rows), None),
        "balance": snapshot.balance,
        "debt": snapshot.debt,
        "payments": rows,
        "orders": [
            {
                "id": order.id,
                "day": order.day,
                "total": order.total,
                "items": order.items,
                "method": order.method,
                "paid": spent.get(order.id, 0),
            }
            for order in orders
        ],
        "transactions": [
            {"id": row.id, "day": row.day, "amount": row.amount, "kind": row.kind}
            for row in transactions
        ],
        "months": [totals[key] for key in sorted(totals)[-6:]],
        "categories": categories,
        "notices": [
            {
                "id": n.id,
                "payment_id": n.installment_id,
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
