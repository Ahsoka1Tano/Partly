import asyncio
import os
import runpy
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.types import Update
from fastapi.testclient import TestClient
from test_aisha import Outbox

from partly import telegram
from partly.aisha_bridge import install
from partly.database import build_engine
from partly.main import create_app

pytestmark = pytest.mark.skipif(not os.getenv("TEST_AISHA_SCRIPT"), reason="requires AI-Shared-Budget")


@pytest.fixture
def linked(tmp_path, monkeypatch):
    script = os.environ["TEST_AISHA_SCRIPT"]
    token = "123456:offline"
    monkeypatch.setenv("PARTLY_AISHA_SCRIPT", script)
    monkeypatch.setenv("PARTLY_AISHA_DB", str(tmp_path / "budget.db"))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "budget.db"))
    monkeypatch.setenv("BOT_TOKEN", token)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "partly_test_bot")
    legacy = runpy.run_path(script, run_name="aisha_budget")
    legacy["init_db"]()
    for chat in [42, -42]:
        legacy["rename_member"](chat, 42, "Тест", None)
    url = f"sqlite:///{tmp_path.as_posix()}/partly.sqlite3"
    engine = build_engine(url)
    bot = Bot(token, session=Outbox())
    install(legacy, telegram.create_dispatcher(engine), engine)

    def send(text, mid, chat=42, callback=None):
        sender = {"id": 42, "first_name": "Test", "is_bot": False}
        msg = {"message_id": mid, "date": 1700000000, "from": sender, "text": text,
               "chat": {"id": chat, "type": "private" if chat > 0 else "group"}}
        data = {"message": msg}
        if callback:
            data = {"callback_query": {"id": str(mid), "from": sender, "message": msg,
                                       "chat_instance": "test", "data": callback}}
        update = Update.model_validate({"update_id": mid, **data})
        asyncio.run(legacy["dp"].feed_update(bot, update))

    with TestClient(create_app(url)) as client:
        client.post("/api/auth/demo").raise_for_status()
        link = client.post("/api/telegram/link").json()["url"]
        send("/start " + parse_qs(urlsplit(link).query)["start"][0], 1)
        yield client, legacy, send
    engine.dispose()


def test_personal_both_directions(linked):
    client, bot, send = linked
    view = lambda: client.get("/api/overview").json()
    initial = view()
    send("Аиша доход 1000", 2, -42)
    assert view()["balance"] == initial["balance"]
    send("Аиша доход 1000", 3)
    send("Аиша доход 1000", 3)
    send("Аиша 250 продукты", 4)
    assert view()["balance"] == 2_575_000
    assert view()["limit"] > initial["limit"]
    assert view()["categories"]["Продукты и супермаркеты"] == 25000
    send("Аиша отмена", 5)
    send("Аиша отмена", 5)
    assert view()["balance"] == 2_600_000
    event = {"label": "Такси", "amount": 34567, "kind": "expense", "status": "recorded",
                 "frequency": "once", "day": view()["today"], "mandatory": False, "category": "Транспорт"}
    headers = {"Idempotency-Key": str(uuid4())}
    for _ in range(2):
        client.post("/api/financial-profile/events", json=event, headers=headers).raise_for_status()
    assert view()["balance"] == 2_565_433
    assert view()["transactions"][0]["kind"] == "expense"
    assert len(bot["fetch_operations"](42)) == 2
    assert bot["fetch_operations"](42)[0]["amount"] == 345.67
    assert len(bot["fetch_operations"](-42)) == 1
    client.delete("/api/telegram/link").raise_for_status()
    send("Аиша доход 300", 6)
    assert view()["balance"] == 2_565_433


def test_confirmations_and_subscriptions(linked):
    client, bot, send = linked
    balance = lambda: client.get("/api/overview").json()["balance"]
    parsed = bot["parse_receipt_answer"]('{"amount":"10,01","category":"Транспорт"}')
    receipt = bot["create_receipt"](42, 42, "Тест", *parsed)
    assert balance() == 2500000
    for mid in (6, 7):
        send("", mid, callback=f"rc:ok:{receipt}")
    assert balance() == 2498999
    csv = f"Дата операции;Сумма операции;Описание\n{datetime.now(ZoneInfo('Asia/Yekaterinburg')).date():%d.%m.%Y};-200,01;Кафе\n"
    rows = bot["read_statement"]("test.csv", csv.encode())
    assert len(rows) == 1
    rows[0]["category"] = "Кафе"
    for mid in (8, 9):
        job = bot["create_import"](42, 42, "Тест", rows)
        send("", mid, callback=f"im:ok:{job}")
    assert balance() == 2478998
    send("Аиша подписка Музыка 120 месяц", 10)
    sub, = client.get("/api/financial-profile").json()["subscriptions"]
    assert sub["amount"] == 12000
    assert balance() == 2478998
    for mid in (11, 12):
        send("", mid, callback=f"sub:pay:{sub['id']}")
    assert balance() == 2466998


def test_import_rollback(linked):
    client, bot, send = linked
    rows = [{"date": datetime.now(ZoneInfo('Asia/Yekaterinburg')).date().isoformat(), "text": "Кафе", "category": "Кафе",
             "kind": "expense", "amount": amount} for amount in (100, 24901)]
    job = bot["create_import"](42, 42, "Тест", rows)
    send("", 14, callback=f"im:ok:{job}")
    assert client.get("/api/overview").json()["balance"] == 2_500_000
    assert not bot["fetch_operations"](42)
    assert bot["get_import"](job)["status"] == "open"


def test_history_reconnect_and_classification(linked):
    client, bot, send = linked
    before = client.get("/api/overview").json()
    send("Аиша 50 продукты", 30)
    tx = client.get("/api/overview").json()["transactions"][0]
    assert tx["kind"] == "expense" and tx["can_classify"]
    for mode in ("true", "true", "false"):
        client.put(f"/api/financial-profile/transactions/{tx['id']}/mandatory?mandatory={mode}").raise_for_status()
        view = client.get("/api/overview").json()
        assert view["balance"] == before["balance"] - 5000
        assert view["transactions"][0]["kind"] == ("living" if mode == "true" else "expense")
    send("Аиша обязательно 50 продукты", 31)
    assert client.get("/api/overview").json()["transactions"][0]["kind"] == "living"
    key = {"Idempotency-Key": str(uuid4())}
    for _ in range(2):
        response = client.post("/api/financial-profile/subscriptions", headers=key,
                               json={"title": "Кино", "amount": 9000, "every": 2, "unit": "week"})
        response.raise_for_status()
    assert len(bot["list_subscriptions"](42, 42)) == 1
    client.delete("/api/financial-profile/subscriptions/" + str(response.json()["id"])).raise_for_status()
    assert not bot["list_subscriptions"](42, 42)


def test_existing_history(tmp_path, monkeypatch):
    script = os.environ["TEST_AISHA_SCRIPT"]
    path = str(tmp_path / "old.db")
    monkeypatch.setenv("PARTLY_AISHA_SCRIPT", script)
    monkeypatch.setenv("PARTLY_AISHA_DB", path)
    monkeypatch.setenv("DB_PATH", path)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:offline")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "partly_test_bot")
    bot = runpy.run_path(script, run_name="aisha_budget")
    bot["init_db"]()
    bot["save_member"](42, 42, "Тест", None)
    url = f"sqlite:///{tmp_path.as_posix()}/history.sqlite3"
    engine = build_engine(url)
    with TestClient(create_app(url)) as client:
        client.post("/api/auth/demo").raise_for_status()
        day = client.get("/api/overview").json()["today"]
        for title in ("Кафе", "Книга"):
            client.post("/api/financial-profile/events", headers={"Idempotency-Key": str(uuid4())},
                        json={"label": title, "amount": 15000, "day": day, "kind": "expense",
                                  "status": "recorded", "frequency": "once"}).raise_for_status()
        for chat, text in [(42, "Кафе"), (42, "Метро"), (-42, "Общий")]:
            bot["save_operation"](chat_id=chat, user_id=42, payer="Тест", chat_title=None,
                counterparty=None, kind="expense", amount=150, category=text, raw_text=text,
                created_at=day + "T12:00:00")
        for _ in range(2):
            link = client.post("/api/telegram/link").json()["url"]
            telegram.bind(engine, parse_qs(urlsplit(link).query)["start"][0], 42)
            assert client.get("/api/overview").json()["balance"] == 2455000
            assert len(bot["fetch_operations"](42)) == 3
            client.delete("/api/telegram/link").raise_for_status()
    engine.dispose()
