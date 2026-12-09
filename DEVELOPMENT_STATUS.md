# Development status

**Current increment:** 0 (Foundation) is complete and merged (PR #1). PR #2 then moved the local database to host port 5433.
**Last updated:** 2026-12-09

## Roadmap "done when" for Increment 0

| Criterion | Result |
|---|---|
| `docker compose up` starts everything | Passed in CI on Linux, and on the development PC (Windows, Docker 29.9.2) on 2026-12-09. |
| `/health` returns OK | Passed in CI and on the development PC. |
| The sample job runs | Passed in CI and on the development PC. |
| CI is green | Passed on `main` after both merges. |

## Features

| Feature | Status |
|---|---|
| Settings from the environment | Implemented & tested |
| JSON logs with redaction and correlation IDs | Implemented & tested |
| Error format, including clean 500s | Implemented & tested |
| Secure headers and CORS allowlist | Implemented & tested |
| `/health` and `/ready` | Implemented & tested |
| Alembic migrations, including downgrade | Implemented & tested |
| PostgreSQL 16 + pgvector in Compose | Implemented & tested |
| Job queue: idempotency, claiming, backoff, timeout, reclaim, fencing, final states | Implemented & tested |
| Worker loop and sample job | Implemented & tested |
| Worker stopping cleanly on SIGTERM | Implemented & tested (stop logic in unit tests; manually checked with `docker compose stop worker`, which exited 0 after logging `worker_stopped`) |
| Worker surviving a database outage | Implemented & tested (manual check on the development PC) |
| Sample job CLI | Implemented & tested |
| React shell, routing and 404 page | Implemented & tested |
| System status page | Implemented & tested |
| Theme toggle | Implemented & tested (behaviour in unit tests; light and dark appearance checked with headless Edge screenshots) |
| API client | Implemented & tested |
| CI workflow | Implemented & tested |
| Rate limiting and CSRF | Not started (Increment 1, with auth) |
| Increments 1–7 | Not started |

No features are mocked, and none are blocked by credentials yet.

## Latest check results

### Manual checks on the development PC (2026-12-09)
`docker compose up -d --build` with the full stack running:

| Check | Result |
|---|---|
| All services start; `migrate` exits 0 | Passed |
| `GET /health`, `GET /ready` | 200, 200 |
| Web app at `localhost:5173`, and `/ready` through its proxy | 200, 200 |
| `GET /nope` on the API | 404 with the standard error format and an `X-Request-ID` |
| `enqueue-sample` then `job-status` | `succeeded` on attempt 1, result `{"echo": "hello"}` |
| `docker compose stop db` | `/ready` 503 (`database: unavailable`), `/health` still 200, worker kept running |
| `docker compose start db` | `/ready` back to 200 |
| `docker compose stop worker` | Logged `worker_stopped`, exit code 0 |
| Screenshots in headless Edge | Status page all OK in light and dark; `/nope` shows the 404 page |

The theme follows the system setting until it's toggled. The toggle and its saved choice are covered by unit tests, not by a manual click-through.

### Automated checks (2026-12-09)
Backend checks were run against the Compose database on port 5433 with `REQUIRE_DB_TESTS=1`:
- Ruff lint and format: clean
- mypy: no issues in 20 source files
- pytest: 48 passed

The frontend was last checked locally on 2026-11-05 (ESLint, Prettier and `tsc` clean; 16 Vitest tests passed; build OK), and in CI on every push since.

## Known issues

- **The repo is inside OneDrive.** `frontend/node_modules` is in the synced folder, and a future `.env` with real secrets would be uploaded too. Move the repo before Increment 1.
- **A local PostgreSQL 14 service uses port 5432** on the development PC, which is why Compose publishes the database on 5433.
- **The worker's timeout only interrupts code that awaits.** Increment 2 must run PDF parsing in a separate process (see ADR 0001).
- **CI runs twice for pull requests** (once for the push, once for the PR). This is harmless but uses double the minutes.
- **Roadmap gap:** Increment 7's unattended morning digest needs an always-on host, but deployment is in the post-MVP backlog. Decide this before Increment 7.

## Next step

Move the repo out of OneDrive, then plan Increment 1 (accounts and isolation). Increment 1 needs a Google OAuth client ID and secret.
