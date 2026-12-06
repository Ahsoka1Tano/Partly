import csv
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from fractions import Fraction
from math import ceil
from pathlib import Path
from typing import Literal

MODEL_VERSION = "1.3"
RESERVE_VERSION = "v1.3-expense-Q75"
HORIZON = 21
HISTORY_MINIMUM = 60
MAX_MONEY = 2**53 - 1
FlowKind = Literal["income", "additional", "expense", "debt", "savings"]


@dataclass(frozen=True)
class Rules:
    installments = 4
    interval_days = 7


DEFAULT_RULES = Rules()


def _load_group_reserve():
    with (
        Path(__file__)
        .with_name("group_reserve_v1_3.csv")
        .open(newline="", encoding="utf-8") as file
    ):
        rows = list(csv.DictReader(file))
    ratios = tuple(Fraction(row["expense_Q75"]) for row in rows)
    if (
        [int(row["day"]) for row in rows] != list(range(HORIZON + 1))
        or ratios[0] != 0
        or min(ratios) < 0
    ):
        raise ValueError("Invalid v1.3 reserve table")
    return ratios


GROUP_RESERVE = _load_group_reserve()


@dataclass(frozen=True)
class CashEvent:
    key: str
    kind: FlowKind
    day: date
    amount: int
    known_on: date
    confirmed: bool = True
    settled_on: date | None = None


@dataclass(frozen=True)
class HistoryDay:
    day: date
    plan_known_on: date
    plan_income: int
    actual_income: int
    plan_expense: int
    actual_expense: int

    @property
    def error(self) -> int:
        return (
            self.plan_income
            - self.actual_income
            + self.actual_expense
            - self.plan_expense
        )


@dataclass(frozen=True)
class Profile:
    as_of: date
    balance: int
    monthly_expenses: int | None
    obligations_complete: bool = False
    calendar_confirmed: bool = False
    overdue: bool = False
    events: tuple[CashEvent, ...] = ()
    history: tuple[HistoryDay, ...] = ()
    calendar_known_on: date | None = None


@dataclass(frozen=True)
class ForecastDay:
    day: str
    savings: int
    income: int
    additional: int
    expenses: int
    debts: int
    reserve: int
    cash: int


@dataclass(frozen=True)
class Forecast:
    limit: int
    q: int
    equal_price: int
    reason: str | None
    limiting_date: str | None
    history_mode: str
    snapshot_date: str
    wallet: int
    reserved_expenses: int = 0
    days: tuple[ForecastDay, ...] = ()
    version: str = MODEL_VERSION
    reserve_version: str = RESERVE_VERSION
    calendar_known_on: str | None = None


@dataclass(frozen=True)
class Decision:
    approved: bool
    limit: int
    reason: str
    amounts: tuple[int, ...]
    dates: tuple[str, ...]
    forecast: Forecast


def valid_money(value) -> bool:
    return type(value) is int and 0 <= value <= MAX_MONEY


def _personal_reserve(profile: Profile) -> tuple[int, ...] | None:
    observed = [row for row in profile.history if row.day < profile.as_of]
    history = {row.day: row for row in observed}
    if len(history) != len(observed) or not profile.calendar_confirmed:
        return None
    recent = []
    for offset in range(1, HISTORY_MINIMUM + HORIZON):
        row = history.get(profile.as_of - timedelta(days=offset))
        if (
            row is None
            or row.plan_known_on >= row.day
            or not all(
                valid_money(amount)
                for amount in (
                    row.plan_income,
                    row.actual_income,
                    row.plan_expense,
                    row.actual_expense,
                )
            )
        ):
            break
        recent.append(row)
    if len(recent) < HISTORY_MINIMUM:
        return None
    reserves = [0]
    for width in range(1, HORIZON + 1):
        errors = []
        for end in range(min(HISTORY_MINIMUM, len(recent) - width + 1)):
            window = recent[end : end + width]
            if all(row.plan_known_on < window[-1].day for row in window):
                errors.append(sum(row.error for row in window))
        if not errors:
            return None
        errors.sort()
        index, fraction = divmod(3 * (len(errors) - 1), 4)
        lower = errors[index]
        upper = errors[min(index + 1, len(errors) - 1)]
        reserves.append(
            max(0, ceil(Fraction(lower * (4 - fraction) + upper * fraction, 4)))
        )
    return tuple(reserves)


def forecast(profile: Profile) -> Forecast:
    as_of = profile.as_of
    calendar_date = profile.calendar_known_on and profile.calendar_known_on.isoformat()
    failure = Forecast(
        0,
        0,
        0,
        "overdue" if profile.overdue else "insufficient_data",
        None,
        "insufficient",
        as_of.isoformat(),
        profile.balance,
        calendar_known_on=calendar_date,
    )
    if (
        not profile.obligations_complete
        or (profile.calendar_known_on is not None and profile.calendar_known_on > as_of)
        or not valid_money(profile.balance)
        or not valid_money(profile.monthly_expenses)
        or profile.monthly_expenses == 0
    ):
        return failure
    events = [event for event in profile.events if event.known_on <= as_of]
    if (
        len({event.key for event in events}) != len(events)
        or any(
            not valid_money(event.amount)
            or event.kind not in ("income", "additional", "expense", "debt", "savings")
            for event in events
        )
        or any(not e.confirmed for e in events if e.kind in ("expense", "debt"))
    ):
        return failure
    reserve = _personal_reserve(profile)
    mode = "personal" if reserve is not None else "group"
    if reserve is None:
        reserve = tuple(
            ceil(profile.monthly_expenses * ratio) for ratio in GROUP_RESERVE
        )

    deltas = [Counter() for _ in reserve]
    reserved_expenses = 0
    for event in events:
        if not event.confirmed or (
            event.settled_on is not None and event.settled_on <= as_of
        ):
            continue
        offset = (event.day - as_of).days
        if offset > HORIZON:
            continue
        if event.kind in ("income", "additional") and (mode == "group" or offset <= 0):
            continue
        if event.kind == "expense" and offset <= 0:
            reserved_expenses += event.amount
        else:
            deltas[max(0, offset)][event.kind] += event.amount

    running = Counter()
    days = []
    for index, amounts in enumerate(deltas):
        running.update(amounts)
        resources = (
            profile.balance
            + running["savings"]
            + running["income"]
            + running["additional"]
        )
        obligations = (
            running["expense"] + running["debt"] + reserved_expenses + reserve[index]
        )
        if not valid_money(resources) or not valid_money(obligations):
            return failure
        days.append(
            ForecastDay(
                (as_of + timedelta(days=index)).isoformat(),
                running["savings"],
                running["income"],
                running["additional"],
                running["expense"],
                running["debt"],
                reserve[index],
                resources - obligations,
            )
        )
    limiting = min(range(len(days)), key=lambda t: Fraction(days[t].cash, 1 + t // 7))
    q = max(0, days[limiting].cash // (1 + limiting // 7))
    available = 0 if profile.overdue else q
    reason = (
        "overdue"
        if profile.overdue
        else "budget_deficit"
        if days[limiting].cash < 0
        else None
    )
    return Forecast(
        available * 3,
        q,
        available * 4,
        reason,
        days[limiting].day,
        mode,
        as_of.isoformat(),
        profile.balance,
        reserved_expenses,
        tuple(days),
        calendar_known_on=calendar_date,
    )


def assess(profile: Profile, price: int) -> Decision:
    if not valid_money(price) or price < DEFAULT_RULES.installments:
        raise ValueError("Invalid BNPL purchase amount")
    base, remainder = divmod(price, DEFAULT_RULES.installments)
    amounts = tuple(
        base + int(index < remainder) for index in range(DEFAULT_RULES.installments)
    )
    dates = tuple(
        (
            profile.as_of + timedelta(days=index * DEFAULT_RULES.interval_days)
        ).isoformat()
        for index in range(DEFAULT_RULES.installments)
    )
    projection = forecast(profile)
    reason = projection.reason
    if reason is None:
        if projection.q == 0 or price - amounts[0] > projection.limit:
            reason = "limit"
        elif amounts[0] > profile.balance:
            reason = "balance"
        elif any(
            sum(amounts[: 1 + index // 7]) > day.cash
            for index, day in enumerate(projection.days)
        ):
            reason = "schedule"
    return Decision(
        reason is None,
        projection.limit,
        reason or "approved",
        amounts,
        dates,
        projection,
    )
