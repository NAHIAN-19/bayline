# 10. Deployment

Topology (ADR-013, ADR-016): Vercel (static Vite build; `/api/*` rewritten to Render) -> Render free web service (Django ASGI + WebSockets + ticker) -> Postgres.
cron-job.org pings the backend to keep it awake. Verified free-tier facts (Render docs, Dec 2026): free web services
spin down after 15 min without inbound traffic (WebSocket messages on existing connections count as traffic) and take about
a minute to wake; 750 free instance hours per workspace per month; free Postgres expires 30 days after creation (14-day grace);
background workers are not free; ephemeral filesystem. Re-check the Render docs before relying on this.

## Backend on Render (Web Service, Free): `render.yaml`
The repo root has a Blueprint (`render.yaml`): New > Blueprint > pick the repo. It declares the web service and the Postgres database, generates the two
secrets, wires `DATABASE_URL` from the database, and asks (`sync: false`) for the values that depend on where you deploy.
- Runtime: Python, `PYTHON_VERSION=3.12.12` (what the suite runs on; Render's default is newer and untested here). Root directory `backend`. Dependencies are
  the latest releases the code was tested with (Django 6.1.4 with deprecation warnings as errors; TypeScript stays on 6.0 because typescript-eslint does not support 7.0 yet).
- Build: `pip install -r requirements/prod.txt && python manage.py migrate --noinput`. (`preDeployCommand` would be the better place for `migrate`, but it is not on the free plan.)
- Start: `python manage.py seed_demo && uvicorn backend.asgi:application --host 0.0.0.0 --port $PORT --limit-concurrency 100 --timeout-keep-alive 30 --ws-max-size 4096 --ws-per-message-deflate false`
- Workers: `WEB_CONCURRENCY` (2 in the Blueprint; uvicorn reads it itself, so there is one place to change). Any number is safe: realtime fan-out goes through PostgreSQL and one worker is
  elected ticker leader (ADR-019). Each worker is about 75 to 100 MB, and each opens its own DB pool (`DB_POOL_MAX`, 5 in the Blueprint), so keep `workers x pool max`
  plus 3 long-lived connections per process group under the database's connection limit.
- Region: Singapore for both the service and the database (the internal connection string only works inside one region). Change both together.
- Free Postgres has `ipAllowList: []`, so it is reachable only from the API service (use the dashboard's shell or a paid plan if you need outside access).
- Health check path: `/api/health`. `/api/health?check=ready` also reports the ticker (`degraded` when it is stopped or stalled).
- `seed_demo` is idempotent and runs on every start. In production it creates ONLY the users whose `DEMO_*_PASSWORD` variable is set, never
  generates a password, and never mints device keys, so no secret is ever written to the deploy log. Existing users are never modified.

## Environment variables (names are final; values never committed)
| Variable | Purpose |
|---|---|
| `DJANGO_ENV` | `dev` or `prod` |
| `DJANGO_SECRET_KEY` | Django secret |
| `JWT_SIGNING_KEY` | separate JWT signing secret |
| `DATABASE_URL` | Postgres URL (you create the DB named `bayline`) |
| `ALLOWED_HOSTS` | backend hostname(s) |
| `CORS_ALLOWED_ORIGINS` | exact Vercel origin(s), also used for the WS Origin check |
| `RUN_TICKER` | `1` on the web service, `0` in tests |
| `WEB_CONCURRENCY` | uvicorn worker processes (default 1; the Blueprint sets 2). Token buckets and WebSocket caps are divided by it |
| `TRUSTED_PROXY_COUNT` | proxies in front of the app that append to `X-Forwarded-For`; **2** behind Vercel then Render, 0 when called directly. Wrong value = every visitor shares one rate-limit bucket (too low) or can spoof their address (too high) |
| `PYTHON_VERSION` | Render only: the full Python version to build with |
| `ASGI_THREADS` | thread pool cap (default 8) |
| `DB_POOL_MAX` | psycopg pool max (default 8) |
| `LOG_LEVEL` | default `INFO` |
| `DEMO_ADMIN_PASSWORD`, `DEMO_OPERATOR_PASSWORD`, `DEMO_VIEWER_PASSWORD` | used only by `seed_demo` |
Frontend (Vercel build-time): `VITE_WS_URL` (`wss://<render-host>`; WebSockets cannot pass through a Vercel rewrite, so the browser connects to Render
directly and the Origin check admits the Vercel origin). `VITE_API_URL` stays empty so the API is same-origin.

## Database
Local: Postgres database `bayline`. You create it and supply `DATABASE_URL` when Claude Code asks. Required in dev too (row locks).
Prod: Render free Postgres is fine for a week; use Neon/Supabase free Postgres if reviewers might look after 30 days. Use a direct connection
string (not a transaction pooler). Never run SQLite anywhere (ephemeral disk, no row locks).

## Frontend on Vercel
Project root `frontend`, framework Vite (all in `frontend/vercel.json`: `npm ci`, `npm run build`, output `dist`; Node 24 via `engines.node`).
`vercel.json` rewrites `/api/(.*)` to the Render host and falls back to `index.html` for client-side routes (the first matching rewrite wins, so `/api` is listed first;
files that exist, such as `/assets/*`, are served before any rewrite). **Replace `REPLACE_WITH_RENDER_HOST` with your real Render hostname before deploying**
(the file cannot read environment variables, and it is left as an obvious placeholder on purpose: a guessed host could be someone else's service).
Why a rewrite: the refresh token is an HttpOnly, `SameSite=Strict` cookie set by Django on `/api/auth`; it only works if the browser sees the API as the same origin as the page.
API responses carry `Cache-Control: no-store` from Django (Vercel honors an upstream `Cache-Control` on rewrites), so nothing user-specific is cached at the edge.
Hashed assets get `immutable` for a year; every response gets `nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`.
Set `VITE_WS_URL=wss://<render-host>` in the Vercel project (build time): the browser opens the WebSocket on Render directly, because WebSockets through an external rewrite are not
documented as supported. Rewrites to an external host time out after 120 s, far above any API call here.

**Not verified until a real deploy** (no Render or Vercel account was available while building): that Vercel passes `Set-Cookie` from the rewritten response through to the browser, and that
`X-Forwarded-For` arrives as `<client>, <vercel>` so `TRUSTED_PROXY_COUNT=2` yields the real client. Check both with the post-deploy list below. If the cookie does not survive the rewrite, people are signed out when the 10-minute access token expires or on reload (the access token is only
in memory); the fix would be to call Render directly with CORS and a `SameSite=None` cookie, which needs an ADR. A wrong count only changes which rate-limit bucket people share.

## Keep-alive (cron-job.org)
GET `https://<backend>/api/health` every 10 minutes (no auth, no DB). Wake the service manually before submitting and before any live demo.
A cold start runs crash recovery (ADR-004, ADR-018, `04-domain-engine.md`), so the demo junction briefly shows DEGRADED -> recovers by itself within about 15 seconds. Mention it in the README.

## Post-deploy checks
`curl -i https://<backend>/api/health` ok and `https://<backend>/api/health?check=ready` shows one `leader` (call it a few times: with two workers you will see both roles); login works from the Vercel app; a WebSocket connects and shows "Live"; stress test button returns
the expected statuses; `curl -s -D - -o /dev/null -H "Accept-Encoding: gzip" https://<site>/api/junctions` shows `Content-Encoding: gzip` (or that the proxy compressed it); `/api/docs/` loads; CORS rejects a foreign origin.
