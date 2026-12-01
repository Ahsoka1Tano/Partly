from contextlib import contextmanager
from types import SimpleNamespace

from httpx import ConnectError

from partly import agents
from partly.risk import Profile, Rules


def test_gigachat_selects_explanations_without_controlling_decision(monkeypatch):
    profile = Profile(income=4_000_000, expenses=3_000_000, balance=123_456)
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "synthetic-sdk-fixture")
    prompts = []

    def chat(prompt):
        prompts.append(prompt)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="2"))]
        )

    @contextmanager
    def sdk(**_):
        yield SimpleNamespace(chat=chat)

    monkeypatch.setattr(agents, "GigaChat", sdk)
    quote = agents.UNDERWRITER.invoke(
        {"profile": profile, "price": 1_000_000, "rules": Rules()}
    )
    reminder = agents.REMINDER.invoke(
        {"overdue": False, "amount": 250_000, "balance": profile.balance}
    )
    assert quote["decision"]["limit"] == 2_000_000
    assert quote["decision"]["reason"] == "balance"
    assert not quote["decision"]["approved"]
    assert quote["text"] == agents.ALTERNATIVES["balance"]
    assert reminder["reason"] == "low_balance"
    assert reminder["text"] == agents.REMINDERS["low_balance"][1]
    assert quote["mode"] == reminder["mode"] == "gigachat"
    assert len(prompts) == 2 and all(
        "123456" not in p and "250000" not in p for p in prompts
    )


def test_agent_transport_failure_uses_visible_template(monkeypatch):
    monkeypatch.setenv("GIGACHAT_CREDENTIALS", "synthetic-sdk-fixture")

    @contextmanager
    def offline(**_):
        raise ConnectError("Test transport unavailable")
        yield

    monkeypatch.setattr(agents, "GigaChat", offline)
    reminder = agents.REMINDER.invoke({"overdue": True, "amount": 50_000, "balance": 0})
    assert reminder["reason"] == "overdue"
    assert reminder["mode"] == "template"
    assert reminder["text"] == agents.REMINDERS["overdue"][0]
