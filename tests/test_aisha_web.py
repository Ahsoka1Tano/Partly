"""Run with TEST_AISHA_SCRIPT pointing at a separate AI-Shared-Budget checkout."""

import hashlib
import hmac
import json
import os
import runpy
import time
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient


@pytest.mark.skipif(not os.getenv("TEST_AISHA_SCRIPT"), reason="requires AI-Shared-Budget")
def test_mini_app(tmp_path, monkeypatch):
    script = Path(os.environ["TEST_AISHA_SCRIPT"])
    monkeypatch.syspath_prepend(str(script.parent))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "mini.db"))
    monkeypatch.setenv("API_REQUIRE_AUTH", "true")
    token = "123456:offline"
    monkeypatch.setenv("BOT_TOKEN", token)
    legacy = runpy.run_path(str(script), run_name="aisha_budget")
    legacy["init_db"]()
    legacy["rename_member"](-123, 42, "Test", None)
    legacy["rename_member"](-456, 43, "Other", None)
    from deploy.aisha_web import app

    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": 42})}
    key = hmac.digest(b"WebAppData", token.encode(), hashlib.sha256)
    data = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    fields["hash"] = hmac.digest(key, data.encode(), hashlib.sha256).hex()
    with TestClient(app) as client:
        page = client.get("/").text
        assert "/aisha/api/chats" in page and "openBudget()" in page
        assert client.get("/api/chats").status_code == 401
        client.headers["X-Telegram-Init-Data"] = urlencode(fields)
        assert [c["chat_id"] for c in client.get("/api/chats").json()["chats"]] == [-123]
        assert client.get("/api/summary").status_code == 422
        assert client.get("/api/members?chat_id=-456").status_code == 403
        for path in ["members", "operations", "summary", "daily", "insights", "debts", "subscriptions", "limits"]:
            assert client.get(f"/api/{path}?chat_id=-123").status_code == 200
