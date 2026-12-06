from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient

from partly.database import build_engine, transaction
from partly.main import create_app
from partly.models import Product
from partly.telegram import bind


def action(client, route, payload, key=None):
    return client.post(
        route, json=payload, headers={"Idempotency-Key": key or str(uuid4())}
    )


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
        order = action(
            client, "/api/checkout", {"product_ids": [lantern["id"]], "method": "bnpl"}
        )
        assert order.json()["approved"]


def test_demo_checkout_creates_schedule_and_debits_only_once(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    app = create_app(f"sqlite:///{tmp_path.as_posix()}/partly.sqlite3")
    with TestClient(app) as client:
        assert client.post("/api/auth/demo").status_code == 200
        catalog = client.get("/api/products").json()
        assert len(catalog["products"]) == 42
        assert len(catalog["categories"]) == 18
        product = catalog["products"][0]
        basket = {"product_ids": [product["id"]]}
        quote = client.post("/api/quote", json=basket).json()
        assert quote["approved"]
        assert quote["limit"] == 1_250_000
        assert quote["mode"] == "template"
        assert quote["amounts"] == [212250, 212250, 212250, 212250]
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
        assert overview["limit"] == 613_250
        quote = client.post("/api/quote", json=basket).json()
        assert (quote["approved"], quote["limit"], quote["reason"]) == (
            False,
            613_250,
            "limit",
        )
        rejection = action(client, "/api/checkout", {**basket, "method": "bnpl"}).json()
        assert not rejection["approved"]
        assert rejection["decision"]["limit"] == quote["limit"]
        assert len(overview["orders"]) == 1
        assert [p["status"] for p in overview["payments"]] == ["paid"] + [
            "upcoming"
        ] * 3
        assert (
            sum(entry["amount"] for entry in overview["transactions"])
            == overview["balance"]
        )


def test_simulation_recovers_from_overdue_and_preserves_audit(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    # Exact balances below assume no weekly income; cash flow has its own test.
    monkeypatch.setenv("PARTLY_WEEKLY_CASHFLOW", "false")
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    app = create_app(f"sqlite:///{tmp_path.as_posix()}/simulation.sqlite3")
    with TestClient(app) as user, TestClient(app) as admin:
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
        # The panel is open to every user, but shows only their own profile.
        assert [row["id"] for row in user.get("/api/admin").json()["users"]] == [account["id"]]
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
        assert (
            action(user, "/api/checkout", basket).json()["decision"]["reason"]
            == "overdue"
        )
        assert action(admin, "/api/payments/" + str(late["id"]), {}).status_code == 404
        assert admin.post(f"/api/notices/{notice['id']}/read").status_code == 404
        assert user.post(f"/api/notices/{notice['id']}/read").json()["read"]
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        assert action(admin, "/api/admin/advance", {}).status_code == 200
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
        assert current["limit"] == 375_000
        assert current["profile"]["paid_late_count"] == 2
        assert current["profile"]["discipline_percent"] == 30
        assert current["profile"]["paid_late"]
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
    monkeypatch.setenv("PARTLY_WEEKLY_CASHFLOW", "false")
    db_url = f"sqlite:///{tmp_path.as_posix()}/accounts.sqlite3"
    credentials = {"email": "example@example.test", "password": "private-demo-pass"}
    with (
        TestClient(create_app(db_url)) as client,
        TestClient(create_app(db_url)) as admin,
    ):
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
        client.post("/api/auth/demo")
        action(client, "/api/checkout", {"product_ids": [1], "method": "bnpl"})
        admin.post(
            "/api/auth/login",
            json={"email": "admin@partly.test", "password": "test-only-admin"},
        )
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        current = client.get("/api/overview").json()
        assert current["balance"] == 2_075_500
        assert current["payments"][1]["status"] == "paid"
    with TestClient(create_app(db_url)) as client:
        client.cookies.set("partly_session", token)
        assert client.get("/api/me").status_code == 401
        client.cookies.clear()
        assert client.post("/api/auth/login", json=credentials).status_code == 200
        assert client.get("/api/overview").json()["balance"] == 151_000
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


def test_week_brings_income_after_payments_and_reminders_are_personal(
    tmp_path, monkeypatch
):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    monkeypatch.setenv("PARTLY_ADMIN_PASSWORD", "test-only-admin")
    monkeypatch.delenv("PARTLY_WEEKLY_CASHFLOW", raising=False)
    app = create_app(f"sqlite:///{tmp_path.as_posix()}/cashflow.sqlite3")
    with TestClient(app) as user, TestClient(app) as admin:
        admin.post(
            "/api/auth/login",
            json={"email": "admin@partly.test", "password": "test-only-admin"},
        )
        account = user.post("/api/auth/demo").json()
        assert action(user, "/api/checkout", {"product_ids": [1], "method": "bnpl"}).json()[
            "approved"
        ]
        event = f"/api/admin/users/{account['id']}/event"
        assert action(admin, event, {"kind": "drain"}).json()["balance"] == 0
        assert action(admin, "/api/admin/advance", {}).status_code == 200
        current = user.get("/api/overview").json()
        # The payment due this week failed on an empty wallet before income arrived.
        assert [p["status"] for p in current["payments"]] == [
            "paid",
            "overdue",
            "upcoming",
            "upcoming",
        ]
        salary = 6_000_000 * 7 // 30
        living = 3_500_000 * 7 // 30
        kinds = {t["kind"]: t["amount"] for t in current["transactions"]}
        assert kinds["salary"] == salary and kinds["living"] == -living
        assert current["balance"] == salary - living
        assert current["limit"] == 0
        product = user.get("/api/products").json()["products"][0]["name"]
        late = next(n for n in current["notices"] if n["kind"] == "overdue")
        assert product in late["text"] and "2 122,50 ₽" in late["text"]
        # The week's income covers the overdue payment without a top-up.
        overdue = next(p for p in current["payments"] if p["status"] == "overdue")
        assert action(user, f"/api/payments/{overdue['id']}", {}).json()["status"] == "paid"
        recovered = user.get("/api/overview").json()
        assert recovered["profile"]["paid_late_count"] == 0
        assert recovered["limit"] == 825_500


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
        assert quote["limit_text"].startswith("Лимит 12 500 ₽")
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


def test_every_user_opens_the_panel_but_only_sees_and_changes_their_own_data(tmp_path, monkeypatch):
    monkeypatch.delenv("GIGACHAT_CREDENTIALS", raising=False)
    app = create_app(f"sqlite:///{tmp_path.as_posix()}/panel.sqlite3")
    with TestClient(app) as guest, TestClient(app) as first, TestClient(app) as second:
        assert guest.get("/api/admin").status_code == 401
        assert action(guest, "/api/admin/advance", {}).status_code == 401
        mine = first.post("/api/auth/demo").json()
        other = second.post(
            "/api/auth/register",
            json={"name": "Тест", "email": "tester@example.com", "password": "test-only-pass"},
        ).json()
        assert action(second, f"/api/admin/users/{mine['id']}/event", {"kind": "drain"}).status_code == 404
        own = f"/api/admin/users/{other['id']}/event"
        assert action(second, own, {"kind": "drain"}).json()["balance"] == 0
        assert action(second, own, {"kind": "reset"}).status_code == 404
        assert action(first, f"/api/admin/users/{mine['id']}/event", {"kind": "drain"}).status_code == 200
        panel = first.get("/api/admin").json()
        assert [row["id"] for row in panel["users"]] == [mine["id"]]
        assert all(row["user_id"] == mine["id"] for row in panel["ledger"])
        assert "tester@example.com" not in str(panel)
        assert action(first, "/api/admin/advance", {}).status_code == 200
