from __future__ import annotations

import hmac
import os
import secrets
import time

from fastapi import Request

from web.state import READONLY

MAX_FAILURES = 5
LOCK_SECONDS = 300
_failures: dict[str, list[float]] = {}


def admin_user() -> str:
    return os.getenv("VATOPP_ADMIN_USER") or "admin"


def admin_password() -> str:
    return os.getenv("VATOPP_ADMIN_PASSWORD") or ""


def admin_login_enabled() -> bool:
    return bool(admin_password()) and not READONLY


def role(request: Request) -> str:
    return "admin" if request.session.get("role") == "admin" and not READONLY else "viewer"


def is_admin(request: Request) -> bool:
    return role(request) == "admin"


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def locked_out(request: Request) -> bool:
    now = time.monotonic()
    recent = [t for t in _failures.get(_client(request), []) if now - t < LOCK_SECONDS]
    _failures[_client(request)] = recent
    return len(recent) >= MAX_FAILURES


def try_login(request: Request, username: str, password: str) -> bool:
    if not admin_login_enabled() or locked_out(request):
        return False
    user_ok = hmac.compare_digest(username.strip().encode(), admin_user().encode())
    pass_ok = hmac.compare_digest(password.encode(), admin_password().encode())
    if user_ok and pass_ok:
        request.session.clear()
        request.session["role"] = "admin"
        request.session["user"] = admin_user()
        request.session["csrf"] = secrets.token_urlsafe(24)
        _failures.pop(_client(request), None)
        return True
    _failures.setdefault(_client(request), []).append(time.monotonic())
    return False


def logout(request: Request) -> None:
    request.session.clear()


def actor(request: Request) -> str:
    return request.session.get("user", "viewer") if is_admin(request) else "viewer"


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(24)
        request.session["csrf"] = token
    return token


def csrf_ok(request: Request, token: str) -> bool:
    expected = request.session.get("csrf", "")
    return bool(expected) and hmac.compare_digest(expected, token or "")
