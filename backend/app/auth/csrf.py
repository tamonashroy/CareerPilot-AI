"""CSRF protection for cookie-authenticated writes: a signed double-submit token.

The `cp_csrf` cookie holds `nonce.signature`, where the signature covers the nonce and the session
it belongs to. Every unsafe request must echo the cookie in `X-CSRF-Token`. A forged page can't read
the cookie, and a token from one session isn't valid for another. Browsers also send `Origin` on
unsafe requests, and a foreign origin is refused outright.
"""

import hmac
from typing import Annotated

from fastapi import Depends, Request

from app.auth.sessions import CSRF_COOKIE, CSRF_PURPOSE, SESSION_COOKIE, csrf_binding
from app.auth.tokens import check_signature
from app.core.config import Settings, get_settings
from app.core.errors import AppError

CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _forbidden() -> AppError:
    return AppError(
        403, "csrf_failed", "The request couldn't be verified. Reload the page and try again."
    )


def token_is_valid(settings: Settings, token: str, session_token: str | None) -> bool:
    nonce, _, signature = token.partition(".")
    if not nonce or not signature:
        return False
    return check_signature(
        settings.secret_key.get_secret_value(),
        CSRF_PURPOSE,
        f"{csrf_binding(session_token)}.{nonce}",
        signature,
    )


async def verify_csrf(
    request: Request, settings: Annotated[Settings, Depends(get_settings)]
) -> None:
    if request.method in SAFE_METHODS:
        return

    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.allowed_origins:
        raise _forbidden()

    header = request.headers.get(CSRF_HEADER, "")
    cookie = request.cookies.get(CSRF_COOKIE, "")
    if not header or not hmac.compare_digest(header, cookie):
        raise _forbidden()
    if not token_is_valid(settings, header, request.cookies.get(SESSION_COOKIE)):
        raise _forbidden()
