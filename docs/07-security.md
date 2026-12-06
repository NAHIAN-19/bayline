# 07. Security

Principle: secure by default; never trust client input; fail closed; the database enforces what it can.

## Authentication and authorization (ADR-007)
- Humans: SimpleJWT. Access 10 min, claims `sid` (session) and `tv` (token_version) and no role, no email. Each request is verified (signature,
  pinned algorithm, `iss`/`aud`, expiry) and then checked against the database in ONE query: the session row exists, the user is active,
  `token_version` matches; the role is read from that row. Revocation is therefore immediate (ADR-007). It also reaches the live stream: the WebSocket ticket names the session, admission re-checks it, and an open stream re-checks it on every heartbeat (15 s) and closes with 4401 once the session ended or the account was deactivated. `iss`/`aud` set, separate `JWT_SIGNING_KEY` env (not the Django SECRET_KEY). Refresh 24 h, rotating + blacklist. In the browser the
  refresh token lives in an HttpOnly + Secure + `SameSite=Strict` cookie named `bayline_refresh`, set by Django itself and scoped to
  `/api/auth` (ADR-016); the console calls the API directly on a sibling subdomain, which is same-site, so the cookie is still first party (ADR-022). Whenever the cookie is what authenticates a refresh or logout, three locks apply: `SameSite=Strict`, an `X-Requested-With` header (a cross-site page cannot send it without a CORS preflight the allow-list refuses), and an `Origin` that is on the allow-list (a compromised sibling subdomain is same-site, so only this one stops it). A wrong Origin is `401 SESSION_EXPIRED`. Scripts opt in to the token in the body with
  `X-Token-Delivery: body`. The access token is only ever held in memory.
- Machines: `Authorization: Device bl_<prefix8>_<secret>`. Store `key_prefix` + SHA-256 of the secret (secret is high-entropy,
  so a fast hash is correct). Lookup by prefix, compare with `hmac.compare_digest`. Show the key once at creation.
- Roles VIEWER < OPERATOR < ADMIN checked by `HasRole`; device scope by `HasDeviceScope`. Every endpoint states both.
- Passwords: Argon2id via Django's `Argon2PasswordHasher` subclass `TunedArgon2PasswordHasher` with `time_cost=2`,
  `memory_cost=19456` KiB (19 MiB, OWASP minimum), `parallelism=1`. (Library defaults use far more memory and would hurt a 512 MB / 0.1 CPU free instance.)
  Minimum password length 12, no composition rules, common-password check. bcrypt is not needed.
- Login: generic error ("invalid credentials"), identical timing path for unknown email (hash a dummy), strict throttle. Login is the
  only CPU-expensive endpoint, so its throttle also protects the server from hashing DoS.
- WS ticket: signed with `django.core.signing` (salt `ws-ticket`), max age 30 s, contains user id + role. Replay inside 30 s is an accepted, documented risk.

## Threat model and mitigations
| Threat | Mitigation |
|---|---|
| SQL injection | ORM only. No raw SQL except fixed migration `RunSQL` (no interpolation). If raw is ever needed: parameters only |
| Brute force / credential stuffing | `login` throttle per IP+email, generic errors, Argon2id; optional temporary lockout is NOT built (YAGNI), document as next step |
| Regex bypass / ReDoS | Prefer enums, `UUIDField`, `ChoiceField` over regex. Where regex is needed: `re.fullmatch` (never `match`/`$`, which allow a trailing newline), ASCII classes `[0-9A-Za-z]` (never `\d`/`\w` on Unicode), anchored, no nested quantifiers, and a length check BEFORE the regex |
| Oversized input | `DATA_UPLOAD_MAX_MEMORY_SIZE = 16 KB`; every CharField `max_length`; list/collection caps; `limit <= 200`; WS message <= 16 KB; `JSONParser` only |
| Deeply nested JSON | The 16 KB body cap bounds it; Python 3.12's parser handles that depth, and strict serializers reject the wrong type with `400` (tested with a 14 KB nest). No code on the request path recurses over client data. An earlier `RecursionError -> 400` branch was removed: nothing could reach it, and it would have mislabelled a server bug as a client error |
| Mass assignment | `StrictInputSerializer` rejects unknown keys; input serializers list fields explicitly; never `ModelSerializer` with `__all__` for writes |
| IDOR | Junction ids are UUIDs; every junction-scoped query filters by the authorized id; role checks on every endpoint; command/ack lookups are scoped to the `junction_id` in the same request |
| Replay / double submit | `event_id` uniqueness, `Idempotency-Key`, command ack idempotency, short-lived WS ticket |
| Race conditions / invalid state | row lock + domain invariants + DB CHECK/UNIQUE + Hypothesis property tests + threaded stress test |
| Controller spoofing | `CONTROLLER` device key required (or OPERATOR+ for the simulation panel); `command_id` must belong to that junction and be PENDING/TIMED_OUT |
| Information leakage | generic 500 body, `DEBUG=False`, no stack traces/SQL in responses, uniform 401/403/404 wording, `X-Request-ID` for support, no secrets/PII in logs |
| Timing attacks | `compare_digest`; dummy hash for unknown users |
| CORS / CSRF | token auth in headers (no ambient cookie auth on the API) so CSRF does not apply to it; the one cookie (refresh) has the three locks above; CORS allow-list of the exact console origin; WS `Origin` checked; `ALLOWED_HOSTS` rejects any other `Host`. These constrain **browsers and Host headers only**: `curl` ignores them, so the real gate for everything but `/api/health`, login, refresh, logout and the docs is authentication (docs/10) |
| XSS / clickjacking (frontend) | React escaping, no `dangerouslySetInnerHTML`, strict CSP + `frame-ancestors 'none'` + `X-Content-Type-Options` + `Referrer-Policy` in `next.config` headers; backend sets the same security headers |
| DoS | throttles, body cap, `uvicorn --limit-concurrency`, bounded thread pool, bounded DB pool, WS connection cap, small channel capacity |
| Log injection / PII | structured JSON logs, user input passed as fields not format strings, no passwords/tokens/keys logged |
| Supply chain | pinned requirements, approved dependency list, `pip-audit` and `npm audit` before submission |
| Secrets | env vars only; `.env` ignored; `.env.example` committed; Render/Vercel dashboards hold prod secrets |

## Encryption posture (YAGNI, deliberately minimal)
- In transit: TLS everywhere. Browser to API over HTTPS (redirect except the liveness probe, HSTS one year with subdomains, `Secure` cookie); WebSocket `wss://` only in production (the handshake is refused unless the proxy says it came over TLS); API to Supabase with `sslmode=require` by default (`verify-full` if the URL asks). Render and Vercel terminate TLS at their edges.
- Supabase exposes `public` tables over a REST API to its public key unless row level security is on: after every migrate RLS is enabled on our tables and the `anon` and `authenticated` roles are revoked (`app/shared/dataapi.py`, ADR-022).
- Passwords: Argon2id. Refresh tokens: managed by SimpleJWT blacklist. Device keys: SHA-256 hash only.
- At rest: no sensitive personal data and no secrets belong in the database (users' emails are the only PII), so
  field-level AES is NOT added. A dependency we do not need would be a liability.
- If a later phase stores real controller credentials (Junctions B-D with real PLCs): introduce a `shared.crypto` interface
  using `cryptography` (AES-GCM or Fernet), key from env, key-id prefix for rotation, one adapter, with a new ADR.

## Input validation rules (apply uniformly through `shared.validators`)
Identifiers: ASCII, bounded, `fullmatch`. Enums: `ChoiceField` from `TextChoices`. Integers: explicit min/max. Datetimes: timezone-aware, window checked.
Directions/groups: validated against the junction config in the service (not just by shape). Topology on junction creation: caps and uniqueness.
Strings that reach the audit `payload` are length-bounded; the payload JSON size is capped.

## Security tests required
Unauthenticated/forbidden matrix per endpoint; unknown-field rejection; oversized body; deep-nested JSON; trailing-newline
and Unicode-digit identifier bypass attempts; duplicate/stale events; IDOR (command/ack for another junction); throttle returns 429;
login error uniformity; refresh rotation and reuse rejection.

## Client address and rate limits behind proxies
Per-address limits trust `X-Forwarded-For` only as far as `TRUSTED_PROXY_COUNT` says (the Nth entry from the right): **1**, for Render's proxy. The platform hostname is public, so the only address we can believe is the one Render appended; entries
to its left are whatever the caller sent and are ignored. The remaining risk is a wrong count: too low and everyone behind one address shares a bucket (a nuisance, the safe error), too high and a caller can choose their address and sidestep the per-address buckets
(login per IP + email, `refresh`, `anon`). Verify after deploying (docs/10, check 5). Authenticated scopes are keyed by user or device, not address, and passwords need 12+ characters and may not be common. There is no per-account login bucket (removed, ADR-022): an attacker who can choose their address
could therefore guess at one account faster than 5 a minute, bounded only by the Argon2 cost per attempt; if that matters, set the count correctly and consider a per-account bucket then (it has a price: it lets someone keep a victim's login throttled).

## Roles and who assigns them
Three fixed roles, `VIEWER < OPERATOR < ADMIN`, stored in `accounts_user.role` (not in Supabase). Only an ADMIN assigns them (`POST /api/users`, `PATCH /api/users/{id}`, both audited, ADR-021); there is no sign-up; the first ADMIN comes from `createsuperuser` (docs/10).
A custom-role builder (roles as data, permissions as rows) is deliberately NOT built: with three roles and one fixed policy it adds a permission catalogue, role CRUD, caching and a privilege-escalation surface (an admin creating a role more powerful than their own) for no stated requirement. The policy lives in one table, `test_permission_matrix.py`, which fails when a route has no decision.
VIEWER is kept (read-only: junctions, history, live stream, own account). An internal tool still benefits from a person who can watch without being able to act; nobody has to be given it.
