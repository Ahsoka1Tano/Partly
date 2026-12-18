from datetime import date
from typing import ClassVar

from sqlalchemy import JSON, CheckConstraint, ForeignKey, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    password: Mapped[str]
    is_admin: Mapped[bool] = mapped_column(default=False)
    is_demo: Mapped[bool] = mapped_column(default=False)
    telegram_chat: Mapped[str | None] = mapped_column(unique=True)


class Login(Base):
    __tablename__ = "logins"
    digest: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    expires: Mapped[int]


class TelegramLink(Base):
    __tablename__ = "telegram_links"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    digest: Mapped[str] = mapped_column(unique=True)
    expires: Mapped[int]


class Wallet(Base):
    __tablename__ = "wallets"
    __table_args__ = (CheckConstraint("balance >= 0"),)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    balance: Mapped[int] = mapped_column(default=0)
    income: Mapped[int]
    expenses: Mapped[int]


class FinanceCalendar(Base):
    __tablename__ = "finance_calendars"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    known_on: Mapped[date]
    income: Mapped[int | None]
    monthly_expenses: Mapped[int | None]
    obligations_complete: Mapped[bool]


class CalendarEntry(Base):
    __tablename__ = "calendar_entries"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str]
    day: Mapped[date]
    amount: Mapped[int]
    known_on: Mapped[date]
    confirmed: Mapped[bool]
    settled_on: Mapped[date | None]
    event_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    @property
    def optional_expense(self):
        return self.kind == "expense" and not (self.event_data or {}).get("mandatory", True)


class ProfileEvent(Base):
    __tablename__ = "profile_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    label: Mapped[str]
    kind: Mapped[str]
    day: Mapped[date]
    amount: Mapped[int]
    frequency: Mapped[str]
    category: Mapped[str | None]
    mandatory: Mapped[bool] = mapped_column(default=True, server_default="1")

    def snapshot(self):
        return {"event_id": self.id, "label": self.label, "category": self.category,
                "frequency": self.frequency, "mandatory": self.mandatory}
    status: Mapped[str]
    known_on: Mapped[date]


class CashObservation(Base):
    __tablename__ = "cash_observations"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)
    plan_known_on: Mapped[date]
    plan_income: Mapped[int]
    actual_income: Mapped[int]
    plan_expense: Mapped[int]
    actual_expense: Mapped[int]
    reliable: Mapped[bool] = mapped_column(default=True)


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    category: Mapped[str]
    price: Mapped[int]
    detail: Mapped[str]
    image: Mapped[int]


class Selection(Base):
    __tablename__ = "selections"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(primary_key=True)


class Quote(Base):
    __tablename__ = "quotes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    day: Mapped[date]
    decision: Mapped[dict] = mapped_column(JSON)


class Rating(Base):
    """How clear the user found an explanation, from 1 to 5."""

    __tablename__ = "ratings"
    __table_args__ = (CheckConstraint("score BETWEEN 1 AND 5"),)
    quote_id: Mapped[int] = mapped_column(ForeignKey("quotes.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    score: Mapped[int]
    day: Mapped[date]


class Order(Base):
    __tablename__ = "orders"
    __table_args__: ClassVar = {"sqlite_autoincrement": True}
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    day: Mapped[date]
    items: Mapped[list[dict]] = mapped_column(JSON)
    total: Mapped[int]
    method: Mapped[str]
    received_on: Mapped[date | None]


class Installment(Base):
    __tablename__ = "installments"
    __table_args__ = (
        UniqueConstraint("order_id", "number"),
        CheckConstraint("amount > 0"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    number: Mapped[int]
    amount: Mapped[int]
    due: Mapped[date]
    paid: Mapped[date | None]
    failed_on: Mapped[date | None]


class Ledger(Base):
    __tablename__ = "ledger"
    __table_args__ = (
        UniqueConstraint("installment_id"),
        CheckConstraint("amount != 0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount: Mapped[int]
    kind: Mapped[str]
    day: Mapped[date]
    event_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    installment_id: Mapped[int | None] = mapped_column(ForeignKey("installments.id"))


class PostingDetail(Base):
    """Provenance shared by Partly history and personal budget reconciliation."""
    __tablename__ = "posting_details"
    ledger_id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    event_id: Mapped[int | None]
    chat: Mapped[str | None]
    operation_id: Mapped[int | None] = mapped_column(unique=True)
    exported: Mapped[bool] = mapped_column(default=False)
    category: Mapped[str | None]
    label: Mapped[str]
    source_day: Mapped[date | None]


class BudgetUpdate(Base):
    __tablename__ = "budget_updates"
    key: Mapped[str] = mapped_column(primary_key=True)
    result: Mapped[dict] = mapped_column(JSON)


class Notice(Base):
    __tablename__ = "notices"
    __table_args__ = (
        UniqueConstraint("installment_id", "kind"),
        UniqueConstraint("order_id", "kind"),
        {"sqlite_autoincrement": True},
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    installment_id: Mapped[int | None] = mapped_column(ForeignKey("installments.id"))
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    day: Mapped[date]
    kind: Mapped[str]
    text: Mapped[str]
    mode: Mapped[str]
    read: Mapped[bool] = mapped_column(default=False)
    telegram_attempted: Mapped[bool] = mapped_column(default=False)


class Clock(Base):
    __tablename__ = "clock"
    id: Mapped[int] = mapped_column(primary_key=True)
    today: Mapped[date]


class SimulationWeek(Base):
    __tablename__ = "simulation_weeks"
    day: Mapped[date] = mapped_column(primary_key=True)
    last_ledger_id: Mapped[int]
    generated_entries: Mapped[list[tuple[int, str]]] = mapped_column(JSON)


class Operation(Base):
    __tablename__ = "operations"
    user_id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    fingerprint: Mapped[str]
    result: Mapped[dict] = mapped_column(JSON)
