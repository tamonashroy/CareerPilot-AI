"""Operator commands: make an account admin, prune expired auth data, and try the job queue."""

import argparse
import asyncio
import json
import sys
import uuid
from datetime import timedelta

from sqlalchemy import delete, or_, update

from app.auth import rate_limit
from app.auth.models import AuthToken, Role, User, UserSession
from app.auth.service import normalize_email
from app.auth.sessions import IDLE_TIMEOUT, now
from app.db.session import get_engine, get_session_factory
from app.queue import service
from app.queue.handlers import SAMPLE_JOB_TYPE


async def _enqueue_sample(message: str, idempotency_key: str | None) -> int:
    async with get_session_factory().begin() as session:
        queued = await service.enqueue(
            session,
            job_type=SAMPLE_JOB_TYPE,
            payload={"message": message},
            idempotency_key=idempotency_key or f"sample:{uuid.uuid4()}",
        )
    print(json.dumps({"job_id": str(queued.job_id), "created": queued.created}))
    return 0


async def _job_status(job_id: uuid.UUID) -> int:
    async with get_session_factory()() as session:
        job = await service.get_job(session, job_id)
    if job is None:
        print(json.dumps({"error": "job not found"}), file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "job_id": str(job.id),
                "type": job.type,
                "status": job.status,
                "attempts": job.attempts,
                "result": job.result,
                "last_error": job.last_error,
            }
        )
    )
    return 0


async def _make_admin(email: str) -> int:
    async with get_session_factory().begin() as session:
        updated = (
            await session.execute(
                update(User)
                .where(User.email == normalize_email(email))
                .values(role=Role.ADMIN.value)
                .returning(User.id)
            )
        ).scalar_one_or_none()
    if updated is None:
        print(json.dumps({"error": "no account with that email; register first"}), file=sys.stderr)
        return 1
    print(json.dumps({"user_id": str(updated), "role": Role.ADMIN.value}))
    return 0


async def _prune_auth() -> int:
    moment = now()
    async with get_session_factory().begin() as session:
        sessions = await session.execute(
            delete(UserSession)
            .where(
                or_(
                    UserSession.expires_at <= moment,
                    UserSession.last_seen_at <= moment - IDLE_TIMEOUT,
                )
            )
            .returning(UserSession.id)
        )
        tokens = await session.execute(
            delete(AuthToken)
            .where(or_(AuthToken.expires_at <= moment, AuthToken.used_at.is_not(None)))
            .returning(AuthToken.id)
        )
        removed = {"sessions": len(sessions.all()), "tokens": len(tokens.all())}
    removed["rate_limit_buckets"] = await rate_limit.prune(
        get_session_factory(), older_than=timedelta(days=1)
    )
    print(json.dumps({"removed": removed}))
    return 0


async def _run(args: argparse.Namespace) -> int:
    try:
        if args.command == "make-admin":
            return await _make_admin(args.email)
        if args.command == "prune-auth":
            return await _prune_auth()
        if args.command == "enqueue-sample":
            return await _enqueue_sample(args.message, args.idempotency_key)
        return await _job_status(args.job_id)
    finally:
        await get_engine().dispose()


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("make-admin", help="Give an existing account the admin role")
    admin.add_argument("--email", required=True)
    commands.add_parser("prune-auth", help="Delete expired sessions, used tokens, old rate limits")
    sample = commands.add_parser("enqueue-sample", help="Add a sample job to the queue")
    sample.add_argument("--message", default="hello from the sample job")
    sample.add_argument("--idempotency-key", default=None)
    status = commands.add_parser("job-status", help="Show a job's status")
    status.add_argument("job_id", type=uuid.UUID)
    return asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
