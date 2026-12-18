from __future__ import annotations

import hmac
import secrets

from fastapi import Request


def token(request: Request) -> str:
    value = request.session.get("csrf")
    if not value:
        value = secrets.token_urlsafe(24)
        request.session["csrf"] = value
    return value


def valid(request: Request, value: str) -> bool:
    expected = request.session.get("csrf", "")
    return bool(expected) and hmac.compare_digest(expected, value or "")
