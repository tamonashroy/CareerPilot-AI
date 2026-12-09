"""Random secrets and signing. Only hashes of secrets are stored; signatures use SECRET_KEY."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _sign(secret: str, purpose: str, message: str) -> str:
    # The purpose keeps a signature made for one use from being valid for another.
    digest = hmac.new(secret.encode(), f"{purpose}:{message}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def sign_value(secret: str, purpose: str, message: str) -> str:
    return _sign(secret, purpose, message)


def check_signature(secret: str, purpose: str, message: str, signature: str) -> bool:
    return hmac.compare_digest(_sign(secret, purpose, message), signature)


def dump_signed(secret: str, purpose: str, data: dict[str, Any], max_age_seconds: int) -> str:
    """Serialises data with an expiry and a signature, for a cookie the server reads back."""
    body = {"data": data, "exp": int(time.time()) + max_age_seconds}
    encoded = base64.urlsafe_b64encode(json.dumps(body).encode()).rstrip(b"=").decode()
    return f"{encoded}.{_sign(secret, purpose, encoded)}"


def load_signed(secret: str, purpose: str, value: str) -> dict[str, Any] | None:
    """Returns the data if the signature is valid and it hasn't expired, otherwise None."""
    encoded, _, signature = value.partition(".")
    if not encoded or not signature or not check_signature(secret, purpose, encoded, signature):
        return None
    try:
        body = json.loads(base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    except ValueError:
        return None
    if not isinstance(body, dict) or not isinstance(body.get("exp"), int):
        return None
    if body["exp"] < time.time() or not isinstance(body.get("data"), dict):
        return None
    data: dict[str, Any] = body["data"]
    return data
