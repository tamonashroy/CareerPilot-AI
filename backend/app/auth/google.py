"""Google sign-in: OpenID Connect authorization-code flow with PKCE, state and nonce.

`start` stores the state, nonce and PKCE verifier in a short-lived signed cookie and sends the
browser to Google. `callback` checks the state, exchanges the code, and verifies the ID token's
signature (against Google's published keys), issuer, audience, expiry and nonce.
"""

import base64
import hashlib
import hmac
import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from app.auth.tokens import new_token
from app.core.config import Settings

logger = logging.getLogger(__name__)

AUTHORIZATION_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105  # a URL, not a secret
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
FLOW_COOKIE = "cp_google_flow"
FLOW_COOKIE_PURPOSE = "google-flow"
FLOW_MAX_AGE_SECONDS = 600
JWKS_CACHE_SECONDS = 3600
HTTP_TIMEOUT_SECONDS = 10.0


class GoogleSignInError(Exception):
    """Sign-in failed. The message is for logs only and never shown to the user."""


@dataclass(frozen=True)
class FlowState:
    state: str
    nonce: str
    code_verifier: str

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state, "nonce": self.nonce, "code_verifier": self.code_verifier}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FlowState":
        values = (data.get("state"), data.get("nonce"), data.get("code_verifier"))
        if not all(isinstance(v, str) and v for v in values):
            raise GoogleSignInError("flow cookie is incomplete")
        return cls(*values)  # type: ignore[arg-type]


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str


def new_flow() -> FlowState:
    return FlowState(state=new_token(), nonce=new_token(), code_verifier=new_token())


def _code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorization_url(settings: Settings, flow: FlowState) -> str:
    query = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": flow.state,
        "nonce": flow.nonce,
        "code_challenge": _code_challenge(flow.code_verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    return f"{AUTHORIZATION_URL}?{urlencode(query)}"


class GoogleClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self.http = http
        self._jwks: dict[str, Any] | None = None
        self._jwks_fetched_at = 0.0

    async def _signing_keys(self, *, refresh: bool = False) -> jwt.PyJWKSet:
        stale = time.monotonic() - self._jwks_fetched_at > JWKS_CACHE_SECONDS
        if self._jwks is None or stale or refresh:
            response = await self.http.get(JWKS_URL, timeout=HTTP_TIMEOUT_SECONDS)
            response.raise_for_status()
            self._jwks = response.json()
            self._jwks_fetched_at = time.monotonic()
        return jwt.PyJWKSet.from_dict(self._jwks)

    async def _key_for(self, id_token: str) -> jwt.PyJWK:
        kid = jwt.get_unverified_header(id_token).get("kid")
        for refresh in (False, True):  # Google rotates keys, so look again once if it's unknown.
            for key in (await self._signing_keys(refresh=refresh)).keys:
                if key.key_id == kid:
                    return key
        raise GoogleSignInError("ID token signed with an unknown key")

    async def exchange_code(self, settings: Settings, code: str, flow: FlowState) -> str:
        response = await self.http.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret.get_secret_value(),
                "redirect_uri": settings.google_redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": flow.code_verifier,
            },
            timeout=HTTP_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            raise GoogleSignInError(f"token endpoint returned {response.status_code}")
        id_token = response.json().get("id_token")
        if not isinstance(id_token, str):
            raise GoogleSignInError("token response has no id_token")
        return id_token

    async def verify_id_token(
        self, settings: Settings, id_token: str, nonce: str
    ) -> GoogleIdentity:
        try:
            key = await self._key_for(id_token)
            claims = jwt.decode(
                id_token,
                key,
                algorithms=["RS256"],
                audience=settings.google_client_id,
                issuer=ISSUERS,
                options={"require": ["iss", "aud", "exp", "iat", "sub"]},
                leeway=30,
            )
        except jwt.PyJWTError as exc:
            raise GoogleSignInError(f"invalid ID token: {type(exc).__name__}") from exc

        if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
            raise GoogleSignInError("nonce mismatch")
        if claims.get("email_verified") is not True or not isinstance(claims.get("email"), str):
            raise GoogleSignInError("email missing or not verified by Google")
        return GoogleIdentity(subject=str(claims["sub"]), email=claims["email"])

    async def sign_in(self, settings: Settings, code: str, flow: FlowState) -> GoogleIdentity:
        id_token = await self.exchange_code(settings, code, flow)
        return await self.verify_id_token(settings, id_token, flow.nonce)


_client: GoogleClient | None = None


def get_google_client() -> GoogleClient:
    global _client
    if _client is None:
        _client = GoogleClient(httpx.AsyncClient())
    return _client
