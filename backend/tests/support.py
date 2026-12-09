"""Helpers for API tests: CSRF-aware clients, captured emails, and signed-in users."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Request

from app.db.session import SessionFactory
from app.email.sender import EmailMessage
from app.queue.handlers import HANDLERS
from app.queue.worker import Worker

PASSWORD = "correct horse battery staple"
TOKEN_IN_LINK = re.compile(r"#token=([A-Za-z0-9_-]+)")


@dataclass
class Outbox:
    messages: list[EmailMessage] = field(default_factory=list)

    async def send(self, message: EmailMessage) -> None:
        self.messages.append(message)

    def to(self, address: str) -> list[EmailMessage]:
        return [m for m in self.messages if m.to == address]

    def last_token(self, address: str) -> str:
        for message in reversed(self.to(address)):
            match = TOKEN_IN_LINK.search(message.body)
            if match:
                return match.group(1)
        raise AssertionError(f"no email with a token was sent to {address}")


def make_client(app: FastAPI, *, csrf: bool = True, ip: str = "127.0.0.1") -> AsyncClient:
    """A client with its own cookie jar. With csrf=True it echoes the CSRF cookie like the app."""
    client: AsyncClient

    async def add_csrf(request: Request) -> None:
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            token = client.cookies.get("cp_csrf")
            if token:
                request.headers["X-CSRF-Token"] = token

    client = AsyncClient(
        transport=ASGITransport(app=app, client=(ip, 50000)),
        base_url="http://app.test",
        event_hooks={"request": [add_csrf]} if csrf else {},
    )
    return client


async def drain_jobs(session_factory: SessionFactory) -> int:
    """Runs queued jobs until none are due. Returns how many ran."""
    worker = Worker(session_factory, HANDLERS)
    count = 0
    while await worker.run_once():
        count += 1
    return count


@dataclass
class Accounts:
    """Creates verified, signed-in users through the real API."""

    app: FastAPI
    session_factory: SessionFactory
    outbox: Outbox
    clients: list[AsyncClient] = field(default_factory=list)

    async def signed_in(self, email: str, password: str = PASSWORD) -> AsyncClient:
        """Returns a signed-in client. The fixture closes it, so don't use it in `async with`."""
        client = make_client(self.app)
        self.clients.append(client)
        await client.get("/api/v1/auth/csrf")
        response = await client.post(
            "/api/v1/auth/register", json={"email": email, "password": password}
        )
        assert response.status_code == 202, response.text
        await drain_jobs(self.session_factory)
        token = self.outbox.last_token(email.strip().lower())
        response = await client.post("/api/v1/auth/verify-email", json={"token": token})
        assert response.status_code == 200, response.text
        response = await client.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )
        assert response.status_code == 200, response.text
        return client

    async def close(self) -> None:
        for client in self.clients:
            await client.aclose()


ClientFactory = Callable[..., AsyncClient]
