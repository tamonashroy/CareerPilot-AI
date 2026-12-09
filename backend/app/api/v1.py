from fastapi import APIRouter, Depends

from app.account import api as account
from app.admin import api as admin
from app.auth import api as auth
from app.auth.csrf import verify_csrf
from app.profile import api as profile

# Every unsafe request under /api/v1 needs a valid CSRF token.
router = APIRouter(prefix="/api/v1", dependencies=[Depends(verify_csrf)])
router.include_router(auth.router)
router.include_router(account.router)
router.include_router(admin.router)
router.include_router(profile.router)
