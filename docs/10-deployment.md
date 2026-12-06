# 10. Deployment

Topology (ADR-013, ADR-016, ADR-020): the console on Vercel at `https://bayline.norela.dev`, the API on Render at `https://bayline-api.norela.dev`, Postgres on Supabase.
The browser talks to the API **directly** (CORS, no proxy rewrite); the two names are *same-site* (same registrable domain), which is what lets the
`SameSite=Strict` refresh cookie work across them. cron-job.org pings `/api/health` to keep the free web service awake.

Verified free-tier facts (Render docs, Dec 2026): free web services spin down after 15 min without inbound traffic (WebSocket messages on existing connections count as
traffic) and take about a minute to wake; 750 free instance hours per workspace per month; background workers are not free; ephemeral filesystem. Re-check before relying on them.

## Backend on Render (Web Service, Free): `render.yaml`
The repo root has a Blueprint: New > Blueprint > pick the repo. It declares the web service only (the database is Supabase), generates the two secrets, fixes the
non-secret settings, and asks (`sync: false`) for `DATABASE_URL` and the demo passwords.
- Runtime: Python, `PYTHON_VERSION=3.12.12` (what the suite runs on). Root directory `backend`. Dependencies are the latest releases the code was tested with
  (Django 6.1.4 with deprecation warnings as errors; TypeScript stays on 6.0 because typescript-eslint does not support 7.0 yet).
- Build: `pip install -r requirements/prod.txt && python manage.py migrate --noinput`. (`preDeployCommand` would be better for `migrate`, but it is not on the free plan.)
  Every migrate also shuts Supabase's public REST API out of our tables (see "Supabase" below).
- Start: `python manage.py seed_demo && uvicorn backend.asgi:application --host 0.0.0.0 --port $PORT --limit-concurrency 100 --timeout-keep-alive 30 --ws-max-size 4096 --ws-per-message-deflate false`
- Workers: `WEB_CONCURRENCY` (2; uvicorn reads it itself). Any number is safe: realtime fan-out goes through PostgreSQL and one worker is elected ticker leader (ADR-019).
  Each worker is about 75 to 100 MB and opens its own pool (`DB_POOL_MAX`, 3) plus a listener connection, and the leader holds one more for its lock: about 9 connections in all.
  Supabase documents no connection number for its pooler on the free plan (its pages say the limits depend on the compute size), so keep this small and raise it only after reading your project's Database settings.
- Custom domain: Render > the service > Settings > Custom Domains > `bayline-api.norela.dev`, then add the CNAME it shows at your DNS host. Render issues the certificate.
- Health check path: `/api/health` (liveness; never touches the database, exempt from rate limits and from the HTTPS redirect). `?check=ready` also reports the ticker.
- `seed_demo` is idempotent and runs on every start. In production it creates ONLY the users whose `DEMO_*_PASSWORD` variable is set, never generates a password and never mints device keys.
  For a real deployment leave all three empty and create the first administrator as below.

## First administrator and who assigns roles
Roles live in our own `accounts_user.role` column (`VIEWER < OPERATOR < ADMIN`), not in Supabase. **Only an ADMIN assigns roles**, through `POST /api/users` and `PATCH /api/users/{id}`
(both audited). There is no sign-up. The first administrator is created from a shell with Django's own command, which makes an ADMIN:

```
cd backend && source .venv/bin/activate
DATABASE_URL='<the Supabase session-pooler URL>?sslmode=require' DJANGO_SECRET_KEY=x JWT_SIGNING_KEY=y python manage.py createsuperuser
```
(Render's free plan has no shell, so run it from your own machine against the Supabase URL; it prompts for the email and password and applies the same password rules as the API.
The secrets are placeholders because this command signs nothing; `?sslmode=require` is explicit because the automatic TLS default is for `DJANGO_ENV=prod`.) After that, sign in to the console and create everyone else.

## Environment variables (names are final; values never committed)
| Variable | Purpose |
|---|---|
| `DJANGO_ENV` | `dev` or `prod` |
| `DJANGO_SECRET_KEY` | Django secret |
| `JWT_SIGNING_KEY` | separate JWT signing secret |
| `DATABASE_URL` | Supabase **Session pooler** URL (port 5432, user `postgres.<project-ref>`); in production a remote database is always connected with TLS (`sslmode=require`; put `?sslmode=verify-full` in the URL for stricter) |
| `ALLOWED_HOSTS` | `bayline-api.norela.dev`. Render's own hostname (`RENDER_EXTERNAL_HOSTNAME`) is added automatically; any other `Host` is refused |
| `CORS_ALLOWED_ORIGINS` | `https://bayline.norela.dev`: the browser origin allowed to call the API, to use the refresh cookie and to open the WebSocket. Nothing else is |
| `RUN_TICKER` | `1` on the web service, `0` in tests |
| `WEB_CONCURRENCY` | uvicorn worker processes (default 1; the Blueprint sets 2). Token buckets and WebSocket caps are divided by it |
| `TRUSTED_PROXY_COUNT` | proxies in front of the app that append to `X-Forwarded-For`: **1** (Render's). Wrong value = everyone behind one address shares a bucket (too low, the safe error) or callers can spoof their address (too high). Verify after deploying |
| `PYTHON_VERSION` | Render only |
| `ASGI_THREADS` | thread pool cap (default 8) |
| `DB_POOL_MAX` | psycopg pool max per worker (default 8; 3 in the Blueprint) |
| `LOG_LEVEL` | default `INFO` |
| `DEMO_ADMIN_PASSWORD`, `DEMO_OPERATOR_PASSWORD`, `DEMO_VIEWER_PASSWORD` | used only by `seed_demo`; leave empty for a real deployment |

Frontend (Vercel project settings, baked in at build time): `VITE_API_URL=https://bayline-api.norela.dev` and `VITE_WS_URL=wss://bayline-api.norela.dev`. Both empty in development (the Vite proxy).
Add `bayline.norela.dev` as the Vercel project's domain and the CNAME it asks for.

## Supabase
- **Connection string.** Use *Connect > Session pooler* (`aws-0-<region>.pooler.supabase.com:5432`, user `postgres.<project-ref>`). Why not the others:
  the *direct* host is IPv6-only unless you buy the IPv4 add-on, and Render free is not documented to reach IPv6; the *transaction pooler* (6543) drops session state, and we use two
  session features: `LISTEN/NOTIFY` (cross-worker pushes) and a session advisory lock (ticker leader election). Supabase's docs list both as unsupported in transaction mode.
- **Timeouts** (`statement_timeout` 5 s, `lock_timeout` 2 s) are sent as SQL after each connection opens, not as a startup option, because poolers refuse startup parameters they do not know.
- **Encryption.** `sslmode=require` is added automatically in production for a database on another machine. `verify-full` also checks the certificate: add `?sslmode=verify-full` and supply Supabase's CA via `PGSSLROOTCERT` if you want that.
- **The public REST "Data API".** Supabase serves every table in `public` to anyone holding the project's anon key unless row level security is on, and new tables are granted to that role by default.
  After every migrate `app/shared/dataapi.py` turns RLS on for every table we own and revokes the `anon` and `authenticated` roles' privileges (no-op on a plain Postgres). Django connects as the owner, which neither
  affects. Also consider switching the Data API off in *Project Settings > API*; we never use it.
- **Region.** Pick the Supabase region nearest Render's (Singapore): every request pays that round trip.
- **Free-project pausing.** Supabase pauses free projects after a period of inactivity (check their docs for the current period). A paused project refuses connections until you resume it in the dashboard; open the console now and then, or resume it before a demo.

## Why direct and not a Vercel rewrite
A proxy adds a hop to every call and to the client-address chain, and WebSockets cannot pass through it anyway (the console already connected to the API host for the live stream).
Direct means one fewer hop, a simpler `X-Forwarded-For`, and the API is its own origin with an exact allow-list. The cost is CORS (handled: one exact origin, credentials allowed, preflight cached by the browser)
and that the refresh cookie crosses origins. It works because both names share the registrable domain: the cookie is `HttpOnly; Secure; SameSite=Strict; Path=/api/auth`, set by `bayline-api.norela.dev`, and
a request from `bayline.norela.dev` to it is same-site, so the browser attaches it. If the console were ever hosted on a different registrable domain (for example `*.vercel.app`) it would become cross-site and the cookie would stop
working: the cookie would need `SameSite=None`, which needs an ADR. Two further locks stand behind `SameSite`: the call needs a custom header (a cross-site page cannot send it without a CORS preflight, which the allow-list refuses),
and the `Origin` must be the console's (a sibling subdomain is same-site, so `SameSite` alone does not stop it; the Origin check does).

## What "the backend is only callable by the console, the health check and cron-job" can and cannot mean
CORS, the Origin check and `ALLOWED_HOSTS` constrain **browsers** and `Host` headers. They cannot stop `curl` or Postman, which send whatever headers they like. What makes the API unusable to strangers
is authentication: every endpoint except `/api/health`, `/api/auth/login|refresh|logout` and the API docs needs a token or a device key, and a device key reaches exactly one endpoint. So in practice:
console = browser with our origin and a user token; Render health check and cron-job.org = `GET /api/health` (open, answers `ok`, no data); sensors and controllers = device keys; evaluators = Swagger/Postman with a login.
If you ever want the API reachable *only* through a gateway, that needs a shared secret checked at the origin and a gateway that adds it: a separate decision (ADR) and not something Vercel's static hosting can add to a direct call.

## Transport: encrypted and fast
- **Browser to API:** HTTPS only. `SECURE_SSL_REDIRECT` (except the liveness probe), HSTS for a year with subdomains, `Secure` cookie. Render terminates TLS and sets `X-Forwarded-Proto`; Django trusts that one header.
- **WebSocket:** `wss://` only in production (the handshake is refused unless the proxy says it arrived over TLS), the Origin must be the console's, and the ticket in the URL lives 30 seconds.
- **API to database:** TLS (`sslmode=require`) to Supabase.
- **Fast:** both platforms' edges are expected to speak HTTP/2 (not checked here); gzip responses; keep-alive 30 s; orjson; `permessage-deflate` off on the socket (tiny messages); pooled connections; the realtime path is push, not polling (25 to 65 ms across workers, measured).
  The cost you cannot tune away is the distance between Render and Supabase: choose the same region.

## Frontend on Vercel
Project root `frontend`, framework Vite (all in `frontend/vercel.json`: `npm ci`, `npm run build`, output `dist`; Node 24 via `engines.node`). The only rewrite is the client-side-route fallback to `index.html`.
Hashed assets get `immutable` for a year; every response gets HSTS, `nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`. API responses carry `Cache-Control: no-store` from Django.
The site's static files are public (a static host cannot hide a JavaScript bundle); what is private is the data: nothing is readable without signing in, and there is no sign-up.

**Not verified until a real deploy** (no Render, Vercel or Supabase account was available while building): that the cookie set by `bayline-api.norela.dev` is stored and sent back when the console calls it (same-site, so it should be);
that `X-Forwarded-For` arrives as `<client>` or `<client>, <something>` so `TRUSTED_PROXY_COUNT=1` yields the real client (if Render sits behind another proxy it is 2); that the Supabase session pooler honours `LISTEN`
and advisory locks as documented; and the pooler's real connection limit. Use the checks below.

## Keep-alive (cron-job.org)
GET `https://bayline-api.norela.dev/api/health` every 10 minutes (no auth, no DB). Wake the service manually before submitting and before any live demo.
A cold start runs crash recovery (ADR-004, ADR-018, `04-domain-engine.md`), so the demo junction briefly shows DEGRADED -> recovers by itself within about 15 seconds. Mention it in the README.

## Post-deploy checks
1. `curl -i https://bayline-api.norela.dev/api/health` is 200; `...?check=ready` shows one `leader` (call it a few times: with two workers you will see both roles).
2. `curl -i http://bayline-api.norela.dev/api/junctions` redirects to https; a request with `Host: evil.example` is refused (400).
3. Sign in at `https://bayline.norela.dev`; reload the page: you are still signed in (the cookie works); the WebSocket shows "Live".
4. `curl -s -D - -o /dev/null -H "Origin: https://evil.example" -H "X-Requested-With: x" -X POST --cookie "bayline_refresh=x" https://bayline-api.norela.dev/api/auth/refresh` is 401 and has no `Access-Control-Allow-Origin`.
5. Client address: log in with a wrong password twice and read the `client` the request log shows (or hit `/api/auth/login` six times quickly: the sixth is 429). If everyone seems to share one bucket, set `TRUSTED_PROXY_COUNT=2`.
6. `curl -s -D - -o /dev/null -H "Accept-Encoding: gzip" https://bayline-api.norela.dev/api/health` shows `Content-Encoding: gzip` on a larger endpoint; `/api/docs/` loads.
7. Supabase dashboard > Table editor: every table shows RLS enabled; with the anon key, `GET https://<ref>.supabase.co/rest/v1/accounts_user` returns nothing or an error.
8. Take a junction out of service and back (`PUT /api/junctions/{id}/status`), then open `GET /api/audit-log` as the administrator: the change is listed.
