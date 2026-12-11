## 13. Stack, Layout and Configuration

### 13.1 Stack and pinned versions

Python, PostgreSQL and the libraries below (D17, D3). The file
`requirements.txt` is exactly this block. These versions were installed
together and the reference code in this spec was run against them.

```
fastapi==0.165.0
uvicorn==0.55.0
pydantic==2.14.4
psycopg[binary]==3.3.9
psycopg-pool==3.3.3
mcp==2.3.0
httpx==0.29.0
argon2-cffi==25.1.0
python-ulid==4.2.0
jinja2==3.1.6
markdown-it-py==4.3.0
python-multipart==0.0.34
pytest==9.2.0
```

```
Python:      3.14
Base image:  registry.suse.com/bci/python:3.14
PostgreSQL:  16 or newer
htmx:        2.0.11, vendored (7.1)
```

Rules:

- No other third-party package is added. Everything else comes from the Python standard library.
- No ORM, no migration framework, no settings library, no task queue, no JavaScript tooling.
- All handlers, services and store code are synchronous `def` functions. Nothing in `clockwork/` is `async def` except the two lifespan functions (6.1 and `main.py`). FastAPI runs synchronous handlers in a thread pool, and the MCP SDK does the same for tools.
- `mcp` version 2 names its server class `MCPServer` (6.1).

### 13.2 Repository layout

```
requirements.txt
Dockerfile
README.md
clockwork/
    __init__.py
    main.py              create_app(), lifespan, module-level app
    config.py            Settings, read from the environment (13.4)
    runtime.py           process-wide store, provider client, settings (13.5)
    clock.py             now() (13.5)
    errors.py            ApiError and the status table (13.3)
    ids.py               new_id()
    auth.py              passwords, tokens, principals, roles (section 11)
    canonical.py         parameter hash (3.14)
    schemas.py           Pydantic request models (13.3)
    present.py           row-to-JSON functions (13.3)
    provider.py          provider client (8.7)
    jobs.py              sweeper and verification loops (13.7)
    mcp_server.py        MCP tools (section 6)
    store/
        __init__.py
        base.py          Store and Tx protocols (10.1)
        postgres.py      PostgresStore, PostgresTx (10.2, 10.3)
        migrations/
            0001_init.sql
            0002_run_confidence.sql
            0003_record_only_types.sql
            0004_ai_review.sql
    services/
        __init__.py
        projects.py      projects, permissions
        tickets.py       tickets, comments, ticket actions
        runs.py          claim, heartbeat, usage, complete, fail, release
        signals.py       check results, verdicts, done rule (4.4)
        costs.py         compute_costs (8.2)
        verification.py  roll-up, mismatch (8.5, 8.6)
        agents.py        agents, endpoints, prices
        users.py         users, tokens, login, bootstrap
        reports.py       cost report (section 9)
        events.py        event feed
    api/
        __init__.py
        deps.py          get_principal dependency
        health.py  auth.py  users.py  projects.py  tickets.py
        runs.py  agents.py  reports.py  events.py
    ui/
        __init__.py
        routes.py
        templates/       the templates named in 7.2, plus fragments/
        static/          app.css, htmx.min.js
tests/
    conftest.py          fixtures (13.5)
    store/               contract tests (10.5)
    api/                 one file per work package (section 14)
```

### 13.3 Application structure

Three layers, with one direction of calls:

```
api/ (REST)   mcp_server.py   ui/routes.py      parse input, call ONE service function, shape output
        \           |            /
            services/                           every rule of sections 4, 5, 8, 9, 11
                |
             store/                             every SQL statement
```

- A REST handler, an MCP tool and a UI route never contain a rule. They parse input, call one service function, and return what it returns.
- Every service function has the signature `name(store, principal, ...) -> dict` (or a list or `None`). It opens the transaction itself with `store.transaction(principal.ref)`, checks permissions inside it, and returns JSON-ready data: `dict`, `list`, `str`, `int`, `float`, `bool` and `None` only.
- Services never return database rows. They pass rows through a function of `present.py`, which applies 5.2: removes hidden columns, adds the computed fields, and turns every `datetime` into the string format of 2.3.
- Services raise `ApiError` for every error of 2.7. Nothing else builds an error response.
- Request bodies are Pydantic models in `schemas.py`, one per body in section 5, all inheriting from a base class configured with `extra="forbid"` and `str_strip_whitespace=True`. Field rules of 2.10 are written as `Field(...)` constraints. A PATCH handler passes `body.model_dump(exclude_unset=True)` to the service, so absent fields stay absent and explicit nulls arrive as `None`.

Reference code. It was run against the pinned versions. File
`clockwork/errors.py`:

```python
from fastapi.responses import JSONResponse

STATUS = {
    "invalid_json": 400,
    "unauthenticated": 401, "invalid_credentials": 401,
    "forbidden": 403, "self_verification": 403, "tier_too_low": 403, "not_assignee": 403,
    "not_found": 404,
    "key_taken": 409, "email_taken": 409, "name_taken": 409, "ticket_not_open": 409,
    "project_not_active": 409, "agent_inactive": 409, "dependencies_unmet": 409,
    "dependency_cycle": 409, "run_not_running": 409, "not_in_review": 409,
    "check_not_defined": 409, "check_exists": 409, "verdict_exists": 409, "handoff_exists": 409,
    "invalid_transition": 409, "last_owner": 409,
    "validation_failed": 422,
    "internal": 500,
    "not_ready": 503,
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def error_response(code: str, message: str, details: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "details": details}},
                        status_code=STATUS[code])
```

Exception handlers, inside `create_app()` in `clockwork/main.py`:

```python
app = FastAPI(title="Clockwork", openapi_url="/api/v1/openapi.json",
              docs_url="/api/v1/docs", redoc_url=None, lifespan=lifespan)


@app.exception_handler(ApiError)
def on_api_error(request: Request, err: ApiError):
    return error_response(err.code, err.message, err.details)


@app.exception_handler(RequestValidationError)
def on_validation_error(request: Request, err: RequestValidationError):
    errors = err.errors()
    if any(e["type"] == "json_invalid" for e in errors):
        return error_response("invalid_json", "The request body is not valid JSON.")
    fields = [{"field": ".".join(str(part) for part in e["loc"][1:]) or str(e["loc"][0]),
               "message": e["msg"]} for e in errors]
    return error_response("validation_failed", "The request is not valid.", {"fields": fields})


@app.exception_handler(StarletteHTTPException)
def on_http_error(request: Request, err: StarletteHTTPException):
    return error_response("not_found", "No such resource.")   # unknown path or method


@app.exception_handler(Exception)
def on_unhandled(request: Request, err: Exception):
    logging.getLogger("clockwork").exception("unhandled error")
    return error_response("internal", "Internal error.")
```

The imports are `RequestValidationError` from `fastapi.exceptions` and
`HTTPException as StarletteHTTPException` from `starlette.exceptions`.

The authentication dependency, file `clockwork/api/deps.py`:

```python
def get_principal(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    if header:
        return auth.principal_from_header(runtime.get_store(), header)
    cookie = request.cookies.get("cwk_session")
    if cookie:
        return auth.principal_from_token(runtime.get_store(), cookie)
    raise ApiError("unauthenticated", "A valid token is required.")
```

The timestamp function, file `clockwork/present.py`:

```python
def ts(value: datetime | None) -> str | None:
    if value is None:
        return None
    value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"
```

A handler is this small:

```python
@router.post("/tickets/{ticket_id}/comments", status_code=201)
def add_comment(ticket_id: str, body: CommentCreate,
                principal: Principal = Depends(get_principal)) -> dict:
    return ticket_service.add_comment(runtime.get_store(), principal, ticket_id, body.body)
```

An endpoint that answers 204 returns `Response(status_code=204)`.

### 13.4 Configuration

All configuration is environment variables, read once at start-up into a
`Settings` dataclass by `Settings.from_env()` in `clockwork/config.py`. A
missing required variable, or a value that does not parse, stops the process
with a message naming the variable.

| variable | default | meaning |
|---|---|---|
| `CLOCKWORK_DATABASE_URL` | required | PostgreSQL connection string |
| `CLOCKWORK_DB_POOL_MIN` | 2 | minimum pooled connections |
| `CLOCKWORK_DB_POOL_MAX` | 10 | maximum pooled connections |
| `CLOCKWORK_BOOTSTRAP_EMAIL` | none | first owner's email (11.6) |
| `CLOCKWORK_BOOTSTRAP_PASSWORD` | none | first owner's password (11.6) |
| `CLOCKWORK_SESSION_TTL_HOURS` | 168 | lifetime of a session token |
| `CLOCKWORK_COOKIE_SECURE` | false | add `Secure` to the session cookie; set true behind HTTPS |
| `CLOCKWORK_HEARTBEAT_TIMEOUT_SECONDS` | 120 | silence after which a run is abandoned (4.5) |
| `CLOCKWORK_SWEEP_INTERVAL_SECONDS` | 15 | pause between sweeper passes |
| `CLOCKWORK_VERIFY_INTERVAL_SECONDS` | 5 | pause between verification passes |
| `CLOCKWORK_JOBS_ENABLED` | true | run the two background jobs in this process (13.7) |
| `CLOCKWORK_OPENROUTER_BASE_URL` | `https://openrouter.ai/api/v1` | base URL for generation records (8.5) |
| `CLOCKWORK_PROVIDER_KEY_<NAME>` | none | provider API key for one endpoint |
| `CLOCKWORK_LOG_LEVEL` | info | Python logging level |

Booleans accept `true` and `false`, in any letter case.

The provider key of an endpoint is read from the variable named
`CLOCKWORK_PROVIDER_KEY_` followed by the endpoint's `name` in upper case
with every character that is not a letter or digit replaced by an
underscore. The endpoint `openrouter-main` uses
`CLOCKWORK_PROVIDER_KEY_OPENROUTER_MAIN`. Keys are never written to the
database, to a response, or to a log. One key belongs to one endpoint (D24): two
agents that must have their spend told apart each get their own endpoint and key.

The listen address and port are arguments of the `uvicorn` command (13.8),
not settings.

### 13.5 Clock, runtime and test support

Three small modules exist so that tests control time, storage and the
provider without patching library code.

```python
# clockwork/clock.py
from datetime import datetime, timezone

_override: datetime | None = None


def now() -> datetime:
    return _override if _override is not None else datetime.now(timezone.utc)


def set_for_tests(value: datetime | None) -> None:
    global _override
    _override = value
```

```python
# clockwork/runtime.py
_store = None
_provider = None
_settings = None


def configure(store, provider, settings) -> None:
    global _store, _provider, _settings
    _store, _provider, _settings = store, provider, settings


def get_store():
    return _store


def get_provider():
    return _provider


def get_settings():
    return _settings
```

```python
# clockwork/ids.py
from ulid import ULID


def new_id() -> str:
    return str(ULID())
```

Test rules:

- Tests need a real PostgreSQL. `CLOCKWORK_TEST_DATABASE_URL` names an empty database the tests may wipe. A local one is started with `podman run --rm -e POSTGRES_PASSWORD=test -p 5432:5432 docker.io/library/postgres:17`.
- `tests/conftest.py` provides these fixtures: `store` (a `PostgresStore` on the test database, migrated once per session, with every table truncated before each test), `provider` (a `FakeProviderClient`, 8.7), `client` (a FastAPI `TestClient` on `create_app()` with the store and provider configured and background jobs disabled), and helpers that create a user, an agent, a project or a ticket and return the object with a ready `Authorization` header.
- API tests are black-box: they call HTTP endpoints through `client` and assert on status codes and JSON. They reach into the store only to build data that no endpoint can produce, such as the report data of 9.6 or an old heartbeat.
- Tests never sleep. To make time pass they call `clock.set_for_tests(...)`; to run a job they call `sweep_once(...)` or `verify_once(...)` directly.

### 13.6 Migrations

Migration files are `clockwork/store/migrations/NNNN_name.sql`, applied in
numeric order: `0001_init.sql` (section 3) `0002_run_confidence.sql`
(D26) and `0003_record_only_types.sql` (D27). Reference code, a
method of `PostgresStore`:

```python
def migrate(self) -> None:
    folder = Path(__file__).parent / "migrations"
    with self.pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(7000)")   # one replica migrates at a time
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                     "version integer PRIMARY KEY, applied_at timestamptz NOT NULL)")
        applied = {row["version"] for row in
                   conn.execute("SELECT version FROM schema_migrations").fetchall()}
        for path in sorted(folder.glob("*.sql")):
            version = int(path.name.split("_")[0])
            if version not in applied:
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (version, applied_at) "
                             "VALUES (%s, now())", [version])
```

- The service calls `store.migrate()` at start-up, before the bootstrap of 11.6 and before it accepts requests.
- A migration file and its row in `schema_migrations` commit together or not at all.
- An applied migration file is never edited. A schema change is a new file.

### 13.7 Background jobs

When `CLOCKWORK_JOBS_ENABLED` is true, the lifespan in `main.py` starts two
daemon threads and stops them at shutdown.

```python
def start_jobs(store, provider, settings, stop: threading.Event) -> list[threading.Thread]:
    def loop(work, interval):
        while not stop.wait(interval):
            try:
                work()
            except Exception:
                logging.getLogger("clockwork.jobs").exception("job pass failed")

    def verify_pass():
        while verify_once(store, provider):
            pass

    threads = [
        threading.Thread(target=loop, daemon=True,
                         args=(lambda: sweep_once(store, settings), settings.sweep_interval_seconds)),
        threading.Thread(target=loop, daemon=True,
                         args=(verify_pass, settings.verify_interval_seconds)),
    ]
    for thread in threads:
        thread.start()
    return threads
```

Both jobs are safe to run in every replica at once: each unit of work is
guarded by a row lock (4.5, 8.5), so two replicas never process the same run
or generation twice. A job pass that raises is logged and the next pass runs
normally.

### 13.8 Container image and running

```dockerfile
FROM registry.suse.com/bci/python:3.14
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY clockwork ./clockwork
USER 1000
EXPOSE 8080
CMD ["python3", "-m", "uvicorn", "clockwork.main:app", "--host", "0.0.0.0", "--port", "8080"]
```

- `clockwork/main.py` ends with `app = create_app()`.
- Start-up order inside the lifespan: read settings, create the store, migrate, bootstrap, configure `runtime`, enter the MCP lifespan (6.1), start the jobs. Shutdown reverses it.
- A liveness probe uses `/healthz`, a readiness probe `/readyz` (5.11).
- The service speaks plain HTTP. TLS, host filtering and rate limiting belong to the reverse proxy in front of it.
- Logs go to standard output, one line per event, through the standard `logging` module. Request bodies, tokens and provider keys are never logged.

### 13.9 Scaling notes

How the design meets "ready for others to adopt at scale" (D17):

- The process holds no state between requests, so replicas are added behind a load balancer with no coordination. Sessions, claims and job progress all live in PostgreSQL.
- Claims use `SKIP LOCKED` (4.6): many dispatchers asking at once each get a different ticket without waiting or retrying.
- Heartbeats update one row in place and touch no index (3.9). One thousand running agents produce about 33 small writes per second.
- Each replica needs `CLOCKWORK_DB_POOL_MAX` connections at most. With many replicas, put a connection pooler in front of PostgreSQL; the locks used here are all transaction-scoped and work through a pooler in transaction mode.
- The event lock of 3.12 serializes event inserts at commit time. It bounds the service at roughly the number of commits one connection can make per second. This is the first place to revisit if a deployment exceeds a few hundred ticket actions per second; nothing else in the API depends on how the ordering is produced.
- Report queries read `runs` by `finished_at` range. Keep report ranges bounded; a deployment with years of runs adds a read replica for reports without changing the service.
