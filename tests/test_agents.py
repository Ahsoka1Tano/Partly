from contextlib import contextmanager
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from httpx import ConnectError

from partly import agents
from partly.risk import CashEvent, HistoryDay, Profile, forecast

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
        "В кошельке 20 040,44 ₽, этого хватает на первый взнос 3 247,50 ₽. "
        "Следующие три платежа в сумме составят 9 742,50 ₽ и укладываются в лимит 15 000 ₽. "
        "Первый взнос спишем, когда вы подтвердите покупку."
    )
    assert "21 день" in quote["limit_text"]
    assert "группов" not in quote["limit_text"]


def test_limit_separates_wallet_remaining_payments_and_limit(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    quote = agents.UNDERWRITER.invoke({"profile": snapshot(2_004_044), "price": 7_499_000})
    assert plain(quote["text"]) == (
        "После первого взноса за покупку нужно заплатить ещё 56 242,50 ₽, "
        "это больше доступного лимита 15 000 ₽. В кошельке сейчас 20 040,44 ₽. "
        "Уменьшите сумму заказа и повторите проверку."
    )


def test_future_income_note_uses_actual_forecast_mode_and_known_events(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    tomorrow = DAY + timedelta(days=1)
    income = CashEvent("private", "income", tomorrow, 10_000, DAY)
    profile = snapshot(2_004_044)

    def explanation(p):
        quote = agents.UNDERWRITER.invoke({"profile": p, "price": 7_499_000})
        assert quote["reason"] == "limit"
        return quote["text"]

    group = replace(profile, events=(income,))
    assert "зарплат" in explanation(group) and "истории" in explanation(group).lower()
    assert "после зачисления" in explanation(group)
    assert len(explanation(group)) <= 270
    bonus = replace(group, events=(replace(income, kind="additional"),))
    assert "зарплат" not in explanation(bonus)
    assert "private" not in explanation(group)
    for event in (
        replace(income, known_on=tomorrow), replace(income, settled_on=DAY),
        replace(income, day=DAY), replace(income, day=DAY + timedelta(days=22)),
        replace(income, amount=0),
    ):
        assert "зарплат" not in explanation(replace(profile, events=(event,)))
    rows = tuple(
        HistoryDay(DAY - timedelta(days=i), DAY - timedelta(days=90), 0, 0, 0, 0)
        for i in range(1, 61)
    )
    personal = replace(group, history=rows, calendar_confirmed=True)
    assert forecast(personal).history_mode == "personal"
    assert "зарплат" not in explanation(personal)
    planned = replace(personal, events=(replace(income, confirmed=False),))
    assert "неподтвержд" in explanation(planned).lower()
    assert "истории" not in explanation(planned).lower()


def test_zero_limit_does_not_suggest_a_cheaper_item(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    quote = agents.UNDERWRITER.invoke({"profile": snapshot(4_044), "price": 10_000})
    assert quote["reason"] == "limit" and quote["decision"]["limit"] == 0
    assert "дешевле" not in quote["text"] and "повторите проверку" in quote["text"]


def test_reminder_preserves_product_date_and_who_pays(monkeypatch):
    fake_gigachat(monkeypatch, [
        "1 декабря спишем 500 ₽ за другой товар, оставьте эту сумму на балансе.",
        "1 января спишем 500 ₽ за наушники, оставьте эту сумму на балансе.",
        "1 декабря спишите 500 ₽ за наушники, оставьте эту сумму на балансе.",
    ])
    for _ in range(3):
        notice = agents.REMINDER.invoke({
            "overdue": False, "amount": 50_000, "balance": 100_000,
            "due": DAY, "product": "наушники",
        })
        assert notice["mode"] == "template"
        assert notice["text"] == notice["reference"]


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
    good = "На первый взнос нужно 2 500 ₽, а у вас в кошельке только 1 234,56 ₽."
    requests = fake_gigachat(monkeypatch, [good])
    quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 1_000_000})
    assert quote["decision"]["reason"] == "balance"
    assert quote["decision"]["limit"] == 750_000
    assert not quote["decision"]["approved"]
    assert quote["mode"] == "gigachat" and quote["fallback"] is None
    assert plain(quote["text"]) == good + " Пополните кошелёк на 1 265,44 ₽ и повторите проверку."
    # The model only sees the factual sentence, never the decision rules.
    assert plain(requests[0]["messages"][-1]["content"]) == (
        "Для первого взноса нужно 2 500 ₽, а в кошельке сейчас 1 234,56 ₽."
    )


def test_rejected_rephrasings_fall_back_to_the_template(monkeypatch):
    profile = snapshot(123_456, savings=880_588)
    reference = (
        "Для первого взноса нужно 2 500 ₽, а в кошельке сейчас 1 234,56 ₽. "
        "Пополните кошелёк на 1 265,44 ₽ и повторите проверку."
    )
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
        assert plain(quote["text"]) == reference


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


def test_one_shot_examples_pass_their_own_checks():
    assert agents.EXAMPLES.keys() == agents.KEEP.keys()
    for key, (reference, answer) in agents.EXAMPLES.items():
        assert agents.check_sentence(answer, reference, agents.KEEP[key], reason=key) is None


@pytest.mark.parametrize(
    "reason, profile, price, facts, answer",
    [
        (
            "limit", snapshot(2_004_044), 7_499_000, ["56242,50", "15000"],
            "После первого взноса за покупку нужно доплатить 56 242,50 ₽, что больше вашего лимита 15 000 ₽.",
        ),
        (
            "balance", snapshot(123_456, savings=880_588), 1_000_000, ["2500", "1234,56"],
            "На первый взнос нужно 2 500 ₽, а в кошельке всего 1 234,56 ₽.",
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
    assert pair == agents.EXAMPLES[reason]
    assert agents.check_sentence(pair[1], pair[0], agents.KEEP[reason], reason=reason) is None
    lead, _, guidance = quote["reference"].partition(". ")
    assert messages[-1]["content"] == lead + "."
    assert agents.numbers(lead) == facts
    assert payload["temperature"] == 0.1 and payload["max_tokens"] == 80
    assert guidance
    assert (quote["mode"], quote["text"]) == ("gigachat", answer + " " + guidance)
    assert not any(term in quote["text"].lower() for term in ("q75", "группов", "скоринг"))
    if reason == "budget_deficit":
        assert quote["decision"]["forecast"]["limiting_date"] != "2026-12-03"
        assert "без новой покупки" in quote["limit_text"]


def test_deficit_names_only_costs_in_first_negative_day(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    state = {"profile": snapshot(0), "price": 100_000}
    quote = agents.UNDERWRITER.invoke(state)
    assert plain(quote["text"]).startswith("По прогнозу, к 6 декабря не хватит 1 ₽, чтобы сохранить запас на непредвиденные траты.")

    debt = CashEvent("due", "debt", DAY + timedelta(days=5), 10_000, DAY)
    state["profile"] = Profile(DAY, 10_000, 100_000, True, events=(debt,))
    quote = agents.UNDERWRITER.invoke(state)
    assert "платежи по долгам с учётом запаса на непредвиденные траты" in quote["text"]
    assert "расход" not in quote["text"]


def test_approval_and_overdue_reminder_have_specific_prompts(monkeypatch):
    requests = fake_gigachat(monkeypatch, [
        "У вас в кошельке 20 040,44 ₽, этого достаточно на первый взнос 3 247,50 ₽.",
        "Платёж 1 000 ₽ за Click M2 просрочен с 1 декабря, пополните кошелёк и погасите его в разделе «Платежи».",
    ])
    approved = agents.UNDERWRITER.invoke({"profile": snapshot(2_004_044), "price": 1_299_000})
    reminder = agents.REMINDER.invoke({
        "overdue": True, "amount": 100_000, "balance": 0, "due": DAY, "product": "Click M2",
    })
    assert len(requests) == 2
    assert approved["mode"] == reminder["mode"] == "gigachat"
    assert "подтвердите покупку" in approved["text"]
    for payload, key in zip(requests, ("approved", "overdue_notice"), strict=True):
        assert len(payload["messages"]) == 4
        assert payload["messages"][2]["content"] == agents.EXAMPLES[key][1]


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


@pytest.mark.parametrize("answer", [
    "После первого взноса у вас останется 56 242,50 ₽, это больше лимита 15 000 ₽.",
    "После первого взноса в кошельке останется 56 242,50 ₽, это больше лимита 15 000 ₽.",
    "После первого взноса за покупку нужно заплатить 56 242,50 ₽, это не больше лимита 15 000 ₽.",
    "После первого взноса за покупку нужно заплатить 56 242,50 ₽, это больше лимита 15 000 ₽ из-за группового резерва.",
    "После первого взноса за покупку нужно заплатить 56 242,50 ₽, это больше лимита 15 000 ₽ из-за зарплаты.",
    "После первого взноса за покупку нужно заплатить 56 242,50 ₽, это больше лимита 15 000 ₽, но одобрение гарантировано.",
])
def test_limit_rejects_confusion_and_invented_reasons(monkeypatch, answer):
    fake_gigachat(monkeypatch, [answer])
    quote = agents.UNDERWRITER.invoke({"profile": snapshot(2_004_044), "price": 7_499_000})
    assert quote["mode"] == "template"
    assert quote["text"] == quote["reference"]
    assert "Уменьшите сумму заказа" in quote["text"]


def test_paid_claims_and_unnecessary_top_up_are_rejected(monkeypatch):
    fake_gigachat(monkeypatch, [
        "В кошельке 20 040,44 ₽, этого хватает на первый взнос 3 247,50 ₽, уже списали.",
        "Платёж 1 000 ₽ за Click M2 просрочен с 1 декабря, пополните кошелёк и погасите его в разделе «Платежи».",
    ])
    quote = agents.UNDERWRITER.invoke({"profile": snapshot(2_004_044), "price": 1_299_000})
    assert quote["mode"] == "template" and "списали" not in quote["text"]
    notice = agents.REMINDER.invoke({
        "overdue": True, "amount": 100_000, "balance": 100_000, "due": DAY, "product": "Click M2",
    })
    assert notice["mode"] == "template"
    assert "пополн" not in notice["text"].lower()
    assert "погасите" in notice["text"].lower()


def test_limit_refusal_must_keep_what_exceeds_the_limit(monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    profile = snapshot(2_004_044)
    quote = agents.UNDERWRITER.invoke({"profile": profile, "price": 7_499_000})
    # A live GigaChat answer that read the remainder as the user's balance.
    wrong = "У вас осталось 56 242,50 ₽, но это больше, чем ваш лимит в 15 000 ₽."
    cause = quote["reference"].partition(". ")[0] + "."
    assert agents.check_sentence(wrong, cause, quote["keep"]) == "meaning"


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
    assert plain(quote["text"]).startswith("Лимит 0 ₽, пока есть просроченный платёж.")
    assert "Погасите" in quote["text"] and "«Платежи»" in quote["text"]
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
    approved = "В кошельке 5 000 ₽, этого хватает на первый взнос 3 000 ₽."
    answer = "В вашем кошельке 5 000 ₽, этого достаточно на первый взнос 3 000 ₽."
    assert agents.check_sentence(answer, approved, agents.KEEP["approved"]) is None
    upcoming = agents.reminder_sentence(
        "upcoming", 312500, date(2026, 12, 18), "наушники", 900000
    )
    answer = "18 декабря снимем 3 125 ₽ за наушники, убедитесь, что эта сумма есть на вашем балансе."
    assert agents.check_sentence(answer, upcoming, agents.KEEP["upcoming"]) is None
