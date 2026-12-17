from contextlib import contextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from httpx import ConnectError

from partly import agents
from partly.risk import CashEvent, Profile, forecast

DAY = date(2026, 12, 1)


def snapshot(balance, *, savings=0, overdue=False):
    events = (CashEvent("savings", "savings", DAY, savings, DAY),) if savings else ()
    return Profile(
        DAY, balance, 100_000, obligations_complete=True, overdue=overdue, events=events
    )


def plain(text):
    return text.replace(" ", " ")


def fake_gigachat(monkeypatch, answers):
    """Replace the SDK with a stub that returns the given answers in order."""
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "synthetic-sdk-fixture")
    requests = []

    def chat(payload):
        requests.append(payload)
        text = answers[len(requests) - 1]
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=text))]
        )

    @contextmanager
    def sdk(**_):
        yield SimpleNamespace(chat=chat)

    monkeypatch.setattr(agents, "GigaChat", sdk)
    return requests


def test_template_explains_decision_and_limit_with_exact_numbers(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    profile = snapshot(2_004_044)
    quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 1_299_000})
    assert quote["decision"]["approved"]
    assert quote["mode"] == "template" and quote["fallback"] == "disabled"
    assert plain(quote["text"]) == (
        "Покупка одобрена: первый платёж 3 247,50 ₽ есть на балансе, "
        "а остаток 9 742,50 ₽ укладывается в лимит 15 000 ₽."
    )
    assert plain(quote["limit_text"]) == (
        "Лимит 15 000 ₽ учитывает прогноз на 21 день, а самый тесный бюджет с групповым резервом 40,44 ₽ приходится на 22 декабря."
    )


def test_limit_sentence_explains_large_limits_and_overdue():
    large = forecast(snapshot(40_004_044))
    assert plain(agents.limit_sentence(large)).startswith("Лимит 300 000 ₽")
    overdue = forecast(snapshot(40_004_044, overdue=True))
    assert (
        plain(agents.limit_sentence(overdue))
        == "Лимит 0 ₽, пока есть просроченный платёж."
    )


def test_gigachat_rephrasing_is_shown_only_when_it_keeps_the_facts(monkeypatch):
    profile = snapshot(123_456, savings=880_588)
    good = "Чтобы внести первый платёж 2 500 ₽, пополните баланс: сейчас на нём 1 234,56 ₽."
    requests = fake_gigachat(monkeypatch, [good])
    quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 1_000_000})
    assert quote["decision"]["reason"] == "balance"
    assert quote["decision"]["limit"] == 750_000
    assert not quote["decision"]["approved"]
    assert quote["mode"] == "gigachat" and quote["fallback"] is None
    assert quote["text"] == good
    # The model only sees the factual sentence, never the decision rules.
    assert plain(requests[0]["messages"][-1]["content"]) == (
        "Для первого платежа нужно 2 500 ₽, а на балансе сейчас 1 234,56 ₽."
    )


def test_rejected_rephrasings_fall_back_to_the_template(monkeypatch):
    profile = snapshot(123_456, savings=880_588)
    reference = "Для первого платежа нужно 2 500 ₽, а на балансе сейчас 1 234,56 ₽."
    cases = {
        "numbers": "Нужно 3 000 ₽ на первый платёж, а у вас 1 234,56 ₽.",
        "not_one_sentence": "Не хватает денег. Нужно 2 500 ₽, на балансе 1 234,56 ₽.",
        "jargon": "Скоринг отказал: нужно 2 500 ₽, а на балансе 1 234,56 ₽.",
        "length": "Нет.",
        "currency": "Для первого платежа нужно 2 500 рублей, а на балансе 1 234,56 ₽.",
        "meaning": "Для первого платежа нужно 2 500 ₽, а у вас 1 234,56 ₽.",
    }
    for problem, answer in cases.items():
        fake_gigachat(monkeypatch, [answer])
        quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 1_000_000})
        assert (quote["mode"], quote["fallback"]) == ("template", problem)
        assert quote["text"] == reference


def test_reminders_name_the_amount_date_and_product(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    state = {
        "amount": 324_750,
        "balance": 100_000,
        "due": date(2026, 12, 16),
        "product": "Sonic Studio Max",
    }
    low = agents.REMINDER.invoke({**state, "overdue": False})
    assert low["reason"] == "low_balance"
    assert plain(low["text"]) == (
        "16 декабря спишем 3 247,50 ₽ за Sonic Studio Max, а на балансе "
        "сейчас 1 000 ₽, пополните кошелёк заранее."
    )
    late = agents.REMINDER.invoke({**state, "overdue": True})
    assert late["reason"] == "overdue"
    assert "3 247,50 ₽ за Sonic Studio Max просрочен с 16 декабря" in plain(
        late["text"]
    )
    ok = agents.REMINDER.invoke({**state, "balance": 500_000, "overdue": False})
    assert ok["reason"] == "upcoming"
    for result in (low, late, ok):
        assert (
            agents.check_sentence(result["text"], result["reference"], result["keep"])
            is None
        )
    flipped = (
        "16 декабря спишем 3 247,50 ₽ за Sonic Studio Max и оставим их на балансе."
    )
    assert agents.check_sentence(flipped, ok["reference"], ok["keep"]) == "meaning"


def test_few_shot_examples_pass_their_own_checks():
    keys = ("approved", "limit", "balance", "overdue", "low_balance")
    for (reference, answer), key in zip(agents.EXAMPLES, keys):
        assert agents.check_sentence(answer, reference, agents.KEEP[key]) is None


@pytest.mark.parametrize(
    "reason, profile, price, facts, answer",
    [
        (
            "limit", snapshot(2_004_044), 7_499_000, ["56242,50", "15000"],
            "После первого платежа останется 56 242,50 ₽, что больше вашего лимита 15 000 ₽.",
        ),
        (
            "balance", snapshot(123_456, savings=880_588), 1_000_000, ["2500", "1234,56"],
            "На первый платёж нужно 2 500 ₽, а на балансе всего 1 234,56 ₽.",
        ),
        (
            "overdue", snapshot(0, overdue=True), 100_000, ["0", "1050", "30"],
            "Ваш лимит равен 0 ₽ из-за просроченного платежа на 1 050 ₽ за 30 ноября.",
        ),
        (
            "insufficient_data", Profile(DAY, 0, None), 100_000, [],
            "Для расчёта лимита недостаточно данных о ваших ежемесячных расходах.",
        ),
        (
            "budget_deficit",
            Profile(
                DAY, 10_000, 100_000, True,
                events=(
                    CashEvent("rent", "expense", DAY + timedelta(days=2), 14_500, DAY),
                    CashEvent("debt", "debt", DAY + timedelta(days=3), 50_000, DAY),
                ),
            ),
            100_000, ["3", "45"],
            "По прогнозу, к 3 декабря вам не хватит 45 ₽ на обязательные расходы.",
        ),
        (
            "schedule", snapshot(1_004_044), 1_000_001, ["22", "10000,01", "10000", "0,01"],
            "По прогнозу, к 22 декабря на взносы нужно 10 000,01 ₽, доступно 10 000 ₽, не хватит 0,01 ₽.",
        ),
    ],
    ids=["limit", "balance", "overdue", "insufficient_data", "budget_deficit", "schedule"],
)
def test_one_shot_refusal(monkeypatch, reason, profile, price, facts, answer):
    requests = fake_gigachat(monkeypatch, [answer])
    state = {"profile": profile, "price": price}
    if reason == "overdue":
        state["past_due"] = ((DAY - timedelta(days=1), 105_000),)
    quote = agents.UNDERWRITER.invoke(state)
    assert quote["decision"]["reason"] == reason
    (payload,) = requests
    messages = payload["messages"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    pair = tuple(m["content"] for m in messages[1:3])
    assert pair == agents.REJECTION_EXAMPLES[reason]
    assert agents.check_sentence(pair[1], pair[0], agents.KEEP[reason], reason=reason) is None
    assert messages[-1]["content"] == quote["reference"]
    assert agents.numbers(quote["reference"]) == facts
    assert payload["temperature"] == 0.1 and payload["max_tokens"] == 80
    assert (quote["mode"], quote["text"]) == ("gigachat", answer)
    if reason == "budget_deficit":
        assert quote["decision"]["forecast"]["limiting_date"] != "2026-12-03"
        assert "без новой покупки" in quote["limit_text"]


def test_deficit_names_only_costs_in_first_negative_day(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    state = {"profile": snapshot(0), "price": 100_000}
    quote = agents.UNDERWRITER.invoke(state)
    assert plain(quote["text"]) == "По прогнозу, к 6 декабря на резерв не хватит 1 ₽."
    assert agents.check_sentence(quote["text"], quote["text"], quote["keep"]) is None

    debt = CashEvent("due", "debt", DAY + timedelta(days=5), 10_000, DAY)
    state["profile"] = Profile(DAY, 10_000, 100_000, True, events=(debt,))
    quote = agents.UNDERWRITER.invoke(state)
    assert "платежи по долгам и резерв" in quote["text"]
    assert "расход" not in quote["text"]


def test_approval_and_overdue_reminder_keep_their_original_prompt(monkeypatch):
    requests = fake_gigachat(monkeypatch, ["", ""])
    agents.UNDERWRITER.invoke({"profile": snapshot(2_004_044), "price": 1_299_000})
    agents.REMINDER.invoke({
        "overdue": True, "amount": 100_000, "balance": 0, "due": DAY, "product": "Click M2",
    })
    assert len(requests) == 2
    for payload in requests:
        assert payload["messages"][0]["content"] == agents.SYSTEM
        assert len(payload["messages"]) == 12
        assert payload["temperature"] == 0.2 and payload["max_tokens"] == 120


def test_schedule_can_first_fall_short_between_installments(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    savings = CashEvent("later", "savings", DAY + timedelta(days=6), 754_045, DAY)
    profile = Profile(DAY, 250_099, 100_000, True, events=(savings,))
    quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 999_997})
    assert quote["reason"] == "schedule"
    assert "6 декабря" in quote["text"]
    assert agents.numbers(quote["text"]) == ["6", "2500", "2499,99", "0,01"]


def test_insufficient_data_only_mentions_known_unconfirmed_obligations(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    events = (
        CashEvent("private", "expense", DAY, 500, DAY + timedelta(days=1), False),
        CashEvent("secret", "debt", DAY, 700, DAY, False),
    )
    profile = Profile(DAY, 20_000, 100_000, True, events=events)
    text = agents.UNDERWRITER.invoke({"profile": profile, "price": 100_000})["text"]
    assert "долг" in text and "подтвержд" in text and "расход" not in text
    assert "secret" not in text and not agents.numbers(text)


def test_refusal_rejects_changed_month_order_or_verdict(monkeypatch):
    for answer in (
        "По прогнозу, к 22 января на взносы нужно 10 000,01 ₽, доступно 10 000 ₽, не хватит 0,01 ₽.",
        "По прогнозу, к 22 декабря на взносы нужно 10 000 ₽, доступно 10 000,01 ₽, не хватит 0,01 ₽.",
        "Покупка одобрена, хотя по прогнозу к 22 декабря на взносы нужно 10 000,01 ₽, доступно 10 000 ₽ и не хватит 0,01 ₽.",
    ):
        fake_gigachat(monkeypatch, [answer])
        quote = agents.UNDERWRITER.invoke({"profile": snapshot(1_004_044), "price": 1_000_001})
        assert quote["mode"] == "template"
        assert quote["text"] == quote["reference"]
        assert "22 декабря" in quote["text"]


def test_balance_refusal_rejects_swapped_labels_with_same_number_order(monkeypatch):
    wrong = "На балансе 2 500 ₽, а для первого платежа нужно 1 234,56 ₽."
    fake_gigachat(monkeypatch, [wrong])
    profile = snapshot(123_456, savings=880_588)
    quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 1_000_000})
    assert (quote["mode"], quote["fallback"]) == ("template", "meaning")
    assert quote["text"] == quote["reference"]


def test_limit_refusal_must_keep_what_exceeds_the_limit(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    profile = snapshot(2_004_044)
    quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 7_499_000})
    # A live GigaChat answer that read the remainder as the user's balance.
    wrong = "У вас осталось 56 242,50 ₽, но это больше, чем ваш лимит в 15 000 ₽."
    assert agents.check_sentence(wrong, quote["reference"], quote["keep"]) == "meaning"


def test_agent_transport_failure_uses_visible_template(monkeypatch):
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "synthetic-sdk-fixture")

    @contextmanager
    def offline(**_):
        raise ConnectError("Test transport unavailable")
        yield

    monkeypatch.setattr(agents, "GigaChat", offline)
    quote = agents.UNDERWRITER.invoke(
        {"profile": snapshot(123_456, overdue=True), "price": 100_000}
    )
    assert quote["decision"]["limit"] == 0
    assert (quote["mode"], quote["fallback"]) == ("template", "error")
    assert plain(quote["text"]) == "Лимит 0 ₽, пока есть просроченный платёж."
    reminder = agents.REMINDER.invoke(
        {
            "overdue": True,
            "amount": 50_000,
            "balance": 0,
            "due": date(2026, 12, 9),
            "product": "Click M2",
        }
    )
    assert reminder["reason"] == "overdue"
    assert (reminder["mode"], reminder["fallback"]) == ("template", "error")
    assert reminder["text"] == reminder["reference"]


def test_synonyms_with_the_same_meaning_are_accepted():
    approved = (
        "Покупка одобрена: первый платёж 3 000 ₽ есть на балансе, а остаток "
        "9 000 ₽ укладывается в лимит 50 000 ₽."
    )
    answer = (
        "Покупка одобрена: первый платёж 3 000 ₽ уже есть на вашем балансе, а оставшаяся "
        "сумма 9 000 ₽ вписывается в лимит 50 000 ₽."
    )
    assert agents.check_sentence(answer, approved, agents.KEEP["approved"]) is None
    upcoming = agents.reminder_sentence(
        "upcoming", 312500, date(2026, 12, 18), "наушники", 900000
    )
    answer = "18 декабря снимем 3 125 ₽ за наушники, убедитесь, что эта сумма есть на вашем балансе."
    assert agents.check_sentence(answer, upcoming, agents.KEEP["upcoming"]) is None
