"""The EmailSender seam. Development logs emails to the console; a real provider comes later."""

import logging
from dataclasses import dataclass
from typing import Protocol

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    body: str


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class EmailNotConfiguredError(RuntimeError):
    pass


class ConsoleEmailSender:
    """Writes the whole email, links included, to the log. Never used in production."""

    async def send(self, message: EmailMessage) -> None:
        if get_settings().app_env == "production":
            raise EmailNotConfiguredError("No email provider is configured for production")
        logger.info(
            "email_sent_to_console",
            extra={"to": message.to, "subject": message.subject, "body": message.body},
        )


_sender: EmailSender = ConsoleEmailSender()


def get_email_sender() -> EmailSender:
    return _sender
