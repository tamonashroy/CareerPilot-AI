# ADR 0002: Authentication design

**Status:** Accepted, 2026-12-09

## Context

Increment 1 adds accounts: email and password, email verification, password reset, Google sign-in, sessions, roles, and per-user isolation. `CLAUDE.md` asks for server-side sessions in HTTP-only cookies, argon2, CSRF protection, rate limiting on auth endpoints, and no new infrastructure without a measured need. Several choices weren't fixed by those rules.

## Decisions

1. **Passwords: argon2id through `argon2-cffi`**, with its default parameters. Hashes are upgraded at sign-in when the parameters change. Passwords must be 12 to 128 characters, with no composition rules. Hashing runs in a thread, so it doesn't block the event loop.
2. **Sessions: a random 32-byte token in the `cp_session` cookie** (HttpOnly, SameSite=Lax, Secure in production). Only its SHA-256 is stored. Sessions end after 14 days idle or 30 days in total. Signing in replaces the browser's previous session, and a password reset ends them all. Lax rather than Strict, because the cookie must arrive when Google redirects back.
3. **CSRF: a signed double-submit token.** The `cp_csrf` cookie holds `nonce.HMAC(SECRET_KEY, session-hash.nonce)`, and every unsafe request under `/api/v1` must echo it in `X-CSRF-Token`. Binding it to the session means a token from before sign-in stops working afterwards. A foreign `Origin` header is refused outright. Sign-in and registration are covered too, which prevents login CSRF.
4. **Rate limits: fixed windows counted in PostgreSQL** (`rate_limit_buckets`). Each hit commits in its own transaction, so failed sign-ins count even though the request fails. Keys are hashes, so the table holds no emails or IP addresses.
5. **No account enumeration.** Registration, resending verification and forgot-password always answer 202 with the same body. Registering an existing address emails its owner instead. Sign-in reports an unverified email only after the password is correct, and hashes a dummy password for unknown accounts so timing doesn't leak.
6. **Emails go through the job queue.** The payload holds only the kind of email and the user ID. The handler creates the single-use token and replaces any older unused one, so no secret sits in the queue table. Links carry the token in the URL fragment (`#token=…`), which browsers never send to servers or in `Referer` headers. `EmailSender` is an interface; development logs emails to the console, and production refuses to send until a provider is added.
7. **Google: a small hand-written OpenID Connect client** using `httpx` and `PyJWT[crypto]`: authorization code with PKCE, state and nonce, kept in a 10-minute signed cookie. The ID token's signature is checked against Google's published keys, along with issuer, audience, expiry, nonce and `email_verified`. It's enabled only when `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set.
8. **Linking Google to an existing account.** A Google identity with a verified email that matches an account is linked to it. If that account was never verified, its password, sessions and tokens are removed first. Otherwise someone could register a victim's address in advance and keep a way in after the victim signs in with Google.
9. **Isolation: `OwnedMixin` and owner-scoped helpers.** Every user-owned table has `owner_id` with `ON DELETE CASCADE`. Reads and writes go through `select_owned`, `get_owned` and `delete_owned`, using the user from the session. Someone else's row returns 404, exactly like a missing one. Deleting an account deletes everything it owns through the foreign keys.
10. **The features seam.** `features` holds each feature's default and `user_features` holds per-user overrides; `require_feature("key")` guards an endpoint. Data export is the first guarded feature. Every feature is on by default.
11. **Admin bootstrap through the CLI.** `python -m app.cli make-admin --email …` promotes an account that already exists. There's no default admin account.

## Alternatives considered

| Option | Why not |
|---|---|
| JWTs in cookies or local storage | They can't be revoked one by one without a server-side list, which is a session table anyway. Tokens in local storage can be read by any injected script. |
| Authlib or another OAuth library | It would cover far more than one provider needs. The flow is about 150 lines that we test end to end against a fake Google. Worth revisiting when Microsoft or GitHub sign-in arrives. |
| Redis or in-memory rate limiting | Redis is ruled out until there's a measured need. In-memory counters reset on restart and aren't shared between processes. |
| Plain double-submit CSRF, or relying on SameSite alone | An unsigned token can be planted by a sibling subdomain. SameSite doesn't stop requests from the same site, and older browsers ignore it. |
| Email verification links with the token in the query string | Query strings end up in server, proxy and analytics logs, and in `Referer` headers. |

## Consequences

- **`SECRET_KEY` is required.** Changing it invalidates CSRF tokens and Google sign-ins in progress, but not sessions.
- **Per-IP limits see the connecting socket.** In Compose that's the Vite proxy, so all browsers share one IP's limits. Deployment needs trusted proxy headers (`X-Forwarded-For` from a known proxy only).
- **Expired sessions, used tokens and old rate-limit windows stay in the database until pruned.** They're ignored when expired. `python -m app.cli prune-auth` removes them; the scheduler in Increment 7 can run it daily.
- **Development emails, links included, appear in the worker's log.** The console sender refuses to run in production, so a real provider must be added before deployment.
- Every future user-owned table must use `OwnedMixin`, the owner-scoped helpers, and a cross-user test in `tests/test_isolation.py`.
