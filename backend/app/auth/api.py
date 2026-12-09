import hmac
import logging
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, StringConstraints

from app.auth import rate_limit, service
from app.auth.dependencies import (
    AppSettings,
    CurrentSessionDep,
    DbSession,
    client_ip,
)
from app.auth.google import (
    FLOW_COOKIE,
    FLOW_COOKIE_PURPOSE,
    FLOW_MAX_AGE_SECONDS,
    FlowState,
    GoogleClient,
    GoogleSignInError,
    authorization_url,
    get_google_client,
    new_flow,
)
from app.auth.models import OAuthIdentity, User
from app.auth.passwords import MAX_PASSWORD_LENGTH, MIN_PASSWORD_LENGTH
from app.auth.sessions import (
    SESSION_COOKIE,
    clear_session_cookies,
    create_session,
    delete_session_by_token,
    set_csrf_cookie,
    set_session_cookies,
)
from app.auth.tokens import dump_signed, load_signed
from app.core.config import Settings
from app.core.errors import AppError
from app.db.owned import select_owned
from app.db.session import SessionFactory, get_session_factory

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
NewPassword = Annotated[str, Field(min_length=MIN_PASSWORD_LENGTH, max_length=MAX_PASSWORD_LENGTH)]
AnyPassword = Annotated[str, Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)]
Token = Annotated[str, Field(min_length=1, max_length=256)]
Limiter = Annotated[SessionFactory, Depends(get_session_factory)]
Google = Annotated[GoogleClient, Depends(get_google_client)]


class RegisterRequest(BaseModel):
    email: Email
    password: NewPassword


class EmailRequest(BaseModel):
    email: Email


class LoginRequest(BaseModel):
    email: Email
    password: AnyPassword


class TokenRequest(BaseModel):
    token: Token


class ResetPasswordRequest(BaseModel):
    token: Token
    password: NewPassword


class AcceptedResponse(BaseModel):
    status: Literal["accepted"] = "accepted"
    message: str


class OkResponse(BaseModel):
    status: Literal["ok"] = "ok"


class CsrfResponse(BaseModel):
    csrf_token: str


class ProvidersResponse(BaseModel):
    google: bool


class MeResponse(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    email_verified: bool
    has_password: bool
    google_linked: bool
    created_at: datetime


async def me_response(db: DbSession, user: User) -> MeResponse:
    identities = (await db.execute(select_owned(OAuthIdentity, user.id))).scalars().all()
    return MeResponse(
        id=user.id,
        email=user.email,
        role=user.role,
        email_verified=user.email_verified_at is not None,
        has_password=user.password_hash is not None,
        google_linked=any(i.provider == service.GOOGLE_PROVIDER for i in identities),
        created_at=user.created_at,
    )


@router.get("/csrf")
async def csrf(request: Request, response: Response, settings: AppSettings) -> CsrfResponse:
    """Issues a CSRF token for this browser. Unsafe requests must echo it in X-CSRF-Token."""
    token = set_csrf_cookie(response, settings, request.cookies.get(SESSION_COOKIE))
    return CsrfResponse(csrf_token=token)


@router.get("/providers")
async def providers(settings: AppSettings) -> ProvidersResponse:
    return ProvidersResponse(google=settings.google_enabled)


@router.post("/register", status_code=202)
async def register(
    body: RegisterRequest, request: Request, db: DbSession, limiter: Limiter
) -> AcceptedResponse:
    await rate_limit.hit(
        limiter, rate_limit.REGISTER_PER_IP, rate_limit.subject_key(client_ip(request))
    )
    await service.register(db, body.email, body.password)
    return AcceptedResponse(
        message="Check your email for a link to confirm your address and finish signing up."
    )


@router.post("/verify-email")
async def verify_email(body: TokenRequest, db: DbSession) -> OkResponse:
    await service.verify_email(db, body.token)
    return OkResponse()


async def _limit_email(limiter: SessionFactory, request: Request, email: str) -> None:
    await rate_limit.hit(
        limiter, rate_limit.EMAIL_PER_IP, rate_limit.subject_key(client_ip(request))
    )
    await rate_limit.hit(
        limiter,
        rate_limit.EMAIL_PER_ADDRESS,
        rate_limit.subject_key(service.normalize_email(email)),
    )


@router.post("/resend-verification", status_code=202)
async def resend_verification(
    body: EmailRequest, request: Request, db: DbSession, limiter: Limiter
) -> AcceptedResponse:
    await _limit_email(limiter, request, body.email)
    await service.resend_verification(db, body.email)
    return AcceptedResponse(
        message="If that address has an unconfirmed account, we've sent it a new link."
    )


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    limiter: Limiter,
    settings: AppSettings,
) -> MeResponse:
    ip = client_ip(request)
    await rate_limit.hit(limiter, rate_limit.LOGIN_PER_IP, rate_limit.subject_key(ip))
    await rate_limit.hit(
        limiter,
        rate_limit.LOGIN_PER_ACCOUNT,
        rate_limit.subject_key(ip, service.normalize_email(body.email)),
    )
    user = await service.authenticate(db, body.email, body.password)
    await _start_session(db, request, response, settings, user)
    logger.info("login_succeeded", extra={"user_id": str(user.id), "method": "password"})
    return await me_response(db, user)


async def _start_session(
    db: DbSession, request: Request, response: Response, settings: Settings, user: User
) -> None:
    # Any session this browser already had is ended, so a planted session ID can't be reused.
    old_token = request.cookies.get(SESSION_COOKIE)
    if old_token:
        await delete_session_by_token(db, old_token)
    token = await create_session(
        db, user, user_agent=request.headers.get("user-agent"), ip_address=client_ip(request)
    )
    await db.commit()
    set_session_cookies(response, settings, token)


@router.post("/logout", status_code=204)
async def logout(
    request: Request, response: Response, db: DbSession, settings: AppSettings
) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await delete_session_by_token(db, token)
        await db.commit()
    clear_session_cookies(response, settings)


@router.post("/forgot-password", status_code=202)
async def forgot_password(
    body: EmailRequest, request: Request, db: DbSession, limiter: Limiter
) -> AcceptedResponse:
    await _limit_email(limiter, request, body.email)
    await service.forgot_password(db, body.email)
    return AcceptedResponse(
        message="If that address has an account, we've sent it a link to reset the password."
    )


@router.post("/reset-password")
async def reset_password(
    body: ResetPasswordRequest, response: Response, db: DbSession, settings: AppSettings
) -> OkResponse:
    await service.reset_password(db, body.token, body.password)
    clear_session_cookies(response, settings)
    return OkResponse()


@router.get("/me")
async def me(current: CurrentSessionDep, db: DbSession) -> MeResponse:
    return await me_response(db, current.user)


def _require_google(settings: Settings) -> None:
    if not settings.google_enabled:
        raise AppError(404, "not_found", "Google sign-in isn't set up.")


@router.get("/google/start", response_class=RedirectResponse, status_code=302)
async def google_start(settings: AppSettings) -> RedirectResponse:
    _require_google(settings)
    flow = new_flow()
    response = RedirectResponse(authorization_url(settings, flow), status_code=302)
    response.set_cookie(
        FLOW_COOKIE,
        dump_signed(
            settings.secret_key.get_secret_value(),
            FLOW_COOKIE_PURPOSE,
            flow.as_dict(),
            FLOW_MAX_AGE_SECONDS,
        ),
        max_age=FLOW_MAX_AGE_SECONDS,
        secure=settings.cookies_secure,
        httponly=True,
        samesite="lax",
        path="/api/v1/auth/google",
    )
    return response


@router.get("/google/callback", response_class=RedirectResponse, status_code=302)
async def google_callback(
    request: Request,
    db: DbSession,
    settings: AppSettings,
    google: Google,
    code: str | None = None,
    state: str | None = None,
) -> RedirectResponse:
    _require_google(settings)
    base = settings.app_base_url.rstrip("/")
    try:
        flow = _read_flow(request, settings)
        if not code or not state or not hmac.compare_digest(state.encode(), flow.state.encode()):
            raise GoogleSignInError("missing code or state mismatch")
        identity = await google.sign_in(settings, code, flow)
    except (GoogleSignInError, ValueError) as exc:
        logger.warning("google_sign_in_failed", extra={"reason": str(exc)})
        return _finish_google(RedirectResponse(f"{base}/login?error=google", status_code=302))
    except Exception:
        logger.exception("google_sign_in_error")
        return _finish_google(RedirectResponse(f"{base}/login?error=google", status_code=302))

    user = await service.sign_in_with_google(db, identity.subject, identity.email)
    response = _finish_google(RedirectResponse(f"{base}/", status_code=302))
    await _start_session(db, request, response, settings, user)
    logger.info("login_succeeded", extra={"user_id": str(user.id), "method": "google"})
    return response


def _read_flow(request: Request, settings: Settings) -> FlowState:
    raw = request.cookies.get(FLOW_COOKIE)
    data = (
        load_signed(settings.secret_key.get_secret_value(), FLOW_COOKIE_PURPOSE, raw)
        if raw
        else None
    )
    if data is None:
        raise GoogleSignInError("flow cookie missing, expired or tampered with")
    return FlowState.from_dict(data)


def _finish_google(response: RedirectResponse) -> RedirectResponse:
    response.delete_cookie(FLOW_COOKIE, path="/api/v1/auth/google")
    return response
