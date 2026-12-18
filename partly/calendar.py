from calendar import monthrange
from datetime import timedelta

from sqlalchemy import or_, select

from .models import (
    CalendarEntry,
    CashObservation,
    FinanceCalendar,
    ProfileEvent,
    Wallet,
)
from .risk import HISTORY_MINIMUM, HORIZON, CashEvent, HistoryDay, Profile, valid_money


def synthetic_calendar(wallet, day):
    return FinanceCalendar(
        user_id=wallet.user_id,
        known_on=day,
        income=wallet.income,
        monthly_expenses=wallet.expenses,
        obligations_complete=True,
    )


def seed_calendars(db, day):
    unconfigured = (
        select(Wallet)
        .outerjoin(FinanceCalendar, Wallet.user_id == FinanceCalendar.user_id)
        .where(FinanceCalendar.user_id.is_(None))
    )
    db.add_all(synthetic_calendar(wallet, day) for wallet in db.scalars(unconfigured))


def regular_flows(terms, day):
    """Fixed calendar of the virtual profile, separate from the risk rule."""
    income = 0
    if terms.income is not None:
        if day.day == 5:
            income = terms.income // 2
        elif day.day == 20:
            income = terms.income - terms.income // 2
    expense = 0
    if terms.monthly_expenses is not None:
        monthly = terms.monthly_expenses
        if day.day == 2:
            expense = monthly * 40 // 100
        elif day.day in (9, 16):
            expense = monthly * 20 // 100
        elif day.day == 24:
            expense = monthly - monthly * 40 // 100 - 2 * (monthly * 20 // 100)
    return income, expense


def profile_schedules(db, user_id):
    return db.scalars(
        select(ProfileEvent)
        .where(ProfileEvent.user_id == user_id)
        .order_by(
            ProfileEvent.day,
            ProfileEvent.id,
        )
    )


def occurrences(schedules, start, end):
    for row in schedules:
        if row.status == "recorded":
            continue
        day = max(start, row.day)
        while day <= end:
            if (
                day == row.day
                or (row.frequency == "weekly" and (day - row.day).days % 7 == 0)
                or (
                    row.frequency == "monthly"
                    and day.day == min(row.day.day, monthrange(day.year, day.month)[1])
                )
            ):
                yield CalendarEntry(
                    user_id=row.user_id,
                    key=f"@profile:{row.id}:{day}",
                    kind=row.kind,
                    day=day,
                    amount=row.amount,
                    known_on=row.known_on,
                    confirmed=row.status == "confirmed",
                    event_data=row.snapshot(),
                )
            if row.frequency == "once":
                break
            day += timedelta(days=1)


def record_discovered_expense(db, entry, as_of):
    observation = db.get(CashObservation, (entry.user_id, entry.day))
    if observation is None:
        return
    amount = observation.actual_expense + entry.amount
    if entry.day == as_of and entry.confirmed and valid_money(amount):
        observation.actual_expense = amount
    else:
        observation.reliable = False


def is_overdue(row, as_of):
    return (not row.paid or row.paid > as_of) and (
        (row.failed_on and row.failed_on <= as_of) or row.due < as_of
    )


def risk_profile(db, wallet, as_of, installments):
    terms = db.get(FinanceCalendar, wallet.user_id)
    active = any(is_overdue(row, as_of) for row in installments)
    if terms is None or terms.known_on > as_of:
        return Profile(as_of, wallet.balance, None, overdue=active)
    end = as_of + timedelta(days=HORIZON)
    schedules = list(profile_schedules(db, wallet.user_id))
    entries = db.scalars(
        select(CalendarEntry).where(
            CalendarEntry.user_id == wallet.user_id,
            CalendarEntry.known_on <= as_of,
            CalendarEntry.day <= end,
            or_(CalendarEntry.settled_on.is_(None), CalendarEntry.settled_on > as_of),
        )
    )
    events = [
        CashEvent(
            "entry:" + row.key,
            row.kind,
            row.day,
            row.amount,
            row.known_on,
            row.confirmed,
        )
        for row in entries if not row.optional_expense
    ]
    events.extend(
        CashEvent(
            "entry:" + row.key,
            row.kind,
            row.day,
            row.amount,
            row.known_on,
            row.confirmed,
        )
        for row in occurrences(schedules, as_of + timedelta(days=1), end)
        if not row.optional_expense
    )
    events.extend(
        CashEvent(f"bnpl:{row.id}", "debt", row.due, row.amount, as_of)
        for row in installments
        if (not row.paid or row.paid > as_of) and row.due <= end
    )
    for offset in range(1, HORIZON + 1):
        day = as_of + timedelta(days=offset)
        income, expense = regular_flows(terms, day)
        if income:
            events.append(
                CashEvent(
                    f"regular-income:{day}", "income", day, income, terms.known_on
                )
            )
        if expense:
            events.append(
                CashEvent(
                    f"regular-expense:{day}", "expense", day, expense, terms.known_on
                )
            )
    history = db.scalars(
        select(CashObservation).where(
            CashObservation.user_id == wallet.user_id,
            CashObservation.day < as_of,
            CashObservation.reliable.is_(True),
            CashObservation.day
            >= as_of - timedelta(days=HISTORY_MINIMUM + HORIZON - 1),
        )
    )
    monthly_expenses = terms.monthly_expenses
    if monthly_expenses is not None:
        monthly_expenses += sum(
            (row.amount * 52 + 11) // 12 if row.frequency == "weekly" else row.amount
            for row in schedules
            if row.kind == "expense"
            and row.mandatory
            and row.status == "confirmed"
            and row.known_on <= as_of
            and row.day <= end
            and row.frequency != "once"
        )
    return Profile(
        as_of,
        wallet.balance,
        monthly_expenses,
        terms.obligations_complete,
        terms.income is not None,
        active,
        tuple(events),
        tuple(
            HistoryDay(
                row.day,
                row.plan_known_on,
                row.plan_income,
                row.actual_income,
                row.plan_expense,
                row.actual_expense,
            )
            for row in history
        ),
        calendar_known_on=terms.known_on,
    )
