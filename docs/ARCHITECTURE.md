# Architecture: how the backend is put together

This file explains the layers of the backend and the rules each layer follows.
The aim is simple code that a new developer can read in one pass and change
without breaking another part of the app.

## 1. Layers and folders

```
backend/app/
  main.py              Composition root: create the FastAPI app, wire routers and middleware, run lifespan.
  config.py            Settings (environment variables), read once at import.
  database.py          Engine, session factory, and the SQL timing hooks.
  models.py            SQLAlchemy tables and relationships (the data model).
  schemas.py           Pydantic request and response shapes (the API contract).
  paginations.py       Cursor encoding/decoding and the generic CursorPage model.
  middleware.py        Pure ASGI middleware for security headers.
  logging_config.py    JSON/text log format, request logging middleware, setup_logging.
  request_context.py   Per-request values: request id, user id, SQL counters.
  rate_limit.py        In-process sliding-window limiter for auth endpoints.
  cache.py             Optional Redis cache; every failure turns into a cache miss.
  chat_manager.py      WebSocket connection registry and the expired-message purge task.
  auth/
    auth.py            Register, login, JWT and WebSocket ticket creation.
    dependencies.py    get_current_user: turn a Bearer token into a User.
    permissions.py     Permission classes, permission checks, default groups and CRUD seeding.
  routers/
    chat.py            Health, regions, visibility.
    users.py           Profile, user admin, groups, permissions.
    messaging.py       Chat list, direct chats, messages, WebSocket.
  services/
    message_services.py Reusable cursor-paginated message query.
```

The dependency direction is one way:

```
routers / services  ->  auth, cache, chat_manager  ->  models, database, request_context
main.py             ->  wires everything together
```

A router never builds its own engine or its own log format. A model never
imports a router. `config.py` has no imports from the rest of the app, so every
module can read settings without a circular import.

## 2. One HTTP request, step by step

1. **RequestLoggingMiddleware** (outermost) reads or creates `X-Request-ID`,
   stores it in `request_id_var`, creates an empty `RequestStats` in
   `request_stats_var`, and starts a timer. It adds `X-Request-ID` to the
   response and writes one `http_request` line at the end with `duration_ms`,
   `sql_queries` and `sql_ms`.
2. **SecurityHeadersMiddleware** adds the response security headers.
3. **CORSMiddleware** and **GZipMiddleware** handle browser access and
   compression.
4. The router runs. `Depends(IsAuthenticated())` or `Depends(require_permission_)`
   resolves the `User` through `get_current_user`, which also sets
   `user_id_var` so later log lines carry the user id.
5. The route talks to the database through the session from
   `get_async_session`, or through a service function that takes a session.
6. The SQLAlchemy hooks in `database.py` time every statement. They add each
   statement to the current request's `RequestStats` and log `slow_query` at
   `WARNING` when it crosses `SLOW_QUERY_MS`.
7. The response goes back out through the middleware chain. The logger writes
   the final `http_request` line with the totals.

## 3. Rules that keep the code clean

- **One place for one job.** Request-scoped values live in
  `request_context.py`. Log formatting lives in `logging_config.py`. SQL
  timing lives in `database.py`. Middleware that only sets headers lives in
  `middleware.py`.
- **Pure ASGI for middleware that shares request state.** `BaseHTTPMiddleware`
  runs the route in a child task, and ContextVars set there do not flow back to
  the outer logger. That is why the logger and the security headers use plain
  ASGI classes.
- **Errors at the route boundary.** Raise `HTTPException` with a short
  message. Do not return `None` or a raw exception that becomes a 500 from the
  response model.
- **No hidden N+1 queries.** A route that touches a list of conversations
  loads what it needs in a fixed number of queries (see `list_conversations`,
  which always runs three). Read the `sql_queries` field of the request log to
  keep it that way.
- **Secrets stay out of logs and URLs.** Tokens, passwords, WebSocket tickets
  and query parameters are never logged. The WebSocket takes a 30-second,
  single-use ticket instead of the access token.
- **The cache is optional.** Every cache call returns `None` or does nothing
  when Redis is down or slow. The database path is always correct.
- **Idempotent startup.** `ensure_crud_permissions` and `ensure_default_groups`
  can run on every start without creating duplicates.
- **Tests run on SQLite and Postgres.** Use standard SQL and the shared
  `run_sql` helper so one test suite covers both engines.

## 4. Adding a feature: the usual order

1. Table change in `models.py` and an Alembic migration in `backend/alembic/versions/`.
2. Request and response models in `schemas.py`.
3. Reusable database logic in `app/services/` if more than one route needs it.
4. Endpoint in the right router, with the smallest permission it needs.
5. A test in `backend/tests/` that covers the happy path and the denied path.
6. Run `ruff`, `pytest`, and `bandit` (the CI pipeline runs the same steps).

## 5. Chat socket events

The chat socket (`/chat/ws`) uses small JSON frames. `backend/app/routers/messaging.py` handles them; `frontend/src/hooks/useChatSocket.js` opens the socket and reconnects.

| Direction | Event | Fields | Purpose |
| --- | --- | --- | --- |
| client to server | `message` | `conversation_id`, `content`, `client_id` | Save a message. `client_id` is the sender's temporary id for the optimistic view. |
| client to server | `typing` | `conversation_id` | Tell the other members that this user is typing. Nothing is stored. |
| client to server | `ping` | none | Keep an idle socket alive; the server closes a socket after 90 s with no frame. |
| server to client | `message` | `message`, `client_id` | A saved message, sent to every member including the sender's other tabs. |
| server to client | `delivered` | `conversation_id`, `user_id`, `at` | That member's open socket received the message. |
| server to client | `read` | `conversation_id`, `user_id`, `at` | That member marked the chat read. |
| server to client | `typing` | `conversation_id`, `user_id`, `username` | Another member is typing. |
| server to client | `error` | `detail`, optional `client_id` | A frame failed. `client_id` lets the sender mark that pending message as not sent. |

The client reconnects with a growing delay, stops after 5 automatic retries, and shows a `Reconnect` button. The browser's `online` event starts a fresh round of retries.

## 6. Where to read more

- `docs/DATA-MODEL.md`: tables, relationships, indexes.
- `docs/LOGGING.md`: log fields, events, timings, how to find slow and N+1 requests.
- `docs/CI-CD.md`: the pipeline, Docker, and the Postgres test job.
