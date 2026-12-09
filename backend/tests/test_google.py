"""Google sign-in against a fake Google: a local RSA key, its JWKS, and a token endpoint."""

import base64
import hashlib
import time
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.auth.google import JWKS_URL, TOKEN_URL, GoogleClient, get_google_client
from app.auth.models import OAuthIdentity, User, UserSession
from app.core.config import Settings, get_settings
from app.db.session import SessionFactory
from tests.support import PASSWORD, Accounts, drain_jobs, make_client

pytestmark = pytest.mark.db

CLIENT_ID = "test-client.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class FakeGoogle:
    """Answers the token and JWKS endpoints, and checks PKCE like Google does."""

    claims: dict[str, Any] = field(default_factory=dict)
    challenges: dict[str, str] = field(default_factory=dict)
    token_status: int = 200

    def jwks(self) -> dict[str, Any]:
        public = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
        return {"keys": [{**public, "kid": "key-1", "alg": "RS256", "use": "sig"}]}

    def id_token(self, nonce: str) -> str:
        now = int(time.time())
        claims = {
            "iss": "https://accounts.google.com",
            "aud": CLIENT_ID,
            "sub": "google-subject-1",
            "email": "ada@example.com",
            "email_verified": True,
            "nonce": nonce,
            "iat": now,
            "exp": now + 300,
            **self.claims,
        }
        return jwt.encode(claims, KEY, algorithm="RS256", headers={"kid": "key-1"})

    def handle(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) == JWKS_URL:
            return httpx.Response(200, json=self.jwks())
        if str(request.url) == TOKEN_URL:
            form = parse_qs(request.content.decode())
            code = form["code"][0]
            verifier = form["code_verifier"][0]
            challenge = (
                base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                .rstrip(b"=")
                .decode()
            )
            if self.token_status != 200 or self.challenges.get(code) != challenge:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"id_token": self.id_token(nonce=code)})
        return httpx.Response(404)


@pytest.fixture
def google() -> FakeGoogle:
    return FakeGoogle()


@pytest.fixture
def google_app(app: FastAPI, google: FakeGoogle) -> FastAPI:
    settings = Settings(
        google_client_id=CLIENT_ID,
        google_client_secret="test-client-secret",  # type: ignore[arg-type]
    )
    client = GoogleClient(httpx.AsyncClient(transport=httpx.MockTransport(google.handle)))
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_google_client] = lambda: client
    return app


async def _sign_in(client: AsyncClient, google: FakeGoogle, *, state: str | None = None) -> str:
    """Runs the browser side of the flow and returns where the app redirected to."""
    start = await client.get("/api/v1/auth/google/start")
    assert start.status_code == 302
    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["client_id"] == [CLIENT_ID]
    assert query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == ["http://app.test/api/v1/auth/google/callback"]
    # The fake uses the nonce as the authorization code, so it can echo it into the ID token.
    code = query["nonce"][0]
    google.challenges[code] = query["code_challenge"][0]
    callback = await client.get(
        "/api/v1/auth/google/callback", params={"code": code, "state": state or query["state"][0]}
    )
    assert callback.status_code == 302
    return str(callback.headers["location"])


async def _count(session_factory: SessionFactory, model: type[Any]) -> int:
    async with session_factory() as db:
        return await db.scalar(select(func.count()).select_from(model)) or 0


async def test_new_account(
    google_app: FastAPI, google: FakeGoogle, session_factory: SessionFactory
) -> None:
    async with make_client(google_app) as client:
        assert (await client.get("/api/v1/auth/providers")).json() == {"google": True}
        assert await _sign_in(client, google) == "http://app.test/"
        me = (await client.get("/api/v1/auth/me")).json()
    assert me["email"] == "ada@example.com"
    assert me["email_verified"] is True
    assert me["has_password"] is False
    assert me["google_linked"] is True


async def test_second_sign_in_reuses_the_account(
    google_app: FastAPI, google: FakeGoogle, session_factory: SessionFactory
) -> None:
    async with make_client(google_app) as first, make_client(google_app) as second:
        await _sign_in(first, google)
        google.claims["email"] = "ada.new@example.com"  # the email at Google changed later
        await _sign_in(second, google)
    assert await _count(session_factory, User) == 1
    assert await _count(session_factory, UserSession) == 2


async def test_links_to_a_verified_account(
    google_app: FastAPI, google: FakeGoogle, accounts: Accounts, session_factory: SessionFactory
) -> None:
    accounts.app = google_app
    await accounts.signed_in("ada@example.com")
    async with make_client(google_app) as client:
        await _sign_in(client, google)
        me = (await client.get("/api/v1/auth/me")).json()
    assert me["has_password"] is True
    assert me["google_linked"] is True
    assert await _count(session_factory, User) == 1
    assert await _count(session_factory, UserSession) == 2  # the password session stays


async def test_unverified_account_is_taken_over_safely(
    google_app: FastAPI, google: FakeGoogle, session_factory: SessionFactory, outbox: object
) -> None:
    """Someone registered the address without proving it. The real owner signs in with Google."""
    async with make_client(google_app) as squatter:
        await squatter.get("/api/v1/auth/csrf")
        response = await squatter.post(
            "/api/v1/auth/register", json={"email": "ada@example.com", "password": PASSWORD}
        )
        assert response.status_code == 202
    await drain_jobs(session_factory)

    async with make_client(google_app) as owner:
        await _sign_in(owner, google)
        me = (await owner.get("/api/v1/auth/me")).json()
        assert me["has_password"] is False  # the squatter's password no longer works
        assert me["email_verified"] is True
        await owner.get("/api/v1/auth/csrf")
        login = await owner.post(
            "/api/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD}
        )
        assert login.status_code == 401


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": "someone-elses-client"},
        {"iss": "https://evil.example"},
        {"email_verified": False},
        {"exp": int(time.time()) - 3600},
        {"nonce": "a different nonce"},
    ],
    ids=["audience", "issuer", "unverified-email", "expired", "nonce"],
)
async def test_bad_id_tokens_are_refused(
    google_app: FastAPI,
    google: FakeGoogle,
    session_factory: SessionFactory,
    claims: dict[str, Any],
) -> None:
    google.claims = claims
    async with make_client(google_app) as client:
        assert await _sign_in(client, google) == "http://app.test/login?error=google"
        assert (await client.get("/api/v1/auth/me")).status_code == 401
    assert await _count(session_factory, OAuthIdentity) == 0


async def test_state_mismatch_is_refused(
    google_app: FastAPI, google: FakeGoogle, session_factory: SessionFactory
) -> None:
    async with make_client(google_app) as client:
        location = await _sign_in(client, google, state="forged-state")
    assert location == "http://app.test/login?error=google"
    assert await _count(session_factory, User) == 0


async def test_callback_without_the_flow_cookie_is_refused(
    google_app: FastAPI, session_factory: SessionFactory
) -> None:
    async with make_client(google_app) as client:
        response = await client.get(
            "/api/v1/auth/google/callback", params={"code": "x", "state": "y"}
        )
    assert response.headers["location"] == "http://app.test/login?error=google"


async def test_token_endpoint_failure_is_refused(
    google_app: FastAPI, google: FakeGoogle, session_factory: SessionFactory
) -> None:
    google.token_status = 500
    async with make_client(google_app) as client:
        assert await _sign_in(client, google) == "http://app.test/login?error=google"


async def test_disabled_without_credentials(app: FastAPI) -> None:
    async with make_client(app) as client:
        assert (await client.get("/api/v1/auth/providers")).json() == {"google": False}
        assert (await client.get("/api/v1/auth/google/start")).status_code == 404
