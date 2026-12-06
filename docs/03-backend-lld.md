# 03. Backend low-level design (Django, HackSoft style)

## Folder structure
```
backend/
  manage.py
  pytest.ini
  requirements/ base.txt  dev.txt  prod.txt
  backend/                         # config package (named "backend", mirrors clubverse)
    __init__.py  asgi.py  wsgi.py  urls.py
    settings/
      __init__.py                  # selects dev/prod from DJANGO_ENV
      base.py  dev.py  prod.py
      apps.py  app_vars.py  database.py  third_party.py  logging.py  logger.py
  app/
    shared/                        # cross-cutting, reusable, no domain knowledge
      models.py  responses.py  exceptions.py  exception_handler.py  serializers.py
      validators.py  pagination.py  permissions.py  throttles.py  middleware.py
      renderers.py  compression.py  hashers.py  apis.py (BaseApi)
    accounts/   models.py  services.py  selectors.py  authentication.py  apis/  tests/
    junctions/
      models.py  services.py  selectors.py  ticker.py  consumers.py  routing.py
      domain/        types.py topology.py invariants.py scoring.py telemetry.py state_machine.py errors.py
      controller/    port.py simulated.py registry.py
      apis/          junction_apis.py command_apis.py controller_apis.py health_apis.py
      management/commands/seed_demo.py
      tests/         domain/ (pure)  test_services.py  test_apis.py  test_concurrency.py  test_recovery.py
    telemetry/  models.py (VehicleTrack)  services.py  apis/  tests/
    audit/      models.py (AuditLog)  services.py  selectors.py  apis/ (history is served under junctions URL)  tests/
```
Rules: mirror clubverse for `settings/` and the shared `APIResponse` + exception handler (read them first). Do NOT add
`celery.py`. Keep apps small. Create a new file or module only when it earns its place (YAGNI).

## Settings split (one concern per file)
| File | Contains |
|---|---|
| `base.py` | paths, SECRET_KEY from env, `DEFAULT_AUTO_FIELD`, middleware list, password hashers, imports the others |
| `apps.py` | `INSTALLED_APPS` (no admin, no sessions, no messages, no staticfiles unless needed) |
| `app_vars.py` | project constants, all tunables read from env with defaults (throttle rates, JWT lifetimes, pool sizes, ticker interval) |
| `database.py` | `DATABASE_URL` parsing, psycopg3 pool, `statement_timeout`, `lock_timeout` |
| `third_party.py` | DRF, SimpleJWT, Channels, CORS, spectacular, compression, throttle config |
| `logging.py` / `logger.py` | structured (JSON) logging config / logger factory |
| `dev.py` / `prod.py` | DEBUG, ALLOWED_HOSTS, CORS origins, security flags (HSTS, secure headers) |

Middleware order: `SecurityMiddleware`, `RequestIdMiddleware`, `GZipMiddleware` (Django built-in; see ADR-009 outcome), `CorsMiddleware`, `CommonMiddleware`.
No session/CSRF/auth/messages middleware (ADR-015). DRF authenticates.

## Layer rules (concrete)
- **APIs** (`apis/*.py`): one class per endpoint, subclass of `shared.apis.BaseApi`. Nested `InputSerializer` (subclass of
  `StrictInputSerializer`) and `OutputSerializer`. `post()`: validate -> call one service -> serialize output -> `APIResponse`.
  No ORM, no branching on business rules.
- **Services** (`services.py`): functions named `<entity>_<action>` with keyword-only args and type hints, e.g.
  `telemetry_event_ingest(*, actor, payload) -> IngestResult`, `junction_command_submit(...)`, `controller_ack_apply(...)`,
  `junction_create(...)`, `tick_due_junctions(*, now)`, `junction_recover_all(*, now)`. They never see `request`.
  They own `transaction.atomic()`, locking, calling the domain, persisting results, audit entries, `transaction.on_commit` side effects.
- **Selectors** (`selectors.py`): `<entity>_<verb>` e.g. `junction_snapshot_get`, `junction_list`, `audit_log_list`. Read-only,
  `select_related`/`prefetch_related`/`.values()`, return dataclasses or dicts (not model instances) for hot reads.
- **Models**: fields + constraints + indexes only (plus trivial properties). Call `full_clean()` in services before saves where fields are user-influenced.
- **Domain**: described in `04-domain-engine.md`. Imports only the stdlib and `junctions.domain.*`.

## Shared components (reuse; extend by subclassing, never by editing callers)
| Component | Responsibility | Extension (OCP) |
|---|---|---|
| `BaseModel` | `created_at`, `updated_at` | subclass |
| `ImmutableModel` | `save()` on an existing row and `delete()` raise `ImmutableRecordError` | subclass for the audit log |
| `APIResponse` | the single response envelope (take clubverse's shape) | one place to change the shape |
| `ApplicationError` + subclasses | `code`, `message`, `http_status`, `extra`; raised by services/domain mappers | add subclasses, handler stays unchanged |
| `exception_handler` | maps ApplicationError, DRF, Django, connection-level database errors (503 + `Retry-After`), anything else (500, with the request id) to `APIResponse`; never leaks internals; logs unexpected errors with the request id | new error types only need an `ApplicationError` subclass |
| `StrictInputSerializer` | rejects unknown keys (blocks mass-assignment smuggling) | base for every input serializer |
| `validators` | ASCII-only `fullmatch` validators, bounded ints, aware-datetime window | compose |
| `KeysetPagination` | id-cursor pagination, `limit` cap | subclass per resource |
| `HasRole(min_role)` / `HasDeviceScope(scope)` | permission classes | new roles/scopes by config |
| `ScopedThrottle` | per-scope rate limits; key by user id / device key id / IP (django-ipware) | add scopes in `app_vars.py` |
| `RequestIdMiddleware` | correlation id into logs and `audit.correlation_id`; `X-Request-ID` response header | n/a |
| `ORJSONRenderer`, `GZipMiddleware`, `TunedArgon2PasswordHasher` | see `08-performance.md`, `07-security.md` | n/a |
| `BaseApi` | sets authentication, permissions, throttle scope, renderer, and a `respond()` helper; subclasses declare `required_role`, `throttle_scope` | composition: swap policy per endpoint without touching the base |

SOLID in practice: S = one reason to change per layer/file. O = new controller or scoring strategy via Protocol, no engine edit.
L = every `ControllerPort` implementation is substitutable (contract tests run against all). I = small Protocols
(`ControllerPort.dispatch(cmd)` only). D = services depend on `ControllerPort` and `SchedulingStrategy`
abstractions, resolved by `controller.registry.get_controller(junction)`; tests inject fakes.

## Error handling
`ApplicationError` hierarchy: `ValidationFailed` (400), `Unauthenticated` (401), `Forbidden` (403), `NotFound` (404),
`Conflict` (409, carries a stable `code`), `ServiceBusy` (503). Domain code raises `DomainRejection(code, reason)`; the
service maps it to `Conflict`. Never `except:` broadly; catch specific exceptions. Log unexpected exceptions with the request id.

## Transactions and idempotency rules
- `ATOMIC_REQUESTS=False`. Services decide transaction scope. Fast read-only duplicate check happens BEFORE taking the lock.
- Inserts that can race use the unique constraint as the backstop inside a savepoint (`transaction.atomic()` nested,
  catch `IntegrityError`) and then return the stored outcome.
- Side effects (controller dispatch, WS broadcast) only in `transaction.on_commit`.

## Approved backend dependencies (nothing else without asking the user)
`django>=5.2,<5.3`, `djangorestframework`, `djangorestframework-simplejwt`, `channels`, `uvicorn[standard]`,
`psycopg[binary,pool]`, `argon2-cffi`, `django-environ`, `django-cors-headers`,
`drf-spectacular`, `orjson`. Compression uses Django's built-in `GZipMiddleware`: the only candidate package failed the maintenance
check (ADR-009 outcome). `django-filter` and `django-ipware` were approved but never needed (history filters are a strict serializer;
client IP comes from `TRUSTED_PROXY_COUNT`), so they are not installed. Dev: `pytest`, `pytest-django`, `hypothesis`,
`factory-boy`, `ruff`, `mypy` + `django-stubs` (optional). NOT approved: celery, redis, channels-redis, django admin extras.

## Adding an endpoint (checklist)
1. Is the path in `06-api-spec.md`? If not, ask. 2. Input serializer (strict, bounded). 3. Output serializer.
4. Service function (transaction + lock if it mutates a junction). 5. Selector if it reads. 6. `required_role` + `throttle_scope`.
7. Error codes documented. 8. Tests: happy path, validation, authz, idempotency/replay, `assertNumQueries`.
9. Update `06-api-spec.md` and `docs/STATUS.md`.

## Naming
Python: `snake_case`; classes `PascalCase`; APIs `<Entity><Action>Api`; services/selectors `<entity>_<verb>`; enums `UPPER_SNAKE` values
exactly as written in `04-domain-engine.md`. Tests: `test_<behavior>`.
