# CareerPilot AI

CareerPilot AI will help a job seeker build a verified profile from their CV, find relevant jobs from permitted sources, see how well each one matches, generate tailored documents using only confirmed facts, and track each application.

**Current state:** the foundation (Increment 0), accounts (Increment 1) and the profile (Increment 2) exist. You can sign up and sign in with email or Google, upload a CV, have AI draft your profile from it, review each fact against the CV passage it came from, edit everything by hand, and browse your profile's version history. Jobs, matching and documents aren't built yet. See [DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) and [docs/ROADMAP.md](docs/ROADMAP.md).

## Quick start

You need Docker Desktop with the WSL2 backend (or Docker Engine with Compose v2).

```sh
docker compose up --build
```

No `.env` file is needed for local use. To override a setting, copy `.env.example` to `.env`.

| What | Where |
|---|---|
| Web app | http://localhost:5173 |
| API docs | http://localhost:8000/docs |
| Liveness / readiness | http://localhost:8000/health, http://localhost:8000/ready |

### Create your account

1. Open http://localhost:5173 and choose **Create an account**.
2. There's no real email provider yet, so the confirmation email goes to the worker's log. Find the link with:

   ```sh
   docker compose logs worker | grep verify-email
   ```

3. Open the link, then sign in.
4. To make your account an admin:

   ```sh
   docker compose exec api python -m app.cli make-admin --email you@example.com
   ```

Password-reset links appear in the same log. To clear out expired sessions and used links, run `docker compose exec api python -m app.cli prune-auth`.

### Google sign-in (optional)

Create an OAuth client of type "Web application" in Google Cloud Console, with the authorised redirect URI `http://localhost:5173/api/v1/auth/google/callback`. Put its ID and secret in `.env` as `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`, then run `docker compose up -d`. A **Continue with Google** button appears on the sign-in page.

### Import your CV

`LLM_PROVIDER` in `.env` chooses the AI that reads CVs. Change it, then run `docker compose up -d --remove-orphans`.

| `LLM_PROVIDER` | Runs | Needs | Long CV |
|---|---|---|---|
| `ollama` (default) | Qwen 2.5 3B in a container on this machine. Free and private. | About 4 GB of free memory and 7 GB of disk | About 15 minutes on a CPU |
| `groq` | GPT-OSS 120B, hosted. Better results. Has a free plan. | `GROQ_API_KEY` | 1–2 minutes |
| `anthropic` | Claude, hosted. Paid. | `ANTHROPIC_API_KEY` | Not measured |

`.env` must also contain `COMPOSE_PROFILES=${LLM_PROVIDER}`, as in `.env.example`, or the Ollama containers won't start. The first start downloads the model (about 2 GB): `docker compose logs -f ollama-pull` shows progress. With an NVIDIA GPU, add `-f docker-compose.yml -f docker-compose.gpu.yml` after `docker compose` (untested).

Qwen 2.5 3B is licensed for non-commercial use only. See ADR 0005 before selling the product.

Then open **Profile → Import a CV**, upload a PDF or .docx (up to 10 MB), and wait for **Done**. On **Review**, check each fact against its passage from the CV, then confirm, edit or discard it. Nothing joins your profile until you confirm it. Without a working provider, uploads still work but the extraction fails with a clear message, and you can add everything by hand on the Profile page.

Uploaded originals and their extracted text live in the `cv-storage` Docker volume. `docker compose down -v` deletes them along with the database.

### Try the job queue

From a second terminal:

```sh
docker compose exec api python -m app.cli enqueue-sample --message "hello"
docker compose exec api python -m app.cli job-status <job_id>
```

The job should show `"status": "succeeded"` and `"result": {"echo": "hello"}`.

To stop everything, run `docker compose down`. Adding `-v` also deletes the local database.

The containers don't mount your source code, so run `docker compose up --build` again after a change, or use the native setup below for hot reload.

## Developing without containers

You need [uv](https://docs.astral.sh/uv/) and Node 26. PostgreSQL can still run in Compose with `docker compose up -d db`. It's published on `localhost:5433`, not the usual 5432, so it doesn't clash with a PostgreSQL already installed on your machine.

If the repo is inside a synced folder such as OneDrive, set `UV_PROJECT_ENVIRONMENT` to a path outside it first, so the virtual environment doesn't sync.

**Backend** (from `backend/`, with `DATABASE_URL` set as in `.env.example`):

```sh
uv sync
uv run alembic upgrade head
uv run uvicorn app.asgi:app --reload
uv run python -m app.queue.worker
```

**Frontend** (from `frontend/`):

```sh
npm ci
npm run dev
```

## Checks

These are the same checks CI runs.

**Backend** (from `backend/`):

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy app
uv run pytest
```

Database tests need PostgreSQL with pgvector and use `TEST_DATABASE_URL`. They skip if it's unreachable, unless `REQUIRE_DB_TESTS=1` is set, which makes them fail instead.

**Frontend** (from `frontend/`):

```sh
npm run lint
npm run format:check
npm run typecheck
npm test
npm run build
```

**End-to-end** (from `frontend/`, with the stack running through `docker compose up -d --build`):

```sh
npx playwright install chromium   # once
npm run test:e2e
```

Registration is limited to 5 per hour per IP address, and in Compose every browser shares the proxy's address. If repeated local runs hit the limit, clear it with `docker compose exec db psql -U careerpilot -c "TRUNCATE rate_limit_buckets"`.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Roadmap](docs/ROADMAP.md)
- [Decision records](docs/adr/)
- [Development status](DEVELOPMENT_STATUS.md)
