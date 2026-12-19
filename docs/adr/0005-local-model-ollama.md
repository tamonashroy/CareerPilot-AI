# ADR 0005: A local model through Ollama as the default AI provider

**Status:** Accepted, 2026-12-19. Replaces Groq as the default (ADR 0004). Groq and Anthropic stay available.

## Context

The product owner wants to choose the AI provider, and wants the default to be Qwen 2.5 3B on their own machine: no API cost, no daily limit, no CV text leaving it, and packaged with the app for deployment.

In trials on one real CV (16,840 characters, 8 jobs), the 3B model with the prompt written for large models found none of the 8 jobs and presented projects as jobs. It also filled in values the CV doesn't contain, such as skill levels and a degree.

## Decisions

1. **`LLM_PROVIDER` chooses `ollama` (default), `groq` or `anthropic`.** `COMPOSE_PROFILES=${LLM_PROVIDER}` in `.env` starts the Ollama containers only when they're needed.
2. **Ollama runs as a Compose service.** A one-shot `ollama-pull` service downloads `OLLAMA_MODEL` into a named volume on the first start. The port isn't published, because Ollama has no authentication.
3. **The schema constrains the output.** Ollama holds the model to the JSON schema as it writes, including date formats. Its patterns don't support `\d`.
4. **Small models get a short prompt** (`cv_extract_compact_v1`), 2,200 characters of CV at a time, no context from the previous part, no `experience` items for parts without date ranges, and a limit on items per list, because the model can repeat one item until its reply is cut off.
5. **Every value is checked against the CV, for every provider.** Until now only the quote was. Optional values, dates, sentences and bullets that aren't in the CV are removed. A job whose title or employer isn't in the CV is dropped, and so is a school that isn't. A skill's level or date must be in its own quote.
6. **The extraction job may run for an hour** (it was 15 minutes), and Ollama gets 20 minutes to load the model, because a first load from a slow disk took over 5.

## Alternatives considered

| Option | Why not |
|---|---|
| Ollama installed on the host | One more thing to install on every machine. `OLLAMA_BASE_URL` still allows it. |
| Baking the model into an image | An image 2 GB larger, rebuilt for every model change. |
| Qwen 2.5 7B | Better quality, but needs about 5 GB of memory and is much slower on this CPU. `OLLAMA_MODEL` allows it. |

## Consequences

- The trial CV took 15 minutes on a 6-core CPU, and the single worker does nothing else meanwhile, including sending emails. `docker-compose.gpu.yml` adds an NVIDIA GPU; it hasn't been tested.
- Quality is below Groq's GPT-OSS 120B: it found all 8 jobs, but about half the bullets of the longest ones, and no summary. A job split between two parts loses the bullets in the second part. The checks remove invented values but can't notice omissions.
- **Qwen 2.5 3B's licence allows non-commercial use only.** Before the product is sold, switch model. Ollama's library lists Qwen 2.5 1.5B and 7B as Apache 2.0.
- The server needs about 4 GB of memory for the model, plus 7 GB of disk for the Ollama image and model.
