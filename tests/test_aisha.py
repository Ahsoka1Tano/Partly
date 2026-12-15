import asyncio
import os
import runpy
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.types import Update
from fastapi.testclient import TestClient

from partly import telegram
from partly.aisha_bridge import install, mini_button
from partly.database import build_engine
from partly.main import create_app


class Outbox(BaseSession):
    """Capture outgoing Bot API methods for synthetic updates only."""

    def __init__(self):
        super().__init__()
        self.calls = []

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        return True

    async def close(self):
        pass

    async def stream_content(self, *args, **kwargs):
        raise AssertionError("Unexpected network access")
        yield


def test_aisha_launch_paths(monkeypatch):
    base = "https://partly.mooo.com/aisha/"
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "AISharedBudgetBot")
    assert mini_button(base, 42).web_app.url == base
    assert mini_button(base, -123).url == "https://t.me/AISharedBudgetBot?start=budget_n123"
    assert mini_button(base, 42, "n123").web_app.url == base + "?tgWebAppStartParam=n123"


def test_link_expiry_and_chat_ownership(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:offline")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "partly_test_bot")
    url = f"sqlite:///{tmp_path.as_posix()}/links.sqlite3"
    engine = build_engine(url)
    now = 1700000000
    monkeypatch.setattr(telegram, "time", lambda: now)
    with TestClient(create_app(url)) as client:
        def link():
            return parse_qs(urlsplit(client.post("/api/telegram/link").json()["url"]).query)["start"][0]

        client.post("/api/auth/demo").raise_for_status()
        expired = link()
        now += 600
        assert "недействительна" in telegram.bind(engine, expired, 42)
        assert "подключён" in telegram.bind(engine, link(), 42)
        client.cookies.clear()
        client.post("/api/auth/demo").raise_for_status()
        other = link()
        assert "другому профилю" in telegram.bind(engine, other, 42)
        assert "подключён" in telegram.bind(engine, other, 43)
    engine.dispose()


def test_aisha_private_menu_and_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setenv("PARTLY_AISHA_WEB", "https://partly.mooo.com/aisha/")
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:offline")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "partly_test_bot")
    url = f"sqlite:///{tmp_path.as_posix()}/aisha.sqlite3"
    engine = build_engine(url)
    outbox = Outbox()
    bot = Bot("123456:offline", session=outbox)
    if script := os.getenv("TEST_AISHA_SCRIPT"):
        monkeypatch.setenv("DB_PATH", str(tmp_path / "budget.db"))
        monkeypatch.setenv("BOT_TOKEN", "123456:offline")
        legacy = runpy.run_path(script, run_name="aisha_budget")
        legacy["init_db"]()
        legacy["rename_member"](42, 42, "Тест", None)
        dispatcher = legacy["dp"]
    else:
        dispatcher = Dispatcher()

        @dispatcher.message()
        async def original(message):
            if message.text.startswith("Аиша"):
                await message.answer("budget: " + message.text)

        legacy = {"dp": dispatcher, "on_text": original}
    install(legacy, telegram.create_dispatcher(engine))
    delivery_session = Outbox()
    monkeypatch.setattr("partly.telegram.Bot", lambda token: Bot(token, session=delivery_session))

    def send(text, chat=42, callback=None):
        sender = {"id": chat, "first_name": "Test", "is_bot": False}
        message = {
            "message_id": 1, "date": 1700000000, "from": sender, "text": text,
            "chat": {"id": chat, "type": "private" if chat > 0 else "group"},
        }
        data = {"message": message}
        if callback:
            data = {"callback_query": {
                "id": "test", "from": sender, "message": message,
                "chat_instance": "test", "data": callback,
            }}
        update = Update.model_validate({"update_id": 1, **data})
        outbox.calls.clear()
        asyncio.run(dispatcher.feed_update(bot, update))
        return outbox.calls[-1] if outbox.calls else None

    with TestClient(create_app(url)) as client:
        def action(path, body, key=None):
            response = client.post(
                "/api/" + path, json=body, headers={"Idempotency-Key": key or str(uuid4())}
            )
            response.raise_for_status()
            return response.json()

        user = client.post("/api/auth/demo").json()
        client.put("/api/financial-profile", json={
            "income": 0, "monthly_expenses": 100, "obligations_complete": True,
        }).raise_for_status()
        link = client.post("/api/telegram/link").json()["url"]
        start = "/start " + parse_qs(urlsplit(link).query)["start"][0]
        launch = send("/start budget_n123")
        assert launch.reply_markup.inline_keyboard[0][0].web_app.url.endswith("=n123")
        assert send(start, -1) is None
        assert "Подключить Telegram" in send("/balance").text
        assert "подключён" in send(start).text
        invalid = send(start, 43)
        assert "недействительна" in invalid.text
        assert invalid.reply_markup.inline_keyboard[0][0].url.endswith("#settings")
        assert "Подключить Telegram" in send("/balance", 43).text
        if script:
            assert "Тест" in send("Аиша участники").text
        else:
            assert send("/budget").text == "budget: Аиша"
            assert send("Аиша лимит").text == "budget: Аиша лимит"
            assert send("Аиша итоги", -1).text == "budget: Аиша итоги"
        menu = send("/partly")
        assert "Аиша" in menu.text
        assert menu.reply_markup.inline_keyboard[-1][0].url.startswith("https://")
        assert "25 000" in send("Аиша, баланс").text
        assert "Лимит" in send("/limit").text
        assert "нет" in send("/plans").text
        basket = {"product_ids": [1]}
        quote = action("quote", basket)
        assert quote["text"] in send("Аиша решение").text
        key = str(uuid4())
        purchase = action("checkout", {**basket, "method": "bnpl"}, key)
        assert purchase["approved"]
        action("checkout", {**basket, "method": "bnpl"}, key)
        assert "Sonic Studio" in send("/plans").text
        assert "2 122,50" in send("", callback="aisha:payments").text
        assert len(delivery_session.calls) == 1
        action(f"admin/users/{user['id']}/event", {"kind": "drain"})
        key = str(uuid4())
        action("admin/advance", {}, key)
        action("admin/advance", {}, key)
        assert "Просрочен" in send("/payments").text
        assert "просроч" in send("/limit").text
        assert not action("quote", basket)["approved"]
        assert "просроч" in send("/decision").text
        action("wallet/top-up", {"amount": 5_000_000})
        key = str(uuid4())
        for _ in range(2):
            action(f"orders/{purchase['order_id']}/repay", {}, key)
        notices = client.get("/api/overview").json()["notices"]
        assert sorted(n["kind"] for n in notices) == ["completed", "overdue", "upcoming", "upcoming"]
        assert sorted((call.chat_id, call.text) for call in delivery_session.calls) == sorted(
            (42, "Аиша · Partly\n\n" + n["text"]) for n in notices
        )
        assert "нет" in send("/plans").text
        client.delete("/api/telegram/link").raise_for_status()
        assert "Подключить Telegram" in send("", callback="aisha:balance").text
    engine.dispose()
