# 07. Security

Principle: secure by default; never trust client input; fail closed; the database enforces what it can.

## Authentication and authorization (ADR-007)
- Humans: SimpleJWT. Access 10 min, claims `sid` (session) and `tv` (token_version) and no role, no email. Each request is verified (signature,
  pinned algorithm, `iss`/`aud`, expiry) and then checked against the database in ONE query: the session row exists, the user is active,
  `token_version` matches; the role is read from that row. Revocation is therefore immediate (ADR-007). It also reaches the live stream: the WebSocket ticket names the session, admission re-checks it, and an open stream re-checks it on every heartbeat (15 s) and closes with 4401 once the session ended or the account was deactivated. `iss`/`aud` set, separate `JWT_SIGNING_KEY` env (not the Django SECRET_KEY). Refresh 24 h, rotating + blacklist. In the browser the
  refresh token lives in an HttpOnly + Secure + `SameSite=Strict` cookie named `bayline_refresh`, set by Django itself and scoped to
  `/api/auth` (ADR-016); the console reaches the API through a same-origin rewrite so the cookie is first party. Refresh also
  requires an `X-Requested-With` header (a cross-site form cannot send it). Logout does not: it can only sign the caller out, and `SameSite=Strict` already keeps the cookie off cross-site requests. Scripts opt in to the token in the body with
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
| CORS / CSRF | token auth in headers (no ambient cookie auth on the API) so CSRF does not apply; CORS allow-list of the exact Vercel origin(s); WS `Origin` checked |
| XSS / clickjacking (frontend) | React escaping, no `dangerouslySetInnerHTML`, strict CSP + `frame-ancestors 'none'` + `X-Content-Type-Options` + `Referrer-Policy` in `next.config` headers; backend sets the same security headers |
| DoS | throttles, body cap, `uvicorn --limit-concurrency`, bounded thread pool, bounded DB pool, WS connection cap, small channel capacity |
| Log injection / PII | structured JSON logs, user input passed as fields not format strings, no passwords/tokens/keys logged |
| Supply chain | pinned requirements, approved dependency list, `pip-audit` and `npm audit` before submission |
| Secrets | env vars only; `.env` ignored; `.env.example` committed; Render/Vercel dashboards hold prod secrets |

## Encryption posture (YAGNI, deliberately minimal)
- In transit: TLS everywhere (Render, Vercel). HSTS in prod.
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
Per-address limits trust `X-Forwarded-For` only as far as `TRUSTED_PROXY_COUNT` says (the Nth entry from the right). Behind Vercel then Render that is 2, and it is only right for
traffic that really passes through both. The Render hostname is public, so a caller can reach it directly and then the entry at that position is one they chose: the per-address
buckets (login per IP + email, `refresh`, `anon`) can be sidestepped by rotating it. Mitigations in place: `login_account` bounds guessing per account regardless of address, authenticated scopes are keyed by
user or device and not by address, and passwords need 12+ characters and may not be common. Not possible with the free plans: authenticating the Vercel hop with a shared secret header. If you move to a plan with private
networking or an edge that can inject a header, check that header and reject direct traffic.
