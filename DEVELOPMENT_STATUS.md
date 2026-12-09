# Development status

**Current increment:** 1 (Accounts and isolation) is implemented on the branch `feat/increment-1`, waiting for review and merge. Increment 0 (Foundation) is merged.
**Last updated:** 2026-12-09

## Roadmap "done when" for Increment 1

| Criterion | Result |
|---|---|
| I can create an account and sign in with email | Passed: by hand against the Compose stack, and in the Playwright test. |
| I can sign in with Google | **Blocked (needs Google OAuth credentials).** The full flow passes against a fake Google in tests; it hasn't been tried with real Google. |
| The isolation test passes | Passed (`tests/test_isolation.py`). |

## Features

| Feature | Status |
|---|---|
| Register, verify email, resend verification | Implemented & tested |
| Log in, log out, server-side sessions (14 days idle, 30 days total) | Implemented & tested |
| Forgot and reset password (signs out everywhere) | Implemented & tested |
| Google sign-in (OIDC with PKCE, state, nonce) | Implemented & tested against a fake Google; **blocked (needs Google OAuth credentials)** for a real sign-in |
| CSRF protection (signed double-submit token, Origin check) | Implemented & tested |
| Rate limiting on sign-in, registration and email endpoints | Implemented & tested |
| Roles (`user`, `admin`), `require_role`, admin user list | Implemented & tested |
| `make-admin` and `prune-auth` CLI commands | Implemented & tested |
| `require_feature()` seam with `features` / `user_features` | Implemented & tested |
| Account data export (JSON) | Implemented & tested |
| Account deletion (cascades to everything owned) | Implemented & tested |
| Active sessions list and remote sign-out | Implemented & tested |
| Cross-user isolation (owner-scoped helpers and tests) | Implemented & tested |
| Account emails through the job queue | Implemented & tested, with the console sender only. A real provider is not started (needed before deployment). |
| Sign-in, sign-up, email link, reset and account pages | Implemented & tested (Vitest; Playwright for the main flow; light and dark checked with headless Chromium screenshots) |
| Increment 0 features (settings, logs, errors, headers, probes, migrations, queue, worker, shell, theme, CI) | Implemented & tested |
| Increments 2–7 | Not started |

No features are mocked. Development emails go to the worker's log, by design.

## Latest check results (2026-12-09)

**Backend** (against the Compose database on port 5433, `REQUIRE_DB_TESTS=1`):
- Ruff lint: all checks passed. Ruff format: 64 files already formatted.
- mypy: no issues in 45 source files.
- pytest: 100 passed.
- `alembic check` against a fresh database: no differences between the models and the migrations. Downgrading to 0002 and upgrading again works (also covered by `test_migrations.py`).

**Frontend:**
- ESLint, Prettier and `tsc`: clean.
- Vitest: 37 passed.
- Production build: OK (Vite warns that the bundle is over 500 kB; harmless for now).
- Playwright against the running stack: 1 passed (register → confirm via the emailed link → sign in → sign out → `/account` redirects to sign-in).

**Manual checks against `docker compose up -d --build`:**

| Check | Result |
|---|---|
| Register through the web proxy | 202 |
| Sign in before confirming | 403 `email_not_verified` |
| Confirmation link in `docker compose logs worker`, then verify | 200 |
| Sign in, `GET /auth/me`, list sessions | 200, with the right user and one session |
| Download the export | `Content-Disposition: attachment` |
| Write with `Origin: https://evil.example` | 403 `csrf_failed` |
| `make-admin`, then `GET /admin/users` | Role changed; list returned |
| Six wrong passwords in a row | 401 ×3, then 429 (the earlier two sign-ins count toward the 5-per-minute limit) |
| Delete the account, then `GET /auth/me` | 204, then 401 |

## Known issues

- **Google sign-in hasn't been tried for real.** It needs an OAuth client ID and secret (see README).
- **Per-IP rate limits see the proxy's address in Compose.** All browsers share one address's limits (for example, 5 registrations per hour), and the sessions list shows the proxy's IP. Deployment needs trusted `X-Forwarded-For` handling.
- **No real email provider yet.** Emails, links included, go to the worker's log, and the console sender refuses to run in production.
- **Expired sessions, used links and old rate-limit windows stay in the database** until `python -m app.cli prune-auth` runs. They're ignored once expired. The Increment 7 scheduler can run it daily.
- **`npm audit` reports advisories in dev tooling only** (minimatch and cross-spawn under ESLint). Production dependencies have none. Update ESLint when fixed releases come out.
- **The old copy of the repo inside OneDrive** (`C:\Users\tamon\OneDrive\code\pricepredict\CareerPilot-AI\CareerPilot-AI`) is now out of date and can be deleted. Work happens in `C:\Users\tamon\projects\CareerPilot-AI`.
- From Increment 0, still open: the worker's timeout only interrupts code that awaits (Increment 2 must parse PDFs in a separate process; see ADR 0001); CI runs twice for pull requests; Increment 7's morning digest needs an always-on host.

## Next step

Review and merge the Increment 1 pull request. Then add Google credentials to `.env` and try a real Google sign-in. After that, plan Increment 2 (profile from CV).
