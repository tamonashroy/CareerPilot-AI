# Development status

**Current increment:** 2 (Profile from CV) is built on branch `feat/increment-2`, not yet merged. Real AI extraction works with a local model (Ollama, the default) and with Groq. Increments 0 and 1 are merged.
**Last updated:** 2026-12-19

## Roadmap "done when" for Increment 2

| Criterion | Result |
|---|---|
| I can upload my CV and end with a confirmed profile I trust | **Partly done.** Upload, parsing, review, confirm, manual entry and versions all work against the Compose stack. The product owner's real CV has been extracted with Groq and with the local model, but not yet reviewed and confirmed. |

## Features

| Feature | Status |
|---|---|
| CV upload (PDF/DOCX, magic-byte type check, 10 MB limit, duplicate upload returns the first) | Implemented & tested |
| Original kept untouched and downloadable | Implemented & tested |
| Text extraction in a child process (timeout; 1 GB memory limit on Linux) | Implemented & tested |
| Clear rejection of password-protected, corrupted, scanned (no text) and oversized files | Implemented & tested |
| `cv.extract` background job (idempotent, one active run per CV, retries transient AI errors) | Implemented & tested |
| Choice of AI provider with `LLM_PROVIDER` (Ollama, Groq, Anthropic) | Implemented & tested |
| AI extraction with a local model (default, Ollama with Qwen 2.5 3B, packaged in Compose) | Implemented & tested, also with a real CV on a CPU |
| Ollama on an NVIDIA GPU (`docker-compose.gpu.yml`) | Implemented, untested |
| Values not found in the CV are removed from extracted facts | Implemented & tested |
| AI extraction with Groq (GPT-OSS 120B, strict JSON schema, waits out rate limits) | Implemented & tested, also against the real API with a real CV |
| AI extraction with Claude (`LLM_PROVIDER=anthropic`) | Implemented, untested: no successful real extraction yet |
| Long CVs read in parts, with split roles rejoined | Implemented & tested |
| Validation, one retry with the errors, clean failure that leaves the profile unchanged | Implemented & tested |
| Quote check: drops extracted facts whose source passage isn't in the CV | Implemented & tested |
| AI call log (`ai_calls`: model, prompt version, tokens, cost, latency) | Implemented & tested |
| Review screen: fact beside its CV passage; confirm, edit, discard, confirm a whole section | Implemented & tested |
| Manual add/edit/delete for every section | Implemented & tested |
| Skills: name, proficiency, last used, links to supporting experience/projects/education/certifications | Implemented & tested |
| Profile versions (full snapshot on every confirmed change) and history page | Implemented & tested |
| Profile in the account export; account deletion removes profile rows and stored files | Implemented & tested |
| Cross-user isolation for CVs, files, facts, links and versions | Implemented & tested |
| `cv_import` feature flag on upload and re-run (`require_feature`) | Implemented & tested |
| Google sign-in with real credentials | Implemented & tested; the product owner has signed in with a real Google account |
| Increments 0–1 features | Implemented & tested (see git history for details) |
| Increments 3–7 | Not started |

Nothing in development shows mocked data: `LLM_PROVIDER=mock` is refused unless `APP_ENV=test`.

## Latest check results

**2026-12-19, after adding Groq and then Ollama:** Ruff and mypy clean, pytest **180 passed** (Groq), then **193 passed** (Ollama), frontend lint and `tsc` clean, Vitest **53 passed**. Playwright and the manual checks below were not re-run.

Real CV (16,840 characters, 3 parts) on Groq's free plan: the last two trial runs with the final prompt and splitting found all 8 roles with their bullets, and the quote check dropped nothing (59 and 66 facts). Skills found outside the CV's skills list vary between runs. 

The same CV with the local model, through the app: 61 facts in 14 min 42 s on a 6-core CPU. It found all 8 jobs, 40 skills, 6 certifications and 2 degrees, but about half the bullets of the longest jobs and no summary. Groq hasn't been re-run since the value checks were added.

**2026-12-10:**

**Backend** (against the Compose database on port 5433, `REQUIRE_DB_TESTS=1`):
- Ruff lint: all checks passed. Ruff format: 87 files already formatted.
- mypy: no issues in 60 source files.
- pytest: **156 passed** (100 before this increment; 56 new across parsing, AI service, extraction, facts/versions and isolation).
- `alembic check` on a fresh database: no differences between the models and the migrations. The 0004 downgrade and upgrade are covered by `test_migrations.py`.

**Frontend:**
- ESLint, Prettier and `tsc`: clean.
- Vitest: **53 passed** (15 new profile-page tests, plus a filename-parsing test).
- Production build: OK. `npm audit --omit=dev`: 0 vulnerabilities.
- Playwright against the rebuilt stack: **2 passed** (sign-up and sign-in; building a profile by hand with skill evidence and history).
- Light and dark themes checked with headless Chromium screenshots of the profile and import pages.

**Manual checks against `docker compose up -d --build`** (scripted with httpx through the web proxy):

| Check | Result |
|---|---|
| Upload a text file named `cv.pdf` | 422 `file_type_unsupported` |
| Upload an 11 MB file | 413 `file_too_large` |
| Upload a password-protected PDF | 202, then the run fails with `password_protected` and a clear message |
| Upload a valid PDF with no API key | 202, then the run fails with `ai_not_configured` |
| Download the original | Bytes identical to the upload |
| Write with `Origin: https://evil.example` | 403 `csrf_failed` |
| Delete the account | 204; the owner's folder in the `cv-storage` volume is gone |

## Known issues

- **Groq's free plan allows 200,000 tokens a day**, about 10 reads of a long CV. After that a run fails with `ai_quota_exceeded`.
- **The AI can miss facts.** The quote check catches invented facts, not omissions, so compare the review page with the CV.
- **`test_failed_logins_are_limited_per_account` can fail** if it runs across a minute boundary, when the login limit's window resets. It passes on a re-run.
- **The local model misses bullets and the summary**, and a year given alone can be filled in as both start and end date. Review carefully, or use Groq.
- **The local model takes about 15 minutes for a long CV**, and the worker sends no emails meanwhile (ADR 0005).
- **Qwen 2.5 3B's licence is non-commercial.** Change model before selling the product.
- **Groq's free plan is slow for long CVs.** At 8,000 tokens per minute a long CV takes a few minutes, and the worker sends no emails meanwhile (ADR 0004).
- **pypdf may jumble two-column PDF layouts.** The quote check stops that from producing invented facts, but fewer facts may be found. Try pdfplumber only if a real CV shows the problem.
- **Re-running extraction replaces that CV's unreviewed facts**, including edits made to them without confirming. The UI warns before re-running.
- **The parser's memory limit applies only on Linux.** Native Windows development has the timeout only.
- **The registration rate limit (5 per hour per IP) is shared by every browser behind the Compose proxy**, which also affects local Playwright runs. From Increment 1, still open: trusted `X-Forwarded-For` handling is needed before deployment.
- **No real email provider yet.** Emails go to the worker's log.
- From earlier increments, still open: expired sessions and used links stay until `prune-auth` runs; `npm audit` advisories are in dev tooling only; CI runs twice for pull requests; the Increment 7 digest needs an always-on host.

## Next step

1. Use **Read again** on the real CV, then review and confirm its facts. Record any prompt problems here.
2. Merge `feat/increment-2`, then plan Increment 3 (Jobs in).
