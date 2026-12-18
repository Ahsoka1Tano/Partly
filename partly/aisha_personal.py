"""Adapt synchronous Aisha writers. Telegram/network waits never hold DB locks."""

import os
from contextvars import ContextVar
from datetime import datetime
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram.enums import ChatType
from fastapi import HTTPException
from sqlalchemy import select

from .database import transaction
from .models import BudgetUpdate, User, Wallet
from .personal import _borrowed, adapt_connection, budget, owner, receive, undo

_request = ContextVar("personal_request", default=None)


def install_personal(legacy, engine):
    ns = legacy["on_text"].__globals__
    if not Path(ns["DB_PATH"]).samefile(os.environ["PARTLY_AISHA_DB"]):
        raise RuntimeError("Aisha and Partly must share the configured budget file")
    adapt_connection(ns)
    original_balance = ns["balance_of"]

    def balance(chat, name):
        if _request.get() and chat == _request.get()["chat"]:
            with transaction(engine) as db:
                user = db.scalar(select(User).where(User.telegram_chat == str(chat)))
                if user:
                    return db.get(Wallet, user.id).balance / 100
        return original_balance(chat, name)

    ns["balance_of"] = balance
    status = ns["set_receipt_status"]

    def receipt_status(receipt, value):
        ctx = _request.get()
        if ctx and value == "done":
            ctx["receipt"] = receipt
        else:
            status(receipt, value)

    ns["set_receipt_status"] = receipt_status

    def wrap(name):
        fn = ns[name]

        @wraps(fn)
        def write(*args, **kwargs):
            ctx = _request.get()
            if not ctx or _borrowed.get():
                return fn(*args, **kwargs)
            chat = ctx["chat"]
            receipt = ctx.get("receipt")
            with transaction(engine, write=True) as db:
                user = db.scalar(select(User).where(User.telegram_chat == str(chat)))
                if not user:
                    if receipt:
                        status(receipt, "done")
                    return fn(*args, **kwargs)
                key = f"{chat}:{name}:{ctx['message']}"
                if name == "create_receipt" and ctx["file"]:
                    key = f"{chat}:file:{ctx['file']}"
                if receipt:
                    key = f"{chat}:receipt:{receipt}"
                previous = db.get(BudgetUpdate, key)
                if previous:
                    if name == "create_receipt":
                        saved = ns["get_receipt"](previous.result["value"])
                        if saved and saved["status"] != "rejected":
                            raise HTTPException(409, "Этот чек уже отправлен. Проверьте прежнее подтверждение.")
                        db.delete(previous)
                        db.flush()
                    else:
                        return previous.result["value"]
                with budget(db) as (bot, conn):
                    if receipt:
                        record = ns["get_receipt"](receipt)
                        if (not record or record["status"] != "open"
                                or record["chat_id"] != chat or record["user_id"] != chat):
                            raise HTTPException(409, "Чек уже обработан или принадлежит другому чату")
                        status(receipt, "done")
                    if name == "pay_subscription":
                        sub = next((s for s in ns["list_subscriptions"](chat, chat)
                                    if s["id"] == args[0]), None)
                        if not sub or sub["next_charge"] > datetime.now(ZoneInfo('Asia/Yekaterinburg')).date().isoformat():
                            raise HTTPException(409, "За этот период подписка уже оплачена")
                    if name == "apply_import":
                        job = ns["get_import"](args[0])
                        if not job or job["chat_id"] != chat or job["user_id"] != chat:
                            raise HTTPException(403, "Выписка из другого чата")
                        if any(row["date"] > datetime.now(ZoneInfo('Asia/Yekaterinburg')).date().isoformat() for row in job["rows"]):
                            raise HTTPException(422, "В выписке есть будущая дата. Проверьте файл.")
                    if name == "delete_operation":
                        undo(db, user, args[0])
                    before = conn.execute("SELECT coalesce(max(id),0) FROM operations").fetchone()[0]
                    result = fn(*args, **kwargs)
                    rows = conn.execute(
                        "SELECT * FROM operations WHERE id>? AND chat_id=? AND user_id=? AND payer=? "
                        "AND kind IN ('income','expense') ORDER BY kind DESC, id",
                        (before, chat, chat, owner(bot, chat)),
                    ).fetchall()
                    for row in rows:
                        receive(db, user, row, ctx["mandatory"])
                    db.add(BudgetUpdate(key=key, result={"value": result}))
                    return result
        ns[name] = write

    for name in ("save_operation", "create_receipt", "apply_import", "delete_operation", "pay_subscription",
                 "save_subscription", "delete_subscription"):
        wrap(name)

    @legacy["dp"].update.outer_middleware()
    async def personal_update(handler, event, data):
        cb = event.callback_query
        msg = cb.message if cb else event.message
        sender = cb.from_user if cb else getattr(msg, "from_user", None)
        if (not msg or not sender or msg.chat.type != ChatType.PRIVATE
                or sender.id != msg.chat.id or not hasattr(msg, "text")):
            return await handler(event, data)
        text = msg.text or ""
        mandatory = text.lower().startswith("аиша обязательно ")
        if mandatory and not cb:
            msg = msg.model_copy(update={"text": "Аиша " + text.split(maxsplit=2)[-1]})
            event = event.model_copy(update={"message": msg})
        attachment = msg.photo[-1] if msg.photo else msg.document
        token = _request.set({"chat": sender.id, "message": msg.message_id, "mandatory": mandatory,
                              "file": attachment.file_unique_id if attachment else None})
        try:
            return await handler(event, data)
        except HTTPException as error:
            if cb:
                await cb.answer(error.detail, show_alert=True)
            else:
                await msg.answer(error.detail, parse_mode=None)
        finally:
            _request.reset(token)
