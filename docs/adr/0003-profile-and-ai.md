# ADR 0003: Profile facts, CV parsing and the AI layer

**Status:** Accepted, 2026-12-10. ADRs 0004 and 0005 add Groq and Ollama; Ollama is the default provider.

## Context

Increment 2 turns an uploaded CV into a structured profile that the user checks fact by fact. `CLAUDE.md` sets the rules: only `confirmed` facts may be used later; every fact carries a `source` and a `status`; CVs are untrusted data; AI output is validated against a Pydantic schema, retried once, and must never change confirmed data when it fails; and expensive work never runs inside an HTTP request. ADR 0001 adds that CPU-bound parsing must run in a separate process. Increments 4 and 5 will need stable fact IDs to trace every generated claim back to its evidence.

## Decisions

1. **New dependencies:** `anthropic` (the official SDK), `pypdf`, `python-docx`, and `python-multipart` (which FastAPI needs for uploads). pdfplumber isn't included. It gets added only if pypdf's text order fails on real CVs.
2. **One `profile_facts` table for every section** (summary, experience, skill, project, education, certification). Each row has a `data` JSONB column, validated by a Pydantic model for its section, plus `source`, `status`, `source_text` and the CV it came from. Every fact gets the same kind of ID, which is what claim-to-fact tracing needs.
3. **Status stays `extracted` or `confirmed`.** Discarding a fact deletes the row. A fact the user types in is theirs already, so it's created `confirmed` with `source=manual`.
4. **Versions are full snapshots.** Any change to the confirmed profile (confirming, editing or deleting a confirmed fact, or changing a skill's links) writes the next `profile_versions` row in the same transaction. The row holds every confirmed fact and link. A per-owner advisory lock keeps version numbers gapless. Edits to unreviewed facts create no version.
5. **Skill evidence is a link table.** `profile_fact_links` connects a confirmed skill to confirmed experience, project, education or certification facts. Both sides cascade on delete.
6. **Parsing runs in a child process.** The worker runs `python -m app.profile.parse` with a 60-second timeout, kills it on overrun, and on Linux caps its memory at 1 GB. Parsing returns clear error codes: `password_protected` (PDFs that only restrict editing still open), `file_corrupted`, `no_text` (scanned images), `too_many_pages` and `too_long`. The upload request itself only checks the size and the file type, using magic bytes.
7. **The extracted text is stored once.** It goes to storage next to the untouched original, so retries and re-runs don't parse again. Files live behind a `Storage` interface (local disk now). Keys are `{owner_id}/{uuid}`, which lets account deletion remove a whole folder.
8. **AI calls go through `LLMProvider`.** It has two implementations: `AnthropicProvider`, and a deterministic `MockProvider` that is refused unless `APP_ENV=test`, so development never shows invented data. `run_structured()` validates the reply with Pydantic. On failure it retries once, sending back the validation errors without any input values, then raises. Every attempt is logged to `ai_calls`: model, prompt version, tokens, cost, latency and status, never prompt or reply text.
9. **Anthropic settings:** `claude-opus-5-5` (configurable with `ANTHROPIC_MODEL`), structured outputs (`output_config.format` with a JSON schema from the Pydantic model via `anthropic.transform_schema`), effort `medium`, and the server-side refusal fallback (`fallbacks: "default"`). Refusals and truncated replies are permanent failures. Rate limits, network errors and 5xx errors are retried by the queue (3 attempts).
10. **Prompts are versioned files** in `app/ai/prompts/` (`cv_extract_v1.md`). The CV text goes only in the user message, inside a `<cv_document>` block. A closing tag inside the CV is neutralised. The system prompt says the block is data, not instructions.
11. **The quote check.** Every extracted item must carry `source_text`, a passage copied from the CV. Items whose passage doesn't appear in the CV text are dropped and counted. The comparison ignores case, whitespace, and quote, dash and bullet styles. This catches invented facts that pass schema validation.
12. **One unfinished run per CV.** A partial unique index enforces it. The job replaces only that CV's unreviewed facts, in one transaction at the very end, and skips runs that have already finished, which makes it idempotent. If every attempt crashes, the API marks the run failed when it next reads it, so the UI never waits forever.

## Alternatives considered

| Option | Why not |
|---|---|
| A table for each section | Six times the CRUD code, and Increment 5 would need a polymorphic reference to cite facts. |
| Storing diffs instead of snapshots | Smaller, but reading an old version means replaying history. Snapshots are small (one profile) and make "which profile did this document use" a single lookup. |
| A `discarded` status | It keeps rows nobody uses, and `CLAUDE.md` defines only `extracted` and `confirmed`. |
| Parsing with a thread or `ProcessPoolExecutor` | A thread can't be killed. A pool's workers outlive a hung task and need their own cleanup. A child process per CV is simple, isolated and killable. |
| Sending the PDF to Claude as a document block | It would skip local parsing, but the quote check needs our own copy of the text, and so does the review screen. It also sends the binary file to the provider. Worth revisiting for scanned CVs. |
| Tool use to get JSON back | Structured outputs gives the same guarantee with less code, and forced tool choice isn't available on the current models. |

## Consequences

- Real extraction needs `ANTHROPIC_API_KEY`. Without it, uploads still work, the run fails with `ai_not_configured`, and manual entry covers everything.
- A failed or bad extraction can never change the confirmed profile. The worst case is a set of unreviewed facts the user discards.
- Two-column PDFs may come out in a jumbled order. The quote check keeps that from producing invented facts, but the AI may find fewer of them.
- On Windows (native development), the child process has a timeout but no memory limit.
- `ai_calls` rows keep their cost data after an account is deleted (`owner_id` becomes NULL), so the daily cost totals planned for Increment 7 stay correct.
