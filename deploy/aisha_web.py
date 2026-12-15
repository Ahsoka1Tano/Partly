"""Mount the existing AI-Shared-Budget site behind /aisha/ on the Partly host."""

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import HTMLResponse

from backend.app import app as budget
from backend.config import STATIC_DIR
from backend.db import connect
from backend.security import require_verified_user


app = FastAPI(openapi_url=None)


@app.get("/api/chats")
def chats(user_id: int = Depends(require_verified_user)):
    with connect() as db:
        rows = db.execute("""
            SELECT m.chat_id,
                (SELECT chat_title FROM operations WHERE chat_id=m.chat_id
                 AND chat_title IS NOT NULL ORDER BY id DESC LIMIT 1) AS title
            FROM members m WHERE m.user_id=? ORDER BY m.chat_id
        """, (user_id,))
        return {"chats": [dict(row) for row in rows]}


def require_group(chat_id: int, user_id: int = Depends(require_verified_user)):
    # Original summary endpoints also accept an omitted chat_id (all chats).
    # Require the same chat_id that require_verified_user checks against members.
    return user_id


for route in budget.routes:
    if route.path.startswith("/api/") and route.path != "/api/chats":
        app.add_api_route(route.path, route.endpoint, methods=route.methods,
                          dependencies=[Depends(require_group)])


def page():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    boot = Path(__file__).with_name("aisha_boot.js").read_text(encoding="utf-8")
    changes = {
        "async function start()": "async function start(fromChat)",
        "const fromChat = chatFromStartParam();": "",
        '<img src="/api/chat_photo?': '<img data-photo="/api/chat_photo?',
        "src = '/api/avatar?' + q;": """return '<img data-photo="/api/avatar?' + q + '" alt="">';""",
        "\nstart();": "\n" + boot,
    }
    for before, after in changes.items():
        if html.count(before) != 1:
            raise RuntimeError(f"Unexpected Aisha template near {before!r}")
        html = html.replace(before, after)
    return html.replace("/api/", "/aisha/api/")


index = page()


@app.get("/", response_class=HTMLResponse)
def home():
    return index
