# 10. Deployment

Topology (ADR-013, ADR-016): Vercel (static Vite build; `/api/*` rewritten to Render) -> Render free web service (Django ASGI + WebSockets + ticker) -> Postgres.
cron-job.org pings the backend to keep it awake. Verified free-tier facts (Render docs, Dec 2026): free web services
spin down after 15 min without inbound traffic (WebSocket messages on existing connections count as traffic) and take about
a minute to wake; 750 free instance hours per workspace per month; free Postgres expires 30 days after creation (14-day grace);
background workers are not free; ephemeral filesystem. Re-check the Render docs before relying on this.

## Backend on Render (Web Service, Free)
- Runtime: Python, `PYTHON_VERSION` env set to **3.12.x** (what the test suite runs on; the first draft of this doc said 3.13). Root directory `backend`.
- Build: `pip install -r requirements/prod.txt && python manage.py migrate --noinput`
- Start: `python manage.py seed_demo && uvicorn backend.asgi:application --host 0.0.0.0 --port $PORT --workers ${WEB_CONCURRENCY:-2} --limit-concurrency 100 --timeout-keep-alive 30 --ws-max-size 4096 --ws-per-message-deflate false`
- Workers: `WEB_CONCURRENCY` (default 2). Any number is safe: realtime fan-out goes through PostgreSQL and one worker is elected ticker
  leader (ADR-019). Each worker is about 75 to 100 MB, and each opens its own DB pool, so keep `workers x pool max` under the database's connection limit.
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
| `RUN_TICKER` | `1` on the web process, `0` in tests |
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
Project root `frontend`, framework Vite, build `npm run build`, output `dist`. `frontend/vercel.json` rewrites `/api/(.*)` to the Render host and falls back to
`index.html` for client-side routes. **Edit the Render host in `vercel.json` before deploying** (it cannot read environment variables).
Why a rewrite: the refresh token is an HttpOnly, `SameSite=Strict` cookie set by Django on `/api/auth`; it only works if the browser sees the API
as the same origin as the page. Vercel serves the static assets compressed automatically.

## Keep-alive (cron-job.org)
GET `https://<backend>/api/health` every 10 minutes (no auth, no DB). Wake the service manually before submitting and before any live demo.
A cold start runs crash recovery (ADR-004, ADR-018, `04-domain-engine.md`), so the demo junction briefly shows DEGRADED -> recovers by itself within about 15 seconds. Mention it in the README.

## Post-deploy checks
`curl -i https://<backend>/api/health` ok; login works from the Vercel app; a WebSocket connects and shows "Live"; stress test button returns
the expected statuses; `curl -s -D - -o /dev/null -H "Accept-Encoding: gzip" https://<site>/api/junctions` shows `Content-Encoding: gzip` (or that the proxy compressed it); `/api/docs/` loads; CORS rejects a foreign origin.
