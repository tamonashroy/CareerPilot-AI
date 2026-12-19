# ADR 0004: Groq as the default AI provider

**Status:** Accepted, 2026-12-19. ADR 0005 makes a local model the default; Groq stays available. Changes decisions 8 and 9 of ADR 0003.

## Context

CV extraction copies facts into a fixed schema. It needs little reasoning, and the Pydantic validation and quote check from ADR 0003 catch bad output whichever model produces it. The product owner doesn't want to pay for an Anthropic key. `CLAUDE.md` allows a second provider when there is a cost reason.

Groq hosts open-weight models, has a free plan, and supports strict JSON-schema output on `openai/gpt-oss-120b`. Its free plan allows 8,000 tokens per minute and 200,000 per day for that model. A five-page CV needs about 14,000 tokens for input and output, so it doesn't fit in one request.

## Decisions

1. **`LLM_PROVIDER` is `groq` (default) or `anthropic`.** Both stay supported, and switching is a change of environment variables.
2. **Default model: `openai/gpt-oss-120b`.** It is a production model on Groq and cheaper there than Qwen 3.8 27B, which is listed as a preview. `GROQ_MODEL` changes it.
3. **Plain `httpx`, no SDK.** It is one POST endpoint and `httpx` is already a dependency.
4. **Long CVs are read in parts.** Each provider states `max_part_chars`. For Groq it follows `GROQ_TOKENS_PER_MINUTE` (6,000 characters at 8,000 tokens). Cuts are made just before a role where possible, and never right after a role's heading. Each part gets the last role of the part before, so a role split across two parts is rejoined. A part whose reply is cut off is halved. At most 16 parts are read.
5. **The provider waits out the per-minute limit**, using Groq's `retry-after`, for up to 3 minutes per call. A wait above 90 seconds means a longer limit, so the run fails with `ai_quota_exceeded`.
6. **Prompt `cv_extract_v2`** adds rules for parts and for null values. **`cv_extract_v3`** limits quotes to one short line, asks for every bullet, and keeps list headings out of skill quotes, because on a real CV the model changed words in long quotes and the quote check then dropped a real role.
7. **The quote check ignores all spacing and a final full stop.** PDFs break lines inside hyphenated words, which made faithful quotes fail. Words and their order must still match.

## Alternatives considered

| Option | Why not |
|---|---|
| Qwen on Groq | Works by changing `GROQ_MODEL`, but it is a preview model and costs more on the paid plan. |
| Groq's paid plan only | Simpler (no splitting), but it needs a payment method. Raising `GROQ_TOKENS_PER_MINUTE` gives the same result later. |
| Claude Haiku 5.5 | Also very cheap, but there is no free plan. It is available with `LLM_PROVIDER=anthropic`. |
| A self-hosted model | Free per call, but needs a GPU wherever the app is deployed. |

## Consequences

- On the free plan a long CV takes a few minutes, and the single worker does nothing else meanwhile, including sending emails. Before other people use the app, move to a paid plan or add a second worker.
- CV text goes to Groq (United States). Groq's documentation says inputs and outputs aren't retained by default but may be logged for up to 30 days for reliability or abuse investigations. Zero Data Retention can be turned on in its console.
- `ai_calls.cost_usd` records Groq's paid prices, so on the free plan it shows what a call would have cost.
- Increment 5 writes documents rather than copying facts. Compare models again then.
