from contextlib import asynccontextmanager
from datetime import date
from os import getenv
from secrets import token_hex
from typing import Annotated, Literal

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Cookie, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, func, select, update

from . import personal
from .agents import UNDERWRITER
from .auth import (
    COOKIE,
    current_user,
    password_hash,
    session_digest,
    start_session,
    verify,
)
from .calendar import occurrences, profile_schedules, record_discovered_expense
from .catalog import CATEGORIES, COLLECTION_CATEGORIES, COLLECTION_DETAILS
from .database import build_engine, engine_from_env, initialize, transaction
from .evaluation import evaluation
from .finance import (
    checkout,
    create_wallet,
    delivery,
    idempotent,
    items_for,
    overview,
    pay,
    payment_row,
    post,
    purchase_profile,
    today,
)
from .models import (
    CalendarEntry,
    CashObservation,
    FinanceCalendar,
    Installment,
    Ledger,
    Login,
    Notice,
    Order,
    Product,
    ProfileEvent,
    Quote,
    Rating,
    Selection,
    TelegramLink,
    User,
    Wallet,
)
from .risk import DEFAULT_RULES, MAX_MONEY, FlowKind, valid_money
from .simulation import (
    advance,
    balance_event,
    completion_notices,
    enrich_notices,
    payment_reminder,
    reset_demo,
    rewind,
    rewind_unavailable,
)
from .telegram import configured_bot, pairing_link

load_dotenv()

Token = Annotated[str | None, Cookie(alias=COOKIE)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=16, max_length=80)]
Amount = Annotated[int, Field(gt=0, le=100_000_000, strict=True)]


class RewindRequest(BaseModel):
    today: date


class Credentials(BaseModel):
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$", max_length=200)
    password: str = Field(min_length=8, max_length=128)


class Registration(Credentials):
    name: str = Field(min_length=1, max_length=60, pattern=r"\S")


class Basket(BaseModel):
    product_ids: list[Annotated[int, Field(gt=0, strict=True)]] = Field(
        min_length=1, max_length=32
    )

    @model_validator(mode="after")
    def unique_items(self):
        if len(set(self.product_ids)) != len(self.product_ids):
            raise ValueError("Товар указан повторно")
        return self


class Checkout(Basket):
    method: Literal["wallet", "bnpl"]


class TopUp(BaseModel):
    amount: Amount


class Score(BaseModel):
    score: int = Field(ge=1, le=5, strict=True)


class SimulationEvent(BaseModel):
    kind: Literal["income", "expense", "drain", "reset"]
    amount: Amount | None = None

    @model_validator(mode="after")
    def valid_amount(self):
        if (self.kind in ("income", "expense")) != (self.amount is not None):
            raise ValueError("Укажите сумму для дохода или расхода")
        return self


CalendarAmount = Annotated[int, Field(ge=0, le=MAX_MONEY, strict=True)]


class CalendarSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    income: CalendarAmount | None
    monthly_expenses: CalendarAmount | None
    obligations_complete: bool


class CalendarPayment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    kind: FlowKind
    day: date
    amount: Annotated[int, Field(gt=0, le=MAX_MONEY, strict=True)]
    confirmed: bool


class ProfilePayment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(max_length=80, pattern=r"\S")
    category: str | None = Field(default=None, max_length=80)
    mandatory: bool = Field(default=True, strict=True)
    kind: FlowKind
    day: date
    amount: Annotated[int, Field(gt=0, le=MAX_MONEY, strict=True)]
    frequency: Literal["once", "weekly", "monthly"]
    status: Literal["planned", "confirmed", "recorded"]


class Subscription(BaseModel):
    title: str = Field(max_length=60, pattern=r"\S")
    amount: Annotated[int, Field(gt=0, le=MAX_MONEY, strict=True)]
    every: int = Field(ge=1, le=365)
    unit: Literal["day", "week", "month", "year"]


def event_row(row, as_of, execution=None):
    return {
        "category": row.category, "mandatory": row.mandatory,
        "id": row.id, "label": row.label, "kind": row.kind, "day": row.day.isoformat(),
        "amount": row.amount, "frequency": row.frequency, "status": row.status,
        "settled_on": row.day.isoformat() if row.status == "recorded" else (
            execution.settled_on.isoformat() if execution and execution.settled_on else None
        ),
        "locked": row.status == "recorded" or (row.frequency == "once" and row.day <= as_of),
    }


def update_terms(calendar, data, day):
    values = data.model_dump()
    if any(getattr(calendar, name) != value for name, value in values.items()):
        for name, value in values.items():
            setattr(calendar, name, value)
        calendar.known_on = day


def save_profile_event(db, wallet, data, day, row=None):
    if row and (row.status == "recorded" or (row.frequency == "once" and row.day <= day)):
        raise HTTPException(409, "Прошедшее событие доступно только для просмотра")
    if data.status == "recorded":
        if data.day != day or data.frequency != "once" or (row and row.frequency != "once"):
            raise HTTPException(422, "Фактическую операцию можно внести один раз текущей датой")
    elif data.day <= day and (data.kind != "expense" or row is not None):
        raise HTTPException(422, "Укажите дату после текущей даты песочницы")

    if data.kind != "expense" and not data.mandatory:
        raise HTTPException(422, "Необязательным может быть только расход")
    label = data.label.strip()
    category = (data.category or "").strip() or None
    if row and "category" not in data.model_fields_set:
        category = row.category
    mandatory = data.mandatory
    if row and data.kind == "expense" and "mandatory" not in data.model_fields_set:
        mandatory = row.mandatory
    duplicate = select(ProfileEvent.id).where(
        ProfileEvent.user_id == wallet.user_id, ProfileEvent.label == label,
        ProfileEvent.kind == data.kind, ProfileEvent.day == data.day,
        ProfileEvent.frequency == data.frequency,
        ProfileEvent.amount == data.amount, ProfileEvent.category == category,
        ProfileEvent.mandatory == mandatory,
    )
    if row:
        duplicate = duplicate.where(ProfileEvent.id != row.id)
    if db.scalar(duplicate.limit(1)) is not None:
        raise HTTPException(409, "Это событие уже есть в финансовом календаре")
    if data.status == "recorded" and row is None and db.scalar(
        select(ProfileEvent.id).where(
            ProfileEvent.user_id == wallet.user_id, ProfileEvent.label == label,
            ProfileEvent.kind == data.kind, ProfileEvent.amount == data.amount,
            ProfileEvent.frequency == "once", ProfileEvent.day > day,
        ).limit(1)
    ) is not None:
        raise HTTPException(409, "Отметьте фактическую операцию через изменение запланированного события")

    if row is None:
        row = ProfileEvent(user_id=wallet.user_id)
        db.add(row)
    for name, value in data.model_dump().items():
        setattr(row, name, value)
    row.label, row.known_on = label, day
    row.category, row.mandatory = category, mandatory
    db.flush()
    entry = None
    if data.status != "recorded" and row.day <= day:
        # Capture the declared due date once, without replaying past weeks.
        entry = next(occurrences([row], row.day, row.day))
        db.add(entry)
        if mandatory:
            record_discovered_expense(db, entry, day)
        elif entry.confirmed and entry.day == day and wallet.balance >= entry.amount:
            posting = post(db, wallet, -entry.amount, "expense", day, event_data=entry.event_data)
            personal.publish_entry(db, posting, entry)
            entry.settled_on = day
    if data.status == "recorded":
        ledger_kind = {
            "income": "salary", "additional": "income", "expense": "living",
            "debt": "external_debt", "savings": "savings",
        }[data.kind]
        debit = data.kind in ("expense", "debt")
        posting = post(db, wallet, -data.amount if debit else data.amount,
                       ledger_kind if mandatory else "expense", day, event_data=row.snapshot())
        personal.publish(db, posting, row)
        observation = db.get(CashObservation, (wallet.user_id, day))
        if observation and mandatory and data.kind in ("income", "expense"):
            field = "actual_income" if data.kind == "income" else "actual_expense"
            amount = getattr(observation, field) + data.amount
            if valid_money(amount):
                setattr(observation, field, amount)
            else:
                observation.reliable = False
    db.flush()
    return event_row(row, day, entry)


def user_row(user):
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "is_admin": user.is_admin,
        "is_demo": user.is_demo,
        "telegram_linked": bool(user.telegram_chat),
    }


def ratings_summary(db):
    scores = list(db.scalars(select(Rating.score)))
    return {
        "count": len(scores),
        "average": round(sum(scores) / len(scores), 2) if scores else None,
        "distribution": [scores.count(value) for value in range(1, 6)],
    }


def agent_summary(quotes, notices):
    """Where recent explanations came from and why GigaChat answers were rejected."""
    sources = {"gigachat": 0, "template": 0}
    fallbacks = {}
    for quote in quotes:
        sources[quote.decision.get("mode", "template")] += 1
        reason = quote.decision.get("fallback")
        if reason and reason != "disabled":
            fallbacks[reason] = fallbacks.get(reason, 0) + 1
    for notice in notices:
        if notice.kind != "delivery_ready":
            sources[notice.mode] += 1
    return {"sources": sources, "fallbacks": fallbacks}


def create_app(url=None):
    engine = build_engine(url) if url else engine_from_env()
    rules = DEFAULT_RULES
    demo_enabled = getenv("PARTLY_DEMO_ENABLED", "true").lower() == "true"
    secure_cookie = getenv("PARTLY_COOKIE_SECURE", "false").lower() == "true"

    @asynccontextmanager
    async def lifespan(_):
        initialize(engine)
        password = getenv("PARTLY_ADMIN_PASSWORD")
        if password:
            if len(password) < 12:
                raise ValueError(
                    "PARTLY_ADMIN_PASSWORD must contain at least 12 characters"
                )
            with transaction(engine, write=True) as db:
                admin = db.scalar(select(User).where(User.email == "admin@partly.test"))
                if not admin:
                    admin = User(
                        email="admin@partly.test",
                        name="Администратор",
                        password=password_hash(password),
                        is_admin=True,
                    )
                    db.add(admin)
                    db.flush()
                    create_wallet(db, admin.id, demo=False)
                elif not verify(password, admin.password):
                    admin.password = password_hash(password)
                    db.execute(delete(Login).where(Login.user_id == admin.id))
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="Partly", lifespan=lifespan)

    @app.get("/api/status")
    def status():
        return {
            "demo_enabled": demo_enabled,
            "telegram_enabled": bool(configured_bot()),
            "personal_sync": bool(configured_bot() and personal.enabled()),
        }

    @app.post("/api/telegram/link")
    def telegram_link(token: Token = None):
        bot = configured_bot()
        if not bot:
            raise HTTPException(404, "Уведомления в Telegram отключены")
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            return {"url": pairing_link(db, user, bot)}

    @app.delete("/api/telegram/link")
    def telegram_unlink(token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            user.telegram_chat = None
            db.execute(delete(TelegramLink).where(TelegramLink.user_id == user.id))
            return {"linked": False}

    @app.get("/api/me")
    def me(token: Token = None):
        with transaction(engine) as db:
            return user_row(current_user(db, token))

    @app.post("/api/auth/register", status_code=201)
    def register(data: Registration, response: Response, token: Token = None):
        email = data.email.lower()
        if email.endswith("@partly.test"):
            raise HTTPException(422, "Этот домен зарезервирован для демонстрации")
        encoded = password_hash(data.password)
        with transaction(engine, write=True) as db:
            if db.scalar(select(User.id).where(User.email == email)):
                raise HTTPException(409, "Аккаунт с таким адресом уже существует")
            user = User(email=email, name=data.name.strip(), password=encoded)
            db.add(user)
            db.flush()
            create_wallet(db, user.id, demo=False)
            start_session(db, response, user, secure_cookie, token)
            return user_row(user)

    @app.post("/api/auth/login")
    def login(data: Credentials, response: Response, token: Token = None):
        email = data.email.lower()
        with transaction(engine) as db:
            user = db.scalar(select(User).where(User.email == email))
            stored = user.password if user and not user.is_demo else None
        dummy = "0" * 32 + ":" + "0" * 128
        if not verify(data.password, stored or dummy) or not stored:
            raise HTTPException(401, "Неверная почта или пароль")
        with transaction(engine, write=True) as db:
            user = db.scalar(select(User).where(User.email == email))
            if user.password != stored:
                raise HTTPException(401, "Войдите с новым паролем")
            start_session(db, response, user, secure_cookie, token)
            return user_row(user)

    @app.post("/api/auth/demo")
    def demo(response: Response, token: Token = None):
        if not demo_enabled:
            raise HTTPException(404, "Демо отключено")
        with transaction(engine, write=True) as db:
            user = User(
                email=f"demo-{token_hex(8)}@partly.test",
                name="Гость",
                password="",
                is_demo=True,
            )
            db.add(user)
            db.flush()
            create_wallet(db, user.id, demo=True)
            start_session(db, response, user, secure_cookie, token)
            return user_row(user)

    @app.post("/api/auth/logout", status_code=204)
    def logout(response: Response, token: Token = None):
        if token:
            with transaction(engine, write=True) as db:
                db.execute(delete(Login).where(Login.digest == session_digest(token)))
        response.delete_cookie(COOKIE, secure=secure_cookie)

    @app.get("/api/products")
    def products(
        q: str = "",
        category: str = "",
        sort: Literal["popular", "asc", "desc"] = "popular",
    ):
        with transaction(engine) as db:
            query = select(Product)
            if q.strip():
                term = q.strip().casefold()
                # SQLite's default LIKE folds ASCII only. The bounded seed catalog fits in memory.
                ids = [
                    p.id
                    for p in db.scalars(query)
                    if term in f"{p.name} {p.category} {p.detail}".casefold()
                ]
                query = query.where(Product.id.in_(ids))
            if category:
                query = query.where(Product.category == category)
            if sort != "popular":
                query = query.order_by(
                    Product.price.asc() if sort == "asc" else Product.price.desc()
                )
            rows = db.scalars(query.order_by(Product.id))
            return {
                "categories": (*CATEGORIES, *COLLECTION_CATEGORIES),
                "products": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "category": p.category,
                        "price": p.price,
                        "detail": p.detail,
                        "image": p.image,
                        "card": COLLECTION_DETAILS.get(p.image),
                        "first": (p.price + rules.installments - 1)
                        // rules.installments,
                        "count": rules.installments,
                    }
                    for p in rows
                ],
            }

    @app.get("/api/overview")
    def dashboard(token: Token = None):
        with transaction(engine) as db:
            return overview(db, current_user(db, token))

    @app.get("/api/financial-profile")
    def own_financial_profile(token: Token = None):
        with transaction(engine) as db:
            user = current_user(db, token)
            day = today(db)
            terms = db.get(FinanceCalendar, user.id)
            events = list(profile_schedules(db, user.id))
            executions = {
                row.key: row for row in db.scalars(select(CalendarEntry).where(
                    CalendarEntry.user_id == user.id, CalendarEntry.key.like("@profile:%"),
                ))
            }
            return {
                "today": day, "income": terms.income, "monthly_expenses": terms.monthly_expenses,
                "obligations_complete": terms.obligations_complete,
                **personal.profile_data(db, user),
                "events": [event_row(row, day, executions.get(f"@profile:{row.id}:{row.day}")) for row in events],
                "pending_optional_expenses": [
                    {**row.event_data, "day": row.day, "amount": row.amount, "confirmed": row.confirmed}
                    for row in executions.values() if row.optional_expense and not row.settled_on
                ],
                "pending_obligations": [
                    {"event_id": int(row.key.split(":")[1]), "kind": row.kind,
                     "day": row.day, "amount": row.amount, "confirmed": row.confirmed}
                    for row in sorted(executions.values(), key=lambda row: (row.day, row.key))
                    if row.kind in ("expense", "debt") and not row.settled_on and not row.optional_expense
                ],
            }

    @app.put("/api/financial-profile/transactions/{ledger_id}/mandatory")
    def classify_expense(ledger_id: int, mandatory: bool, token: Token = None):
        with transaction(engine, write=True) as db:
            return personal.classify(db, current_user(db, token), ledger_id, mandatory)

    @app.post("/api/financial-profile/subscriptions", status_code=201)
    def add_subscription(data: Subscription, key: Key, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            return idempotent(db, user.id, key, ["subscription", data.model_dump()],
                              lambda: personal.change_subscription(db, user, data=data))

    @app.delete("/api/financial-profile/subscriptions/{sub_id}")
    def remove_subscription(sub_id: int, token: Token = None):
        with transaction(engine, write=True) as db:
            return personal.change_subscription(db, current_user(db, token), sub_id=sub_id)

    @app.put("/api/financial-profile")
    def update_own_financial_profile(data: CalendarSettings, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            day = today(db)
            update_terms(db.get(FinanceCalendar, user.id), data, day)
            return {"known_on": db.get(FinanceCalendar, user.id).known_on}

    @app.post("/api/financial-profile/events", status_code=201)
    def create_profile_event(data: ProfilePayment, key: Key, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            return idempotent(
                db, user.id, key, ["profile_event", data.model_dump(mode="json", exclude_unset=True)],
                lambda: save_profile_event(db, db.get(Wallet, user.id), data, today(db)),
            )

    @app.put("/api/financial-profile/events/{event_id}")
    def edit_profile_event(event_id: int, data: ProfilePayment, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            row = db.get(ProfileEvent, event_id)
            if row is None or row.user_id != user.id:
                raise HTTPException(404, "Событие календаря не найдено")
            return save_profile_event(db, db.get(Wallet, user.id), data, today(db), row)

    @app.post("/api/financial-profile/obligations/{event_id}/{due}/pay")
    def pay_profile_obligation(event_id: int, due: date, key: Key, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            day = today(db)
            entry = db.get(CalendarEntry, (user.id, f"@profile:{event_id}:{due}"))
            if entry is None or entry.day > day or entry.kind not in ("expense", "debt"):
                raise HTTPException(404, "Обязательство не найдено")

            def execute():
                if entry.settled_on:
                    return {"paid": 0}
                wallet = db.get(Wallet, user.id)
                kind = "living" if entry.kind == "expense" else "external_debt"
                posting = post(db, wallet, -entry.amount, "expense" if entry.optional_expense else kind,
                               day, event_data=entry.event_data)
                personal.publish_entry(db, posting, entry)
                entry.settled_on = day
                return {"paid": entry.amount}

            return idempotent(db, user.id, key, ["pay_obligation", event_id, due.isoformat()], execute)

    @app.post("/api/wallet/top-up")
    def topup(data: TopUp, key: Key, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)

            def execute():
                wallet = db.get(Wallet, user.id)
                post(db, wallet, data.amount, "topup", today(db))
                return {"balance": wallet.balance}

            return idempotent(db, user.id, key, ["topup", data.amount], execute)

    @app.get("/api/selections")
    def selections(token: Token = None):
        with transaction(engine) as db:
            user = current_user(db, token)
            result = {"cart": [], "favorite": []}
            for row in db.scalars(
                select(Selection).where(Selection.user_id == user.id)
            ):
                result[row.kind].append(row.product_id)
            return result

    @app.delete("/api/selections/cart")
    def clear_cart(token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            db.execute(delete(Selection).where(
                Selection.user_id == user.id, Selection.kind == "cart"
            ))
            return {"cart": []}

    @app.put("/api/selections/{kind}/{product_id}")
    def selection(
        kind: Literal["cart", "favorite"],
        product_id: int,
        selected: bool,
        token: Token = None,
    ):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            if not db.get(Product, product_id):
                raise HTTPException(404, "Товар не найден")
            row = db.get(Selection, (user.id, product_id, kind))
            if selected and not row:
                db.add(Selection(user_id=user.id, product_id=product_id, kind=kind))
            if row and not selected:
                db.delete(row)
            return {"selected": selected}

    @app.post("/api/quote")
    def quote(data: Basket, token: Token = None):
        with transaction(engine) as db:
            user = current_user(db, token)
            user_id, day = user.id, today(db)
            items = items_for(db, data.product_ids)
            snapshot, past_due = purchase_profile(db, user_id)
        total = sum(item["price"] for item in items)
        agent = UNDERWRITER.invoke(
            {"profile": snapshot, "price": total, "past_due": past_due}
        )
        result = {
            **agent["decision"],
            "text": agent["text"],
            "limit_text": agent["limit_text"],
            "mode": agent["mode"],
            "fallback": agent["fallback"],
            "items": items,
            "total": total,
        }
        with transaction(engine, write=True) as db:
            if today(db) < day:
                raise HTTPException(
                    409, "Виртуальная дата изменилась. Рассчитайте покупку заново."
                )
            row = Quote(user_id=user_id, day=day, decision=result)
            db.add(row)
            db.flush()
            return {**result, "id": row.id}

    @app.post("/api/quotes/{quote_id}/rating")
    def rate(quote_id: int, data: Score, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            quote = db.get(Quote, quote_id)
            if not quote or quote.user_id != user.id:
                raise HTTPException(404, "Решение не найдено")
            row = db.get(Rating, quote_id)
            if row:
                row.score = data.score
            else:
                db.add(
                    Rating(
                        quote_id=quote_id,
                        user_id=user.id,
                        score=data.score,
                        day=today(db),
                    )
                )
            return {"score": data.score}

    @app.post("/api/checkout")
    def buy(data: Checkout, key: Key, tasks: BackgroundTasks, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)

            def execute():
                result = checkout(db, user.id, data.product_ids, data.method)
                if result["approved"] and data.method == "bnpl":
                    order = db.get(Order, result["order_id"])
                    payment = db.scalar(
                        select(Installment)
                        .where(Installment.order_id == order.id, Installment.paid.is_(None))
                        .order_by(Installment.number)
                    )
                    if payment:
                        reminder = payment_reminder(db, order, payment, today(db))
                        tasks.add_task(enrich_notices, engine, [reminder])
                return result

            return idempotent(
                db,
                user.id,
                key,
                ["buy", data.method, data.product_ids],
                execute,
            )

    @app.post("/api/payments/{payment_id}")
    def pay_one(payment_id: int, key: Key, tasks: BackgroundTasks, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)

            def execute():
                payment = db.scalar(
                    select(Installment)
                    .join(Order)
                    .where(Installment.id == payment_id, Order.user_id == user.id)
                )
                if not payment:
                    raise HTTPException(404, "Платёж не найден")
                if payment.paid is None:
                    pay(db, db.get(Wallet, user.id), payment, today(db))
                    order = db.get(Order, payment.order_id)
                    notices = completion_notices(db, order, payment)
                    if notices:
                        tasks.add_task(enrich_notices, engine, notices)
                row = payment_row(payment)
                return {
                    **row,
                    "due": row["due"].isoformat(),
                    "paid": row["paid"].isoformat(),
                }

            return idempotent(db, user.id, key, ["pay", payment_id], execute)

    @app.post("/api/orders/{order_id}/receive")
    def receive_order(order_id: int, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            order = db.get(Order, order_id)
            if order is None or order.user_id != user.id:
                raise HTTPException(404, "Заказ не найден")
            day = today(db)
            if order.received_on is None:
                if delivery(order, day)["delivery_status"] != "ready":
                    raise HTTPException(409, "Заказ ещё не готов к получению")
                order.received_on = day
            return {"id": order.id, **delivery(order, day)}

    @app.post("/api/orders/{order_id}/repay")
    def repay_order(order_id: int, key: Key, tasks: BackgroundTasks, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)

            def execute():
                order = db.get(Order, order_id)
                if not order or order.user_id != user.id or order.method != "bnpl":
                    raise HTTPException(404, "Рассрочка не найдена")
                scheduled = list(
                    db.scalars(
                        select(Installment)
                        .where(
                            Installment.order_id == order.id, Installment.paid.is_(None)
                        )
                        .order_by(Installment.number)
                    )
                )
                wallet = db.get(Wallet, user.id)
                total = sum(payment.amount for payment in scheduled)
                if wallet.balance < total:
                    raise HTTPException(
                        409, "Недостаточно средств для полного погашения"
                    )
                day = today(db)
                for payment in scheduled:
                    pay(db, wallet, payment, day)
                if scheduled:
                    notices = completion_notices(db, order, scheduled[-1])
                    tasks.add_task(enrich_notices, engine, notices)
                return {"paid": total, "balance": wallet.balance}

            return idempotent(db, user.id, key, ["repay", order_id], execute)

    @app.post("/api/notices/read")
    def read_notices(through: int, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            db.execute(
                update(Notice)
                .where(Notice.user_id == user.id, Notice.id <= through, Notice.read.is_(False))
                .values(read=True)
            )
            return {"read": True}

    @app.post("/api/notices/{notice_id}/read")
    def read_notice(notice_id: int, token: Token = None):
        with transaction(engine, write=True) as db:
            user = current_user(db, token)
            notice = db.get(Notice, notice_id)
            if not notice or notice.user_id != user.id:
                raise HTTPException(404, "Уведомление не найдено")
            notice.read = True
            return {"read": True}

    @app.get("/api/admin")
    def admin_dashboard(token: Token = None):
        with transaction(engine) as db:
            viewer = current_user(db, token)

            def own(query, column):
                """Every signed-in user opens the panel; only the admin sees everyone."""
                return query if viewer.is_admin else query.where(column == viewer.id)

            quotes = list(
                db.scalars(
                    own(select(Quote), Quote.user_id).order_by(Quote.id.desc()).limit(100)
                )
            )
            notices = list(
                db.scalars(
                    own(select(Notice), Notice.user_id).order_by(Notice.id.desc()).limit(100)
                )
            )
            open_payments = own(
                select(Installment, Order).join(Order).where(Installment.paid.is_(None)),
                Order.user_id,
            )
            active_orders = db.execute(
                own(select(Order, func.sum(Installment.amount)), Order.user_id)
                .join(Installment)
                .where(Installment.paid.is_(None))
                .group_by(Order.id)
                .order_by(Order.id.desc())
                .limit(100)
            )
            day = today(db)
            return {
                "today": day,
                "rewind_unavailable": rewind_unavailable(db, day),
                "users": [
                    user_row(u)
                    for u in db.scalars(own(select(User), User.id).order_by(User.id.desc()))
                ],
                "evaluation": evaluation(),
                "ratings": ratings_summary(db),
                "agents": agent_summary(quotes, notices),
                "quotes": [
                    {"id": q.id, "user_id": q.user_id, "day": q.day, **q.decision}
                    for q in quotes
                ],
                "notices": [
                    {
                        "id": n.id,
                        "user_id": n.user_id,
                        "day": n.day,
                        "mode": n.mode,
                        "text": n.text,
                    }
                    for n in notices
                ],
                "active": db.scalar(
                    own(
                        select(func.count(func.distinct(Installment.order_id))).join(Order),
                        Order.user_id,
                    ).where(Installment.paid.is_(None))
                ),
                "overdue": db.scalar(
                    own(select(func.count(Installment.id)).join(Order), Order.user_id).where(
                        Installment.paid.is_(None), Installment.failed_on.is_not(None)
                    )
                ),
                "active_orders": [
                    {
                        "id": order.id,
                        "user_id": order.user_id,
                        "items": order.items,
                        "debt": debt,
                    }
                    for order, debt in active_orders
                ],
                "overdue_payments": [
                    {**payment_row(payment), "user_id": order.user_id}
                    for payment, order in db.execute(
                        open_payments.where(Installment.failed_on.is_not(None))
                        .order_by(Installment.due, Installment.id)
                        .limit(100)
                    )
                ],
                "ledger": [
                    {
                        "id": row.id,
                        "user_id": row.user_id,
                        "kind": row.kind,
                        "amount": row.amount,
                        "day": row.day,
                    }
                    for row in db.scalars(
                        own(select(Ledger), Ledger.user_id).order_by(Ledger.id.desc()).limit(100)
                    )
                ],
            }

    @app.post("/api/admin/advance")
    def advance_week(key: Key, tasks: BackgroundTasks, token: Token = None):
        with transaction(engine, write=True) as db:
            # The sandbox keeps its existing shared-clock access policy.
            viewer = current_user(db, token)
            result = idempotent(db, viewer.id, key, ["advance"], lambda: advance(db))
            tasks.add_task(enrich_notices, engine, result["notices"])
            return {"today": result["today"]}

    @app.post("/api/admin/rewind")
    def rewind_week(data: RewindRequest, key: Key, token: Token = None):
        with transaction(engine, write=True) as db:
            viewer = current_user(db, token)
            return idempotent(
                db,
                viewer.id,
                key,
                ["rewind", data.today.isoformat()],
                lambda: rewind(db, data.today),
            )

    @app.post("/api/admin/users/{user_id}/event")
    def simulate(user_id: int, data: SimulationEvent, key: Key, token: Token = None):
        with transaction(engine, write=True) as db:
            admin = current_user(db, token)
            user = db.get(User, user_id)
            # The admin manages demo profiles; everyone else only their own wallet.
            allowed = user and (user.is_demo if admin.is_admin else user.id == admin.id)
            if not allowed or (data.kind == "reset" and not user.is_demo):
                raise HTTPException(404, "Демонстрационный профиль не найден")

            def execute():
                if data.kind == "reset":
                    reset_demo(db, user)
                    return {"balance": db.get(Wallet, user.id).balance}
                return balance_event(
                    db, db.get(Wallet, user.id), data.kind, data.amount
                )

            return idempotent(
                db, admin.id, key, [user_id, data.kind, data.amount], execute
            )

    @app.put("/api/admin/users/{user_id}/calendar")
    def update_calendar(user_id: int, data: CalendarSettings, token: Token = None):
        with transaction(engine, write=True) as db:
            current_user(db, token, admin=True)
            calendar = db.get(FinanceCalendar, user_id)
            if calendar is None:
                raise HTTPException(404, "Финансовый профиль не найден")
            update_terms(calendar, data, today(db))
            return {"known_on": calendar.known_on}

    @app.post("/api/admin/users/{user_id}/calendar/entries", status_code=201)
    def add_calendar_entry(user_id: int, data: CalendarPayment, token: Token = None):
        with transaction(engine, write=True) as db:
            current_user(db, token, admin=True)
            if db.get(FinanceCalendar, user_id) is None:
                raise HTTPException(404, "Финансовый профиль не найден")
            day = today(db)
            if data.kind in ("income", "additional") and data.day <= day:
                raise HTTPException(
                    422, "Для ожидаемого поступления укажите будущую дату"
                )
            if db.get(CalendarEntry, (user_id, data.key)):
                raise HTTPException(409, "Событие уже внесено в календарь")
            entry = CalendarEntry(user_id=user_id, known_on=day, **data.model_dump())
            db.add(entry)
            if entry.kind == "expense" and entry.day <= day:
                record_discovered_expense(db, entry, day)
            return {"key": data.key, "known_on": day}

    return app


app = create_app()
