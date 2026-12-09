"""Job handlers. Each one must be idempotent, because a crashed job runs again."""

from collections.abc import Awaitable, Callable
from typing import Any

from app.auth.emails import AUTH_EMAIL_JOB_TYPE, send_auth_email
from app.profile.extraction import run_cv_extraction
from app.profile.service import CV_EXTRACT_JOB_TYPE
from app.queue.errors import PermanentJobError

__all__ = ["HANDLERS", "SAMPLE_JOB_TYPE", "JobHandler", "PermanentJobError"]

JobHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any] | None]]

SAMPLE_JOB_TYPE = "sample.echo"


async def sample_echo(payload: dict[str, Any]) -> dict[str, Any]:
    return {"echo": payload.get("message")}


HANDLERS: dict[str, JobHandler] = {
    SAMPLE_JOB_TYPE: sample_echo,
    AUTH_EMAIL_JOB_TYPE: send_auth_email,
    CV_EXTRACT_JOB_TYPE: run_cv_extraction,
}
