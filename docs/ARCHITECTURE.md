# Architecture

CareerPilot AI is a modular monolith: one backend codebase, run as an API process and a worker process, sharing one PostgreSQL database. This page describes what exists today. Feature modules are added in the increment that needs them.

```mermaid
flowchart LR
    browser[Browser] --> web["web<br/>Vite dev server + React app"]
    web -- "proxies /api, /health, /ready" --> api["api<br/>FastAPI"]
    cli["CLI<br/>app.cli"] -- "make-admin, prune-auth, jobs" --> db
    api -- "accounts, sessions, enqueue emails" --> db[("db<br/>PostgreSQL 16 + pgvector")]
    worker["worker<br/>app.queue.worker"] -- "claim, complete, reclaim" --> db
    worker -- "account emails" --> email["EmailSender<br/>console in development"]
    api -- "CV originals" --> storage[("Storage<br/>local disk volume")]
    worker -- "read CV, save text" --> storage
    worker -- "parse in a child process" --> parser["app.profile.parse<br/>pypdf, python-docx"]
    worker -- "structured extraction" --> claude["LLMProvider<br/>Ollama, Groq or Anthropic"]
    api -- "OpenID Connect" --> google["Google"]
    migrate["migrate<br/>one-shot Alembic"] -- schema --> db
```

## Processes (Docker Compose)

| Service | Role |
|---|---|
| `db` | PostgreSQL 16 with pgvector available. Data lives in a named volume. |
| `migrate` | Runs `alembic upgrade head` once and exits. `api` and `worker` wait for it to succeed. |
| `api` | FastAPI app (`app.asgi:app`). Writes uploaded CVs to the `cv-storage` volume. |
| `worker` | Polls the job queue and runs one job at a time. Shares the `cv-storage` volume with `api`. |
| `ollama` | Runs the local AI model. Starts only with `LLM_PROVIDER=ollama`. Not published. |
| `ollama-pull` | Downloads the model into a volume once, then exits. |
| `web` | Vite dev server for the React app. There's no production frontend image yet. |

All published ports bind to `127.0.0.1`.

## Backend layout

| Path | Contents |
|---|---|
| `app/core/` | Settings, JSON logging, middleware, error format |
| `app/db/` | Declarative base, timestamps, async engine and sessions |
| `app/db/owned.py` | `OwnedMixin` and the owner-scoped query helpers every user-owned table uses |
| `app/api/` | `/health`, `/ready`, and the `/api/v1` router, which applies the CSRF check |
| `app/auth/` | Users, sessions, CSRF, rate limits, emailed tokens, Google sign-in, and the auth endpoints |
| `app/account/` | The signed-in user's sessions, data export and account deletion |
| `app/admin/` | Admin-only endpoints (`require_role("admin")`) |
| `app/features/` | The `features` tables and the `require_feature()` dependency |
| `app/email/` | The `EmailSender` interface and the development console sender |
| `app/queue/` | Job model, queue service, handlers, worker |
| `app/storage/` | The `Storage` interface and its local-disk implementation |
| `app/ai/` | `LLMProvider` (Ollama by default, Groq, Anthropic, and a test-only mock), `run_structured()` with validation and one retry, pricing, `ai_calls` log, versioned prompts in `prompts/` |
| `app/profile/` | CV upload checks, the parser child process, the `cv.extract` job, facts, skill links, versions and their endpoints |
| `app/cli.py` | Operator commands: `make-admin`, `prune-auth`, and the sample job |
| `alembic/` | Migrations |

## Request handling

Middleware runs in this order, outermost first:

1. **Secure headers:** added to every response, including error responses.
2. **Correlation ID:** takes a valid `X-Request-ID` or generates one, adds it to the response and every log line, logs the request, and turns unhandled exceptions into a clean 500.
3. **CORS:** only origins in `CORS_ALLOWED_ORIGINS` are allowed. In development the list is empty, because the Vite proxy makes API calls same-origin.

Inside `/api/v1`, every POST, PUT, PATCH and DELETE must pass the CSRF check (see below).

All errors use the format `{"error": {"code", "message", "details"}}`. Logs are JSON, with sensitive fields and URL credentials redacted. Exception messages and query strings are left out because they can contain user data.

## Accounts and sessions

See [ADR 0002](adr/0002-authentication-design.md) for the reasons behind these rules.

- **Who's asking:** the `cp_session` cookie (HttpOnly, SameSite=Lax) holds a random token; only its SHA-256 is stored in `user_sessions`. `get_current_user` resolves it on each request. No endpoint takes a user ID from the client for the caller's own data.
- **CSRF:** the `cp_csrf` cookie holds a token signed with `SECRET_KEY` and bound to the session. The web app echoes it in `X-CSRF-Token`; a foreign `Origin` is refused.
- **Isolation:** user-owned tables use `OwnedMixin` (`owner_id`, `ON DELETE CASCADE`) and are read and written only through `select_owned`, `get_owned` and `delete_owned`. Another user's row looks like a missing one (404). `tests/test_isolation.py` holds a cross-user test for each user-owned resource.
- **Emails:** the API queues an `auth.email` job holding only the kind of email and the user ID. The worker creates the single-use token and sends the link, with the token in the URL fragment.
- **Rate limits:** fixed windows in `rate_limit_buckets`, on sign-in, registration and the email-sending endpoints.
- **Features and roles:** `require_feature("key")` checks `features` and per-user `user_features` (all on in the MVP). `require_role(Role.ADMIN)` guards `/api/v1/admin`.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant W as Worker
    B->>A: POST /auth/register
    A->>A: create user (unverified), queue auth.email
    A-->>B: 202 (same answer if the email exists)
    W->>W: create token, send link /verify-email#token=…
    B->>A: POST /auth/verify-email {token}
    B->>A: POST /auth/login
    A-->>B: Set-Cookie cp_session, cp_csrf
```

## Profile and CV extraction

See [ADR 0003](adr/0003-profile-and-ai.md) for the reasons behind these rules.

- **Facts:** `profile_facts` holds every section. `data` is validated by the section's Pydantic model; `source` is `cv`, `manual` or `voice`, and `status` is `extracted` or `confirmed`. Only confirmed facts count as the profile. Manual entries are confirmed on creation.
- **Versions:** every change to the confirmed profile writes a full snapshot to `profile_versions` in the same transaction (`profile.service._record_version`).
- **Skill evidence:** `profile_fact_links` connects a confirmed skill to the confirmed facts that support it.
- **Untrusted input:** the request checks the size (10 MB) and the type by magic bytes. Everything else (encryption, corruption, scanned images) is detected by the parser, which runs in a child process with a timeout and a memory limit. The CV text reaches the AI only inside a `<cv_document>` data block.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant W as Worker
    participant P as Parser process
    participant C as Claude
    B->>A: POST /profile/cv (multipart)
    A->>A: size + magic-byte check, store original, queue cv.extract
    A-->>B: 202 document (run queued)
    W->>P: parse(pdf|docx) with timeout
    P-->>W: text, or password_protected / file_corrupted / no_text
    W->>C: system prompt + <cv_document>text</cv_document>, JSON schema
    C-->>W: JSON
    W->>W: Pydantic validation (one retry with errors), drop items whose quote isn't in the CV
    W->>W: replace this CV's unreviewed facts in one transaction
    B->>A: GET /profile/cv/{id} (polling) → review screen
    B->>A: POST /profile/facts/confirm → new profile version
```

## Job queue

Jobs live in the `background_jobs` table. `enqueue` joins the caller's transaction, so a job commits together with the change that created it.

```mermaid
stateDiagram-v2
    [*] --> queued: enqueue (unique idempotency key)
    queued --> running: claim (SKIP LOCKED, sets lease)
    running --> succeeded: handler returns
    running --> queued: error or timeout, attempts left (backoff)
    running --> queued: lease expired, attempts left (reclaim)
    running --> failed: PermanentJobError or unknown job type
    running --> dead: no attempts left
    succeeded --> [*]
    failed --> [*]
    dead --> [*]
```

- Handlers run outside the claim transaction, so no database transaction stays open during a long job.
- A lease lasts for the job's timeout plus a grace period. If a worker crashes, the job is reclaimed once the lease expires.
- Finishing a job only succeeds if `id`, `locked_by` and `attempts` still match, so a stale worker can't overwrite a newer attempt.
- Jobs run at least once, so handlers must be idempotent.
- On SIGTERM, the worker finishes its current job and then exits.

## Frontend

React, TypeScript, Vite, Tailwind and shadcn/ui-style components, with React Router and TanStack Query. `src/lib/api.ts` is the single API client: it validates responses with Zod and turns every failure into an `ApiError`. Writes send the CSRF token from the `cp_csrf` cookie, fetching one first if needed and retrying once if it's stale. `useSession()` holds the signed-in user, and route guards send visitors to sign-in or to their profile. Pages: sign-in, sign-up, email confirmation, forgot and reset password, profile (`/profile`: confirmed facts with inline add, edit, delete and skill evidence), CV import (`/profile/import`: upload, and status that updates while a CV is read), review (`/profile/review`: each extracted fact beside its CV passage), history (`/profile/history`), account (sessions, data export, deletion), and System status at `/status`.

## CI

GitHub Actions runs three jobs on every push and pull request: `backend` (Ruff, mypy, pytest on real PostgreSQL), `frontend` (ESLint, Prettier, `tsc`, Vitest, build) and `compose-smoke` (builds and starts the full stack, runs the sample job, then runs the Playwright flows (sign-up and sign-in; building a profile by hand), reading verification links from the worker's log).

See [ADR 0001](adr/0001-stack-choices.md) for why these choices were made.
