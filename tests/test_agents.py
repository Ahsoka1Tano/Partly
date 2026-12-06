from contextlib import contextmanager
from datetime import date
from types import SimpleNamespace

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
