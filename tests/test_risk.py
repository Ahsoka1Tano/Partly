from dataclasses import replace
from datetime import date, timedelta

import pytest

from partly.evaluation import reference_cases
from partly.risk import MAX_MONEY, CashEvent, HistoryDay, Profile, assess, forecast

DAY = date(2026, 12, 1)


def event(key, kind, offset, amount, *, known=0, confirmed=True, settled_on=None):
    return CashEvent(
        key,
        kind,
        DAY + timedelta(days=offset),
        amount,
        DAY + timedelta(days=known),
        confirmed,
        settled_on,
    )


def history(count, expenses=None):
    expenses = expenses if expenses is not None else [0] * count
    return tuple(
        HistoryDay(
            DAY - timedelta(days=count - index),
            DAY - timedelta(days=100),
            0,
            0,
            0,
            expense,
        )
        for index, expense in enumerate(expenses)
    )


def profile(*, rows=(), events=(), balance=1_004_044):
    return Profile(
        DAY,
        balance,
        100_000,
        obligations_complete=True,
        calendar_confirmed=True,
        events=events,
        history=rows,
    )


def test_personal_q75_starts_at_60_complete_days_and_rounds_up():
    rows = history(60, [0] * 15 + [1] * 15 + [2] * 15 + [3] * 15)
    earnings = (event("salary", "income", 7, 100_000),)
    actual = forecast(profile(rows=rows, events=earnings))
    assert actual.history_mode == "personal"
    # The 75th-percentile position is 44.25 on day 1 and 29.25 on day 21.
    # On day 21, the adjacent windows have total errors of 46 and 48.
    assert (
        actual.days[0].reserve,
        actual.days[1].reserve,
        actual.days[21].reserve,
    ) == (0, 3, 47)
    assert actual.days[21].income == 100_000
    day_zero = HistoryDay(DAY, DAY, 0, 0, 0, 900_000)
    for incomplete in (rows[1:], rows[1:] + (day_zero,), rows[:20] + rows[21:]):
        group = forecast(profile(rows=incomplete, events=earnings))
        assert group.history_mode == "group"
        assert (group.days[21].reserve, group.days[21].income) == (4_044, 0)
    unknown_forecast = forecast(replace(profile(rows=rows), calendar_confirmed=False))
    assert unknown_forecast.history_mode == "group"
    untrustworthy = tuple(replace(row, plan_known_on=row.day) for row in rows)
    assert forecast(profile(rows=untrustworthy)).history_mode == "group"


def test_saved_gift_timing_and_known_debts_count_once():
    events = (
        event("received", "additional", -1, 200_000, settled_on=DAY),
        event("not-received", "income", 0, 400_000),
        event("gift", "additional", 8, 300_000),
        event("estimated", "income", 5, 800_000, confirmed=False),
        event("unknown", "debt", 6, 600_000, known=1),
        event("arrears", "expense", -2, 20_000),
        event("known", "debt", 7, 40_000, settled_on=DAY + timedelta(days=7)),
        event("outside", "debt", 22, 5_000_000),
        event("savings", "savings", 14, 50_000),
    )
    result = forecast(profile(rows=history(60), events=events, balance=500_000))
    assert result.reserved_expenses == 20_000
    assert result.days[0].cash == 480_000
    assert result.days[7].cash == 440_000
    assert result.days[8].cash == 740_000
    assert result.days[21].cash == 790_000
    assert result.limiting_date == "2026-12-22"
    assert result.limit == 592_500


def test_exact_schedule_checks_all_days_after_a_kopeck_goes_to_the_first_part():
    events = (
        event("due", "debt", 0, 1),
        *(event(f"cash-{offset}", "savings", offset, 1) for offset in (7, 14, 21)),
    )
    snapshot = profile(rows=history(60), events=events, balance=2)
    decision = assess(snapshot, 5)
    assert (decision.limit, decision.forecast.equal_price, decision.reason) == (
        3,
        4,
        "schedule",
    )
    assert decision.amounts == (2, 1, 1, 1)
    assert decision.dates == ("2026-12-01", "2026-12-08", "2026-12-15", "2026-12-22")
    assert assess(snapshot, 4).approved
    with pytest.raises(ValueError):
        assess(snapshot, 3)


def test_off_schedule_expense_can_bind_before_the_next_installment():
    events = (event("external", "debt", 10, 102), event("income", "income", 11, 120))
    projection = forecast(profile(rows=history(60), events=events, balance=100))
    assert projection.limiting_date == "2026-12-11"
    assert projection.limit == 0
    assert projection.reason == "budget_deficit"


def test_active_overdue_veto_preserves_the_underlying_equal_installment_budget():
    decision = assess(replace(profile(balance=40_004_044), overdue=True), 4)
    assert (decision.limit, decision.forecast.equal_price, decision.reason) == (0, 0, "overdue")
    assert decision.forecast.q == 10_000_000


def test_invalid_amounts_unknown_obligations_and_duplicate_ids_fail_closed():
    flow = event("debt", "debt", 1, 10)
    for events in (
        (flow, flow),
        (replace(flow, amount=-1),),
        (replace(flow, confirmed=False),),
    ):
        assert assess(profile(events=events), 4).reason == "insufficient_data"
    assert (
        assess(replace(profile(), monthly_expenses=0), 4).reason == "insufficient_data"
    )
    assert (
        forecast(
            profile(balance=MAX_MONEY, events=(event("extra", "savings", 1, 1),))
        ).limit
        == 0
    )


@pytest.mark.parametrize(
    "case_id,profile,price,limit,reason",
    list(reference_cases()),
    ids=[case[0] for case in reference_cases()],
)
def test_synthetic_reference_cases(case_id, profile, price, limit, reason):
    decision = assess(profile, price)
    assert decision.limit == limit, case_id
    assert decision.reason == reason
    assert decision.approved is (reason == "approved")
