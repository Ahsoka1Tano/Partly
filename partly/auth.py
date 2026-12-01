import hashlib
import secrets
from time import time

from fastapi import HTTPException, Response
from sqlalchemy import delete

from .models import Login, User

COOKIE = "partly_session"
SESSION_SECONDS = 7 * 86400


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1
    )
    return f"{salt}:{digest.hex()}"


def verify(password: str, encoded: str) -> bool:
    return secrets.compare_digest(
        password_hash(password, encoded.split(":")[0]), encoded
    )


def session_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db, response: Response, user: User, secure: bool, old_token=None):
    if old_token:
        db.execute(delete(Login).where(Login.digest == session_digest(old_token)))
    db.execute(delete(Login).where(Login.expires <= int(time())))
    token = secrets.token_urlsafe(32)
    db.add(
        Login(
            digest=session_digest(token),
            user_id=user.id,
            expires=int(time()) + SESSION_SECONDS,
        )
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=secure,
        samesite="strict",
    )


def current_user(db, token: str | None, *, admin=False):
    login = db.get(Login, session_digest(token)) if token else None
    if not login or login.expires <= time():
        raise HTTPException(401, "Войдите в аккаунт")
    user = db.get(User, login.user_id)
    if admin and not user.is_admin:
        raise HTTPException(403, "Требуются права администратора")
    return user
