from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient

from partly.database import build_engine, transaction
from partly.main import create_app
from partly.models import CashObservation, Clock, Product
from partly.telegram import bind


def action(client, route, payload, key=None):
    return client.post(
        route, json=payload, headers={"Idempotency-Key": key or str(uuid4())}
    )


def test_clear_cart_only_affects_current_user(tmp_path):
    with TestClient(create_app(f"sqlite:///{tmp_path.as_posix()}/cart.sqlite3")) as client:
        assert client.delete("/api/selections/cart").status_code == 401
        client.post("/api/auth/demo").raise_for_status()
        client.put("/api/selections/cart/1?selected=true").raise_for_status()
        first = client.cookies.get("partly_session")
        client.cookies.clear()
        client.post("/api/auth/demo").raise_for_status()
        for item in ["cart/1", "cart/2", "favorite/1"]:
            client.put(f"/api/selections/{item}?selected=true").raise_for_status()
        for _ in range(2):
            client.delete("/api/selections/cart").raise_for_status()
        assert client.get("/api/selections").json() == {"cart": [], "favorite": [1]}
        client.cookies.clear()
        client.cookies.set("partly_session", first)
        assert client.get("/api/selections").json()["cart"] == [1]


def test_demo_starts_with_available_limit(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    url = f"sqlite:///{tmp_path.as_posix()}/demo.sqlite3"
    with TestClient(create_app(url)) as client:
        for start in (date(2026, 12, 1), date(2026, 12, 13), date(2027, 2, 15)):
            set_clock(url, start)
            client.post("/api/auth/demo").raise_for_status()
            overview = client.get("/api/overview").json()
            assert overview["balance"] == 2_500_000
            assert overview["limit"] > 0
            quote = client.post("/api/quote", json={"product_ids": [1]}).json()
            assert quote["limit"] == overview["limit"]
            assert quote["approved"]


def admin_login(admin):
    assert (
        admin.post(
            "/api/auth/login",
            json={
                "email": "admin@partly.test",
                "password": "test-only-admin",
            },
        ).status_code
        == 200
    )


def set_clock(url, day=date(2026, 12, 1)):
    engine = build_engine(url)
    with transaction(engine, write=True) as db:
        db.get(Clock, 1).today = day
    engine.dispose()


def calendar(admin, user_id, *, income=0, expenses=100, complete=True):
    path = f"/api/admin/users/{user_id}/calendar"
    response = admin.put(
        path,
        json={
            "income": income,
            "monthly_expenses": expenses,
            "obligations_complete": complete,
        },
    )
    assert response.status_code == 200
    return path


def test_own_financial_profile_updates_forecast_without_spending_future_income(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/profile.sqlite3"
    app = create_app(url)
    with (
        TestClient(app) as owner,
        TestClient(app) as stranger,
        TestClient(app) as admin,
    ):
        set_clock(url)
        admin_login(admin)
        first = owner.post("/api/auth/demo").json()
        stranger.post("/api/auth/demo")
        route = "/api/financial-profile"
        assert owner.get(route).json()["today"] == "2026-12-01"
        assert (
            owner.put(
                route,
                json={
                    "income": 0,
                    "monthly_expenses": 100,
                    "obligations_complete": True,
                },
            ).status_code
            == 200
        )
        debt = {
            "label": "Внешний долг",
            "kind": "debt",
            "day": "2026-12-04",
            "amount": 400_000,
            "frequency": "weekly",
            "status": "confirmed",
        }
        added = action(owner, route + "/events", debt)
        assert added.status_code == 201
        event = route + "/events/" + str(added.json()["id"])
        assert stranger.put(event, json=debt).status_code == 404
        quote = owner.post("/api/quote", json={"product_ids": [1]}).json()
        assert quote["forecast"]["days"][21]["debts"] == 1_200_000
        assert quote["limit"] == 974_934
        assert owner.put(event, json={**debt, "amount": 500_000}).status_code == 200
        assert (
            owner.get("/api/overview").json()["forecast"]["days"][21]["debts"]
            == 1_500_000
        )
        gift = {
            "label": "Подарок",
            "kind": "additional",
            "day": "2026-12-01",
            "amount": 100_000,
            "frequency": "once",
            "status": "recorded",
        }
        key = str(uuid4())
        received = action(owner, route + "/events", gift, key)
        assert received.status_code == 201
        assert action(owner, route + "/events", gift, key).json() == received.json()
        cash = owner.get("/api/overview").json()
        assert (
            cash["balance"] == 2_600_000
            and cash["forecast"]["days"][0]["additional"] == 0
        )
        assert action(owner, "/api/wallet/top-up", {"amount": 10_000}).status_code == 200
        assert owner.get("/api/overview").json()["months"][0]["income"] == 2_600_000
        assert (
            owner.put(
                route + "/events/" + str(received.json()["id"]), json=gift
            ).status_code
            == 409
        )
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        after = owner.get("/api/overview").json()
        assert after["balance"] == 2_109_960
        assert owner.put(event, json=debt).status_code == 422
        assert owner.put(event, json={**debt, "day": "2026-12-11"}).status_code == 200
        assert owner.get("/api/overview").json()["balance"] == 2_109_960
        assert stranger.get(route).json()["events"] == []
        assert first["id"] != stranger.get("/api/me").json()["id"]


def test_unconfirmed_obligation_requires_review_and_can_be_paid_once(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/obligations.sqlite3"
    app = create_app(url)
    with (
        TestClient(app) as owner,
        TestClient(app) as stranger,
        TestClient(app) as admin,
    ):
        set_clock(url)
        admin_login(admin)
        user = owner.post("/api/auth/demo").json()
        stranger.post("/api/auth/demo")
        calendar(admin, user["id"])
        route = "/api/financial-profile"
        result = action(
            owner,
            route + "/events",
            {
                "label": "Счёт",
                "kind": "expense",
                "day": "2026-12-03",
                "amount": 1_000,
                "frequency": "once",
                "status": "planned",
            },
        )
        assert result.status_code == 201
        pay = route + f"/obligations/{result.json()['id']}/2026-12-03/pay"
        assert (
            owner.get("/api/overview").json()["forecast"]["reason"]
            == "insufficient_data"
        )
        quote = owner.post("/api/quote", json={"product_ids": [1]}).json()
        assert "расход" in quote["text"] and "подтвержд" in quote["text"]
        assert "Счёт" not in quote["text"]
        assert action(owner, pay, {}).status_code == 404
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        assert owner.get(route).json()["pending_obligations"][0]["amount"] == 1_000
        assert action(stranger, pay, {}).status_code == 404
        assert action(owner, pay, {}).json() == {"paid": 1_000}
        assert action(owner, pay, {}).json() == {"paid": 0}
        overview = owner.get("/api/overview").json()
        assert overview["balance"] == 2_498_960
        assert overview["forecast"]["reason"] is None


def test_catalog_adds_new_cards_once_to_an_existing_database(tmp_path):
    url = f"sqlite:///{tmp_path.as_posix()}/catalog.sqlite3"
    engine = build_engine(url)
    with transaction(engine, write=True) as db:
        Product.__table__.create(db.connection())
        db.add(
            Product(
                id=7,
                name="Старый товар",
                category="Электроника",
                price=710_000,
                image=6,
                detail="Существующая карточка",
            )
        )
    engine.dispose()

    for _ in range(2):
        with TestClient(create_app(url)) as client:
            catalog = client.get("/api/products").json()
            assert len(catalog["products"]) == 11
            assert catalog["products"][0]["id"] == 7
            assert "Снаряжение и освещение" in catalog["categories"]
            (lantern,) = client.get("/api/products", params={"q": "фонарь"}).json()[
                "products"
            ]
            assert lantern["name"] == "Шахтёрский фонарь Мории"
            assert lantern["price"] == 340_000
            assert lantern["first"] == 85_000
            assert lantern["card"]["image_url"] == "/products/moria-lantern.webp"
            assert lantern["card"]["stock"] == 18
            assert len(lantern["card"]["specifications"]) == 5

    with TestClient(create_app(url)) as client:
        assert client.post("/api/auth/demo").status_code == 200
        assert (
            action(client, "/api/wallet/top-up", {"amount": 5_000_000}).status_code
            == 200
        )
        order = action(
            client, "/api/checkout", {"product_ids": [lantern["id"]], "method": "bnpl"}
        )
        assert order.json()["approved"]


def test_installment_notifications(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    url = f"sqlite:///{tmp_path.as_posix()}/notices.sqlite3"
    app = create_app(url)
    with TestClient(app) as client, TestClient(app) as other:
        set_clock(url)
        client.post("/api/auth/demo").raise_for_status()
        read_path = "/api/notices/read"
        assert other.post(read_path, params={"through": 1}).status_code == 401
        other.post("/api/auth/demo").raise_for_status()

        def overview():
            return client.get("/api/overview").json()

        basket = {"product_ids": [1], "method": "bnpl"}
        action(client, "/api/checkout", basket).raise_for_status()
        for index in range(1, 4):
            data = overview()
            notices = data["notices"]
            assert len(notices) == index
            assert notices[0]["kind"] == "upcoming"
            assert notices[0]["payment_id"] == data["payments"][index]["id"]
            action(client, "/api/admin/advance", {}).raise_for_status()
        notices = overview()["notices"]
        assert len(notices) == 5
        assert notices[1]["kind"] == "delivery_ready"
        assert notices[0]["kind"] == "completed"
        assert "Sonic Studio" in notices[0]["text"]
        assert "полностью оплачена" in notices[0]["text"]
        other.post(read_path, params={"through": notices[0]["id"]}).raise_for_status()
        assert not any(n["read"] for n in overview()["notices"])
        for _ in range(2):
            client.post(read_path, params={"through": notices[1]["id"]}).raise_for_status()
        assert [n["read"] for n in overview()["notices"]] == [False, True, True, True, True]
        action(client, "/api/admin/rewind", {"today": "2026-12-22"}).raise_for_status()
        assert len(overview()["notices"]) == 3
        payment = overview()["next_payment"]
        for path in (f"/api/payments/{payment['id']}", f"/api/orders/{payment['order_id']}/repay"):
            action(client, path, {}).raise_for_status()
        assert [n["kind"] for n in overview()["notices"]].count("completed") == 1


def test_demo_checkout_creates_schedule_and_debits_only_once(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/partly.sqlite3"
    app = create_app(url)
    with TestClient(app) as client, TestClient(app) as admin:
        set_clock(url)
        admin_login(admin)
        account = client.post("/api/auth/demo").json()
        calendar(admin, account["id"])
        catalog = client.get("/api/products").json()
        assert len(catalog["products"]) == 42
        assert len(catalog["categories"]) == 18
        product = catalog["products"][0]
        basket = {"product_ids": [product["id"]]}
        quote = client.post("/api/quote", json=basket).json()
        assert quote["approved"]
        assert quote["limit"] == 1_874_934
        assert quote["forecast"]["version"] == "1.3"
        assert quote["mode"] == "template"
        assert quote["amounts"] == [212250, 212250, 212250, 212250]
        assert "В кошельке 25 000 ₽" in quote["text"].replace("\xa0", " ")
        assert "подтвердите покупку" in quote["text"]
        key = str(uuid4())

        def purchase(_):
            return action(
                client, "/api/checkout", {**basket, "method": "bnpl"}, key
            ).json()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(purchase, range(2)))
        assert results[0] == results[1]
        assert results[0]["approved"]
        overview = client.get("/api/overview").json()
        assert overview["balance"] == 2_287_750
        assert overview["debt"] == 636_750
        assert overview["limit"] == 1_238_184
        assert quote["dates"] == [p["due"] for p in overview["payments"]]
        basket = {
            "product_ids": [
                product["id"],
                next(
                    item["id"]
                    for item in catalog["products"]
                    if item["name"] == "Sonic Studio Max"
                ),
            ]
        }
        quote = client.post("/api/quote", json=basket).json()
        assert (quote["approved"], quote["limit"], quote["reason"]) == (
            False,
            1_238_184,
            "limit",
        )
        rejection = action(client, "/api/checkout", {**basket, "method": "bnpl"}).json()
        assert not rejection["approved"]
        assert rejection["decision"]["limit"] == quote["limit"]
        assert rejection["decision"]["text"] == quote["text"]
        assert "за покупку нужно заплатить" in quote["text"]
        assert "Уменьшите сумму заказа" in quote["text"]
        assert len(overview["orders"]) == 1
        assert [p["status"] for p in overview["payments"]] == ["paid"] + [
            "upcoming"
        ] * 3
        assert (
            sum(entry["amount"] for entry in overview["transactions"])
            == overview["balance"]
        )


def test_savings_can_cover_limit_but_not_first_wallet_payment(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/wallet-shortfall.sqlite3"
    app = create_app(url)
    with TestClient(app) as user, TestClient(app) as admin:
        set_clock(url)
        admin_login(admin)
        account = user.post("/api/auth/demo").json()
        path = calendar(admin, account["id"])
        action(admin, path.replace("/calendar", "/event"), {"kind": "drain"}).raise_for_status()
        admin.post(path + "/entries", json={
            "key": "savings", "kind": "savings", "day": "2026-12-01",
            "amount": 1_000_000, "confirmed": True,
        }).raise_for_status()
        basket = {"product_ids": [1]}
        quote = user.post("/api/quote", json=basket).json()
        assert quote["reason"] == "balance" and quote["limit"] >= 636_750
        assert "в кошельке сейчас 0 ₽" in quote["text"].replace("\xa0", " ")
        assert "Пополните кошелёк на 2 122,50 ₽" in quote["text"].replace("\xa0", " ")
        result = action(user, "/api/checkout", {**basket, "method": "bnpl"}).json()
        assert not result["approved"] and result["decision"]["text"] == quote["text"]
        assert user.get("/api/overview").json()["balance"] == 0


def test_simulation_recovers_from_overdue_and_preserves_audit(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/simulation.sqlite3"
    app = create_app(url)
    with TestClient(app) as user, TestClient(app) as admin:
        set_clock(url)
        assert (
            admin.post(
                "/api/auth/login",
                json={
                    "email": "admin@partly.test",
                    "password": "test-only-admin",
                },
            ).status_code
            == 200
        )
        account = user.post("/api/auth/demo").json()
        calendar(admin, account["id"])
        # The panel is open to every user, but shows only their own profile.
        assert [row["id"] for row in user.get("/api/admin").json()["users"]] == [
            account["id"]
        ]
        assert (
            user.post(
                "/api/auth/register",
                json={
                    "email": "admin@partly.test",
                    "password": "cannot-create-admin",
                    "name": "Fake",
                },
            ).status_code
            == 422
        )
        basket = {"product_ids": [1], "method": "bnpl"}
        assert action(user, "/api/checkout", basket).json()["approved"]
        event = f"/api/admin/users/{account['id']}/event"
        assert action(admin, event, {"kind": "drain"}).json()["balance"] == 0
        starting_day = date.fromisoformat(user.get("/api/overview").json()["today"])
        key = str(uuid4())
        first_week = action(admin, "/api/admin/advance", {}, key).json()
        assert first_week == action(admin, "/api/admin/advance", {}, key).json()
        assert date.fromisoformat(first_week["today"]) - starting_day == timedelta(
            days=7
        )
        assert action(admin, event, {"kind": "drain"}, key).status_code == 409
        current = user.get("/api/overview").json()
        late = next(p for p in current["payments"] if p["status"] == "overdue")
        admin_dashboard = admin.get("/api/admin").json()
        assert admin_dashboard["active_orders"][0]["debt"] == 636_750
        assert admin_dashboard["overdue_payments"][0]["id"] == late["id"]
        repay = f"/api/orders/{late['order_id']}/repay"
        assert action(user, repay, {}).status_code == 409
        notice = next(n for n in current["notices"] if n["payment_id"] == late["id"])
        assert notice["kind"] == "overdue" and notice["mode"] == "template"
        assert current["limit"] == 0
        rejected = action(user, "/api/checkout", basket).json()["decision"]
        assert rejected["reason"] == "overdue"
        quote = user.post("/api/quote", json={"product_ids": [1]}).json()
        assert quote["text"] == rejected["text"]
        assert "2 122,50 ₽" in quote["text"].replace("\xa0", " ")
        assert "8 декабря" in quote["text"]
        assert "погасите просрочку в разделе «Платежи»" in quote["text"]
        assert action(admin, "/api/payments/" + str(late["id"]), {}).status_code == 404
        assert admin.post(f"/api/notices/{notice['id']}/read").status_code == 404
        assert user.post(f"/api/notices/{notice['id']}/read").json()["read"]
        updated = user.get("/api/overview").json()["notices"]
        assert next(n for n in updated if n["id"] == notice["id"])["read"]
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        quote = user.post("/api/quote", json={"product_ids": [1]}).json()
        assert "всего 3" in quote["text"]
        assert "6 367,50 ₽" in quote["text"].replace("\xa0", " ")
        assert "8 декабря" in quote["text"]
        assert (
            action(user, "/api/wallet/top-up", {"amount": 1_000_000}).status_code == 200
        )
        for _ in range(2):
            assert (
                action(user, f"/api/payments/{late['id']}", {}).json()["status"]
                == "paid"
            )
        key = str(uuid4())
        repayment = action(user, repay, {}, key).json()
        assert repayment == {"paid": 424_500, "balance": 363_250}
        assert action(user, repay, {}, key).json() == repayment
        assert action(user, repay, {}).json()["paid"] == 0
        current = user.get("/api/overview").json()
        assert current["balance"] == 363_250
        assert current["debt"] == 0
        assert sum(n["kind"] == "completed" for n in current["notices"]) == 1
        assert current["limit"] == 272_313
        assert not current["profile"]["overdue"]
        assert current["forecast"]["reserved_expenses"] == 80
        assert current["payments"][1]["failed_on"] == "2026-12-08"
        assert (
            len([r for r in current["transactions"] if r["kind"] == "installment"]) == 4
        )
        assert admin.get("/api/admin").json()["evaluation"] == {
            "correct": 50,
            "explained": 50,
            "total": 50,
        }
        assert action(admin, event, {"kind": "reset"}).json()["balance"] == 2_500_000
        assert not user.get("/api/overview").json()["orders"]


def test_successful_autopay_and_wallet_order_persist(tmp_path, monkeypatch):
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    db_url = f"sqlite:///{tmp_path.as_posix()}/accounts.sqlite3"
    credentials = {"email": "example@example.test", "password": "private-demo-pass"}
    with (
        TestClient(create_app(db_url)) as client,
        TestClient(create_app(db_url)) as admin,
    ):
        set_clock(db_url)
        admin_login(admin)
        assert client.get("/api/me").status_code == 401
        assert (
            client.post(
                "/api/auth/register", json={**credentials, "name": "Анна"}
            ).status_code
            == 201
        )
        assert client.get("/api/overview").json()["balance"] == 0
        assert action(client, "/api/wallet/top-up", {"amount": -50}).status_code == 422
        assert (
            action(client, "/api/wallet/top-up", {"amount": 1_000_000}).status_code
            == 200
        )
        assert client.put("/api/selections/cart/1?selected=true").status_code == 200
        assert client.put("/api/selections/favorite/1?selected=true").status_code == 200
        assert action(
            client, "/api/checkout", {"product_ids": [1], "method": "wallet"}
        ).json()["approved"]
        assert client.get("/api/selections").json() == {"cart": [], "favorite": [1]}
        token = client.cookies.get("partly_session")
        account = client.post("/api/auth/demo").json()
        calendar(admin, account["id"])
        assert action(
            client, "/api/checkout", {"product_ids": [1], "method": "bnpl"}
        ).json()["approved"]
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        current = client.get("/api/overview").json()
        assert current["balance"] == 2_075_460
        assert current["payments"][1]["status"] == "paid"
    with TestClient(create_app(db_url)) as client:
        client.cookies.set("partly_session", token)
        assert client.get("/api/me").status_code == 401
        client.cookies.clear()
        assert client.post("/api/auth/login", json=credentials).status_code == 200
        persisted = client.get("/api/overview").json()
        assert len(persisted["orders"]) == 1
        assert persisted["orders"][0]["paid"] == 849_000
        assert client.post("/api/auth/logout").status_code == 204
        assert client.get("/api/me").status_code == 401


def test_telegram_link_is_single_use_and_can_be_disconnected(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token-without-network")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "partly_test_bot")
    url = f"sqlite:///{tmp_path.as_posix()}/telegram.sqlite3"
    engine = build_engine(url)
    with TestClient(create_app(url)) as client:
        assert client.post("/api/telegram/link").status_code == 401
        client.post("/api/auth/demo")
        link = client.post("/api/telegram/link").json()["url"]
        (code,) = parse_qs(urlsplit(link).query)["start"]
        assert "Partly подключён" in bind(engine, code, 42)
        assert "недействительна" in bind(engine, code, 43)
        assert client.get("/api/me").json()["telegram_linked"]
        assert client.delete("/api/telegram/link").status_code == 200
        assert not client.get("/api/me").json()["telegram_linked"]
    engine.dispose()


def test_calendar_executes_income_expenses_and_debts_before_bnpl(tmp_path, monkeypatch):
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/cashflow.sqlite3"
    app = create_app(url)
    with TestClient(app) as user, TestClient(app) as admin:
        set_clock(url)
        admin_login(admin)
        account = user.post("/api/auth/demo").json()
        path = calendar(admin, account["id"])
        basket = {"product_ids": [1], "method": "bnpl"}
        assert action(user, "/api/checkout", basket).json()["approved"]
        assert (
            action(
                admin, path.replace("/calendar", "/event"), {"kind": "drain"}
            ).json()["balance"]
            == 0
        )
        events = [
            {
                "key": "gift",
                "kind": "additional",
                "day": "2026-12-08",
                "amount": 412_290,
            },
            {"key": "bill", "kind": "expense", "day": "2026-12-04", "amount": 100_000},
            {"key": "loan", "kind": "debt", "day": "2026-12-08", "amount": 100_000},
            {"key": "savings", "kind": "savings", "day": "2026-12-09", "amount": 100},
        ]
        for event in events:
            payload = {**event, "confirmed": True}
            assert user.post(path + "/entries", json=payload).status_code == 403
            assert admin.post(path + "/entries", json=payload).status_code == 201
            assert admin.post(path + "/entries", json=payload).status_code == 409
        before = user.get("/api/overview").json()["forecast"]
        assert before["days"][7]["additional"] == 0  # Group fallback.
        assert before["days"][7]["debts"] == 312_250
        assert before["days"][8]["savings"] == 100
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        current = user.get("/api/overview").json()
        assert current["payments"][1]["status"] == "paid"
        assert current["balance"] == 0
        assert [row["kind"] for row in current["transactions"][:5]] == [
            "installment",
            "external_debt",
            "living",
            "living",
            "income",
        ]
        assert current["forecast"]["days"][0]["additional"] == 0
        assert current["forecast"]["reserved_expenses"] == 0
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        current = user.get("/api/overview").json()
        assert current["forecast"]["days"][0]["savings"] == 0
        assert current["balance"] == 80
        late = next(n for n in current["notices"] if n["kind"] == "overdue")
        product = user.get("/api/products").json()["products"][0]["name"]
        assert product in late["text"] and "2\u00a0122,50\u00a0₽" in late["text"]


def test_rewind_restores_financial_state_and_allows_replay(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    url = f"sqlite:///{tmp_path.as_posix()}/rewind.sqlite3"
    app = create_app(url)
    with TestClient(app) as buyer, TestClient(app) as late_buyer, TestClient(app) as guest:
        set_clock(url)
        buyer.post("/api/auth/demo")
        late_account = late_buyer.post("/api/auth/demo").json()
        for client in (buyer, late_buyer):
            assert client.put("/api/financial-profile", json={
                "income": 0, "monthly_expenses": 100, "obligations_complete": True,
            }).status_code == 200
            assert action(client, "/api/checkout", {
                "product_ids": [1], "method": "bnpl",
            }).json()["approved"]
        assert action(late_buyer, f"/api/admin/users/{late_account['id']}/event", {
            "kind": "drain",
        }).status_code == 200
        assert action(buyer, "/api/financial-profile/events", {
            "label": "Плановый платёж", "kind": "debt", "day": "2026-12-05",
            "amount": 10_000, "frequency": "weekly", "status": "confirmed",
        }).status_code == 201
        before = buyer.get("/api/overview").json()
        late_before = late_buyer.get("/api/overview").json()
        profile_before = buyer.get("/api/financial-profile").json()
        rewind_path = "/api/admin/rewind"
        start = {"today": "2026-12-01"}
        first_week = {"today": "2026-12-08"}
        second_week = {"today": "2026-12-15"}
        assert action(guest, rewind_path, start).status_code == 401
        assert action(buyer, rewind_path, start).status_code == 409

        assert action(buyer, "/api/admin/advance", {}).json() == first_week
        advanced = buyer.get("/api/overview").json()
        late_advanced = late_buyer.get("/api/overview").json()
        assert advanced["payments"][1]["status"] == "paid"
        assert any(row["kind"] == "external_debt" for row in advanced["transactions"])
        assert late_advanced["payments"][1]["status"] == "overdue"
        assert any(row["kind"] == "overdue" for row in late_advanced["notices"])
        assert buyer.get("/api/admin").json()["rewind_unavailable"] is None
        assert action(buyer, "/api/admin/advance", {}).json() == second_week

        assert action(buyer, rewind_path, first_week).status_code == 409
        assert action(buyer, rewind_path, second_week).json() == first_week
        assert buyer.get("/api/overview").json() == advanced
        key = str(uuid4())
        assert action(buyer, rewind_path, first_week, key).json() == start
        assert action(buyer, rewind_path, first_week, key).json() == start
        assert buyer.get("/api/overview").json() == before
        assert late_buyer.get("/api/overview").json() == late_before
        assert buyer.get("/api/financial-profile").json() == profile_before
        assert buyer.get("/api/admin").json()["rewind_unavailable"]

        assert action(buyer, "/api/admin/advance", {}).json() == first_week
        replay = buyer.get("/api/overview").json()
        assert replay["balance"] == advanced["balance"]
        assert replay["payments"] == advanced["payments"]
        assert replay["transactions"] == advanced["transactions"]


def test_rewind_preserves_financial_changes_after_advancing(tmp_path):
    url = f"sqlite:///{tmp_path.as_posix()}/rewind-conflict.sqlite3"
    with TestClient(create_app(url)) as user:
        set_clock(url)
        user.post("/api/auth/demo")
        week = action(user, "/api/admin/advance", {}).json()
        assert action(user, "/api/wallet/top-up", {"amount": 100_000}).status_code == 200
        before = user.get("/api/overview").json()
        response = action(user, "/api/admin/rewind", week)
        assert response.status_code == 409
        assert response.json()["detail"] == user.get("/api/admin").json()["rewind_unavailable"]
        assert user.get("/api/overview").json() == before


def test_concurrent_distinct_checkouts_share_one_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/concurrency.sqlite3"
    app = create_app(url)
    with TestClient(app) as user, TestClient(app) as admin:
        set_clock(url)
        admin_login(admin)
        account = user.post("/api/auth/demo").json()
        calendar(admin, account["id"])
        products = user.get("/api/products").json()["products"]
        product = next(item for item in products if item["name"] == "Sonic Studio Max")
        payload = {"product_ids": [product["id"]], "method": "bnpl"}
        assert user.post(
            "/api/quote", json={"product_ids": payload["product_ids"]}
        ).json()["approved"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(
                pool.map(
                    lambda key: action(user, "/api/checkout", payload, key).json(),
                    (str(uuid4()), str(uuid4())),
                )
            )
        assert sorted(item["approved"] for item in outcomes) == [False, True]
        assert len(user.get("/api/overview").json()["orders"]) == 1


def test_personal_forecast_reacts_to_loss_of_known_income_and_unknown_expenses(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    url = f"sqlite:///{tmp_path.as_posix()}/personal.sqlite3"
    app = create_app(url)
    with TestClient(app) as user, TestClient(app) as admin:
        set_clock(url)
        admin_login(admin)
        account = user.post("/api/auth/demo").json()
        calendar(admin, account["id"], income=600_000)
        for _ in range(8):
            assert action(admin, "/api/admin/advance", {}).status_code == 200
        assert user.get("/api/overview").json()["forecast"]["history_mode"] == "group"
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        prior = user.get("/api/overview").json()["forecast"]
        assert prior["history_mode"] == "personal"
        assert prior["days"][-1]["income"] == 600_000
        calendar(admin, account["id"], income=0)
        changed = user.get("/api/overview").json()["forecast"]
        assert changed["history_mode"] == "personal"
        assert changed["days"][-1]["income"] == 0 and changed["limit"] < prior["limit"]
        expense = {
            "key": "surprise",
            "kind": "expense",
            "day": changed["snapshot_date"],
            "amount": 1_000_000,
            "confirmed": True,
        }
        path = f"/api/admin/users/{account['id']}/calendar/entries"
        assert admin.post(path, json={**expense, "bad": True}).status_code == 422
        assert admin.post(path, json=expense).status_code == 201
        revised = user.get("/api/overview").json()["forecast"]
        assert revised["reserved_expenses"] == 1_000_000
        assert revised["days"][0]["reserve"] == 0
        engine = build_engine(url)
        with transaction(engine) as db:
            row = db.get(
                CashObservation, (account["id"], date.fromisoformat(expense["day"]))
            )
            assert row.actual_expense == row.plan_expense + 1_000_000
        engine.dispose()
        calendar(admin, account["id"], income=None, expenses=None)
        result = user.post("/api/quote", json={"product_ids": [1]}).json()
        assert not result["approved"]
        assert result["reason"] == "insufficient_data"


def test_users_rate_explanations_and_admin_sees_the_summary(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    app = create_app(f"sqlite:///{tmp_path.as_posix()}/ratings.sqlite3")
    with TestClient(app) as user, TestClient(app) as other, TestClient(app) as admin:
        admin.post(
            "/api/auth/login",
            json={"email": "admin@partly.test", "password": "test-only-admin"},
        )
        account = user.post("/api/auth/demo").json()
        other.post("/api/auth/demo")
        quote = user.post("/api/quote", json={"product_ids": [1]}).json()
        assert quote["forecast"]["version"] == "1.3"
        assert quote["limit_text"]
        route = f"/api/quotes/{quote['id']}/rating"
        assert other.post(route, json={"score": 5}).status_code == 404
        assert user.post(route, json={"score": 6}).status_code == 422
        assert user.post(route, json={"score": 3}).json() == {"score": 3}
        assert user.post(route, json={"score": 4}).json() == {"score": 4}
        dashboard = admin.get("/api/admin").json()
        assert dashboard["ratings"] == {
            "count": 1,
            "average": 4.0,
            "distribution": [0, 0, 0, 1, 0],
        }
        assert dashboard["agents"]["sources"]["template"] >= 1
        event = f"/api/admin/users/{account['id']}/event"
        assert action(admin, event, {"kind": "reset"}).status_code == 200
        assert admin.get("/api/admin").json()["ratings"]["count"] == 0


def test_every_user_opens_the_panel_but_only_sees_and_changes_their_own_data(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    app = create_app(f"sqlite:///{tmp_path.as_posix()}/panel.sqlite3")
    with TestClient(app) as guest, TestClient(app) as first, TestClient(app) as second:
        assert guest.get("/api/admin").status_code == 401
        assert action(guest, "/api/admin/advance", {}).status_code == 401
        mine = first.post("/api/auth/demo").json()
        other = second.post(
            "/api/auth/register",
            json={
                "name": "Тест",
                "email": "tester@example.com",
                "password": "test-only-pass",
            },
        ).json()
        assert (
            action(
                second, f"/api/admin/users/{mine['id']}/event", {"kind": "drain"}
            ).status_code
            == 404
        )
        own = f"/api/admin/users/{other['id']}/event"
        assert action(second, own, {"kind": "drain"}).json()["balance"] == 0
        assert action(second, own, {"kind": "reset"}).status_code == 404
        assert (
            action(
                first, f"/api/admin/users/{mine['id']}/event", {"kind": "drain"}
            ).status_code
            == 200
        )
        panel = first.get("/api/admin").json()
        assert [row["id"] for row in panel["users"]] == [mine["id"]]
        assert all(row["user_id"] == mine["id"] for row in panel["ledger"])
        assert "tester@example.com" not in str(panel)
        assert action(first, "/api/admin/advance", {}).status_code == 200


def test_expense_identity_and_restart(tmp_path):
    url = f"sqlite:///{tmp_path.as_posix()}/expenses.db"
    route = "/api/financial-profile/events"
    with TestClient(create_app(url)) as client:
        set_clock(url)
        client.post("/api/auth/demo").raise_for_status()
        session = client.cookies.get("partly_session")
        expense = {"kind": "expense", "label": "Кафе", "amount": 12345, "category": "Еда",
                       "mandatory": False, "frequency": "once", "status": "recorded", "day": "2026-12-01"}
        key = str(uuid4())
        first = action(client, route, expense, key)
        first.raise_for_status()
        assert action(client, route, expense, key).json() == first.json()
        action(client, route, {**expense, "amount": 200}).raise_for_status()
        action(client, route, {**expense, "label": "Обед"}).raise_for_status()
        plan = {**expense, "status": "confirmed", "day": "2027-12-31", "frequency": "monthly"}
        action(client, route, plan).raise_for_status()
    with TestClient(create_app(url)) as client:
        client.cookies.set("partly_session", session)
        data = client.get("/api/overview").json()
        assert data["balance"] == 2_475_110
        assert data["categories"]["Еда"] == 24890
        assert [t["label"] for t in data["transactions"][:3]] == ["Обед", "Кафе", "Кафе"]
        assert data["transactions"][2]["event_id"] == first.json()["id"]
        events = client.get("/api/financial-profile").json()["events"]
        assert len(events) == 4
        assert plan.items() <= events[-1].items()


def test_optional_budget_and_rewind(tmp_path):
    url = f"sqlite:///{tmp_path.as_posix()}/optional.db"
    with TestClient(create_app(url)) as client:
        set_clock(url)
        client.post("/api/auth/demo").raise_for_status()
        before = client.get("/api/overview").json()
        expense = {"kind": "expense", "label": "Кино", "amount": 50000, "category": "Досуг",
                       "mandatory": False, "frequency": "weekly", "status": "confirmed", "day": "2026-12-03"}
        action(client, "/api/financial-profile/events", expense).raise_for_status()
        assert client.get("/api/overview").json()["forecast"] == before["forecast"]
        week = action(client, "/api/admin/advance", {}).json()
        data = client.get("/api/overview").json()
        assert data["categories"]["Досуг"] == 50000
        assert data["balance"] == 2_500_000 - 600_000 + 3_000_000 - 50_000
        action(client, "/api/admin/rewind", week).raise_for_status()
        assert client.get("/api/overview").json() == before


def test_delivery_lifecycle(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    url = f"sqlite:///{tmp_path.as_posix()}/delivery.db"
    app = create_app(url)
    with TestClient(app) as client, TestClient(app) as other:
        set_clock(url)
        client.post("/api/auth/demo").raise_for_status()
        other.post("/api/auth/demo").raise_for_status()
        session = client.cookies.get("partly_session")
        for method in ("bnpl", "wallet"):
            basket = {"method": method, "product_ids": [1]}
            assert action(client, "/api/checkout", basket).json()["approved"]
        def overview():
            return client.get("/api/overview").json()

        orders = overview()["orders"]
        assert len(orders) == 2
        path = f"/api/orders/{orders[0]['id']}/receive"
        assert client.post(path).status_code == 409
        for status in ("placed", "packing", "in_transit"):
            assert all(o["delivery_status"] == status for o in overview()["orders"])
            week = action(client, "/api/admin/advance", {}).json()
        assert other.post(path).status_code == 404
        before = overview()
        assert all(o["delivery_status"] == "ready" for o in before["orders"])
        assert sum(n["kind"] == "delivery_ready" for n in before["notices"]) == 2
        for _ in range(2):
            assert client.post(path).json()["delivery_status"] == "received"
        after = overview()
        assert after["orders"][0]["completed"]
        for field in ("balance", "limit", "payments", "debt", "transactions"):
            assert after[field] == before[field]
    with TestClient(create_app(url)) as client:
        client.cookies.set("partly_session", session)
        assert overview()["orders"][0]["completed"]
        action(client, "/api/admin/rewind", week).raise_for_status()
        assert overview()["orders"][0]["delivery_status"] == "in_transit"
        assert not any(n["kind"] == "delivery_ready" for n in overview()["notices"])
        action(client, "/api/admin/advance", {}).raise_for_status()
        assert sum(n["kind"] == "delivery_ready" for n in overview()["notices"]) == 2


def test_upgrade_existing_database(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    url = f"sqlite:///{tmp_path.as_posix()}/legacy.db"
    with TestClient(create_app(url)) as client:
        set_clock(url)
        client.post("/api/auth/demo").raise_for_status()
        session = client.cookies.get("partly_session")
        action(client, "/api/checkout", {"product_ids": [1], "method": "bnpl"}).raise_for_status()
        old = client.get("/api/overview").json()
        plan = {"label": "Проезд", "amount": 11000, "day": "2027-01-03",
                "kind": "expense", "status": "confirmed", "frequency": "once"}
        action(client, "/api/financial-profile/events", plan).raise_for_status()
    engine = build_engine(url)
    with transaction(engine, write=True) as db:
        sql = db.connection().exec_driver_sql
        sql("ALTER TABLE notices RENAME TO source_notices")
        sql("""CREATE TABLE notices (
            id INTEGER PRIMARY KEY AUTOINCREMENT, installment_id INTEGER NOT NULL REFERENCES installments(id),
            user_id INTEGER NOT NULL REFERENCES users(id), day DATE NOT NULL, kind VARCHAR NOT NULL,
            text VARCHAR NOT NULL, mode VARCHAR NOT NULL, read BOOLEAN NOT NULL,
            telegram_attempted BOOLEAN NOT NULL, UNIQUE(installment_id, kind))""")
        sql("""INSERT INTO notices SELECT id, installment_id, user_id, day, kind, text, mode,
               read, telegram_attempted FROM source_notices""")
        sql("DROP TABLE source_notices")
        sql("CREATE INDEX ix_notices_user_id ON notices(user_id)")
        sql("ALTER TABLE profile_events DROP COLUMN mandatory")
        sql("ALTER TABLE profile_events DROP COLUMN category")
        sql("ALTER TABLE ledger DROP COLUMN event_data")
        sql("ALTER TABLE calendar_entries DROP COLUMN event_data")
        sql("ALTER TABLE orders DROP COLUMN received_on")
    engine.dispose()
    for _ in range(2):
        with TestClient(create_app(url)) as client:
            client.cookies.set("partly_session", session)
            assert client.get("/api/overview").json() == old
            event = client.get("/api/financial-profile").json()["events"][0]
            assert plan.items() <= event.items()
            assert event["mandatory"] is True


def test_upgrade_aisha_posting_details(tmp_path):
    url = f"sqlite:///{tmp_path.as_posix()}/aisha-legacy.db"
    with TestClient(create_app(url)) as client:
        client.post("/api/auth/demo").raise_for_status()
        session = client.cookies.get("partly_session")
        before = client.get("/api/overview").json()
        for label in ("Метро", "Театр"):
            action(client, "/api/financial-profile/events", {
                "kind": "expense", "day": before["today"], "amount": 5000,
                "label": label, "frequency": "once", "status": "recorded", "mandatory": False,
            }).raise_for_status()
    engine = build_engine(url)
    with transaction(engine, write=True) as db:
        sql = db.connection().exec_driver_sql
        sql("ALTER TABLE posting_details DROP COLUMN exported")
        sql("CREATE TABLE event_categories (event_id INTEGER PRIMARY KEY, category VARCHAR NOT NULL)")
        sql("INSERT INTO event_categories SELECT id, 'Транспорт' FROM profile_events WHERE label='Метро'")
        sql("UPDATE posting_details SET category='Досуг', operation_id=42 WHERE label='Театр'")
        sql("UPDATE profile_events SET kind='optional', mandatory=1")
        sql("UPDATE ledger SET event_data=NULL")
    for _ in range(2):
        with TestClient(create_app(url)) as client:
            client.cookies.set("partly_session", session)
            assert client.get("/api/overview").json()["balance"] == before["balance"] - 10000
            events = client.get("/api/financial-profile").json()["events"]
            assert {e["label"]: e["category"] for e in events} == {"Метро": "Транспорт", "Театр": "Досуг"}
            assert all(e["kind"] == "expense" and not e["mandatory"] for e in events)
        with transaction(engine) as db:
            assert db.connection().exec_driver_sql(
                "SELECT exported FROM posting_details WHERE operation_id=42"
            ).scalar_one() == 0
    engine.dispose()


def test_due_expense_and_future_plan_are_counted_once(tmp_path):
    url = f"sqlite:///{tmp_path.as_posix()}/due.db"
    with TestClient(create_app(url)) as client:
        set_clock(url)
        client.post("/api/auth/demo").raise_for_status()
        route = "/api/financial-profile/events"
        expense = {"label": "Проезд", "amount": 11000, "day": "2026-12-01",
                   "kind": "expense", "status": "confirmed", "frequency": "once"}
        before = client.get("/api/overview").json()
        event = action(client, route, expense).json()
        pending = client.get("/api/overview").json()
        assert pending["balance"] == before["balance"]
        assert pending["forecast"]["reserved_expenses"] == 11000
        assert pending["limit"] < before["limit"]
        pay = f"/api/financial-profile/obligations/{event['id']}/2026-12-01/pay"
        assert action(client, pay, {}).json()["paid"] == 11000
        assert action(client, pay, {}).json()["paid"] == 0
        paid = client.get("/api/overview").json()
        assert paid["balance"] == before["balance"] - 11000
        assert paid["limit"] == pending["limit"]
        assert paid["forecast"]["reserved_expenses"] == 0
        assert paid["transactions"][0]["label"] == "Проезд"
        action(client, route, {**expense, "day": "2027-01-01"}).raise_for_status()
        assert client.get("/api/overview").json()["forecast"] == paid["forecast"]
        action(client, "/api/admin/advance", {}).raise_for_status()
        action(client, "/api/admin/advance", {}).raise_for_status()
        days = client.get("/api/overview").json()["forecast"]["days"]
        assert days[17]["expenses"] - days[16]["expenses"] == 11000


def test_personal_classification_and_early_income(tmp_path):
    url = f"sqlite:///{tmp_path.as_posix()}/combined.db"
    with TestClient(create_app(url)) as client:
        set_clock(url)
        client.post("/api/auth/demo").raise_for_status()
        route = "/api/financial-profile/events"
        expense = {"label": "Обед", "amount": 11000, "day": "2026-12-01",
                   "kind": "expense", "status": "confirmed", "frequency": "once",
                   "mandatory": False, "category": "Еда"}
        assert action(client, route, expense).json()["settled_on"] == expense["day"]
        action(client, route, {**expense, "status": "recorded", "amount": 12000}).raise_for_status()
        tx = client.get("/api/overview").json()["transactions"][0]
        for mandatory in (True, True, False):
            client.put(f"/api/financial-profile/transactions/{tx['id']}/mandatory",
                       params={"mandatory": mandatory}).raise_for_status()
            view = client.get("/api/overview").json()
            assert view["balance"] == 2_477_000
            assert view["transactions"][0]["mandatory"] is mandatory
            assert view["categories"]["Еда"] == 23000
        income = {"label": "Аванс", "amount": 70000, "day": "2026-12-02",
                  "kind": "income", "status": "confirmed", "frequency": "once"}
        action(client, route, income).raise_for_status()
        early = {**income, "day": expense["day"], "status": "recorded", "category": "Работа"}
        assert action(client, route, early).status_code == 409


def test_matched_budget_operation_survives_reset(tmp_path, monkeypatch):
    import sqlite3

    from partly import personal
    from partly.models import User

    path = tmp_path / "source.db"
    with sqlite3.connect(path) as source:
        source.execute("""CREATE TABLE operations (id INTEGER PRIMARY KEY, chat_id INTEGER,
            user_id INTEGER, payer TEXT, kind TEXT, amount REAL, category TEXT, raw_text TEXT,
            created_at TEXT)""")
        source.execute("INSERT INTO operations VALUES (1,42,42,'Тест','expense',120,'Кафе','Кафе','2026-12-03')")
    monkeypatch.setenv("PARTLY_AISHA_DB", str(path))
    monkeypatch.setenv("PARTLY_AISHA_SCRIPT", "offline")
    monkeypatch.setattr(personal, "library", lambda _: {"get_member": lambda *_: {"name": "Тест"}})
    url = f"sqlite:///{tmp_path.as_posix()}/partly.db"
    engine = build_engine(url)
    with TestClient(create_app(url)) as client:
        set_clock(url)
        uid = client.post("/api/auth/demo").json()["id"]
        plan = {"label": "Кафе", "amount": 12000, "day": "2026-12-03",
                "kind": "expense", "status": "confirmed", "frequency": "once"}
        action(client, "/api/financial-profile/events", plan).raise_for_status()
        action(client, "/api/admin/advance", {}).raise_for_status()
        balance = client.get("/api/overview").json()["balance"]
        with transaction(engine, write=True) as db:
            user = db.get(User, uid)
            user.telegram_chat = "42"
            assert personal.migrate(db, user) == {"matched": 1, "imported": 0, "exported": 0}
        assert client.get("/api/overview").json()["balance"] == balance
        action(client, f"/api/admin/users/{uid}/event", {"kind": "reset"}).raise_for_status()
        assert source.execute("SELECT id FROM operations").fetchall() == [(1,)]
    source.close()
    engine.dispose()
