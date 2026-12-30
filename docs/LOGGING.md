# Logging and timings: what the server records and how to use it

This file explains how the backend logs work, which timings it records, and how to read the logs when the app runs on more than one machine. The code is in `backend/app/logging_config.py`, the request-scoped counters are in `backend/app/request_context.py`, and the SQL timing hook is in `backend/app/database.py`.

## 1. The one-line summary

- Every log line is one JSON object written to standard output.
- Every HTTP request gets a `request_id`. The same id is on every log line of that request, and in the `X-Request-ID` response header.
- Every response log line has a `duration_ms` field: the full time the server took to answer.
- Every response log line also has `sql_queries` (how many SQL statements the request ran) and `sql_ms` (their total time). Use these to find slow requests and N+1 requests.
- Every SQL statement is timed. A slow statement logs a `slow_query` warning.
- Log lines carry the `user_id` once the request is authenticated.

Because each line is a separate JSON object, a central collector (Loki, CloudWatch, Datadog, an ELK stack) can read the fields without parsing text. Because the `request_id` comes from the `X-Request-ID` header when a proxy sends one, you can follow one user action across several instances.

## 2. A sample line

```json
{"ts": "2026-12-28T10:15:22.431+00:00", "level": "INFO", "logger": "app.http", "message": "http_request", "request_id": "8d0c2f1a4b5e4c6d9a0b1c2d3e4f5a6b", "user_id": 12, "method": "GET", "path": "/chat/conversations", "client_ip": "203.0.113.7", "status": 200, "duration_ms": 18.4, "sql_queries": 4, "sql_ms": 2.71}
```

| Field | Meaning |
| --- | --- |
| `ts` | Time of the event in UTC, ISO 8601 with milliseconds. |
| `level` | `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL`. |
| `logger` | Which part of the app wrote the line, for example `app.http` or `app.sql`. |
| `message` | Short event name, such as `http_request`, `slow_query` or `ws_connected`. |
| `request_id` | id of the HTTP request or WebSocket connection. Not present outside a request. |
| `user_id` | id of the signed-in user. Present after authentication. |
| `duration_ms` | Time in milliseconds for the timed operation. |
| `sql_queries` | On `http_request`: number of SQL statements the request ran. 0 when the request hit no database. |
| `sql_ms` | On `http_request`: total time of those SQL statements, in milliseconds. |
| `error` | Stack trace of an exception, when there is one. |

Other fields depend on the event. See the table in section 4.

## 3. Settings

All of these are environment variables, read through `backend/app/config.py`:

| Variable | Default | Effect |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | Smallest level that is written. Use `DEBUG` while you look for a problem, `WARNING` in a very busy or quiet setup. |
| `LOG_FORMAT` | `json` | `json` for log collectors. `text` for a person reading a terminal. |
| `SLOW_REQUEST_MS` | `1000` | A request slower than this logs `http_request` at `WARNING` instead of `INFO`. |
| `SQL_QUERY_WARN_COUNT` | `10` | A request that runs this many SQL statements or more logs `http_request` at `WARNING` instead of `INFO`. Use it to find N+1 requests. |
| `SLOW_QUERY_MS` | `200` | A SQL statement at or above this time logs `slow_query` at `WARNING`. |
| `LOG_SQL` | `0` (off) | Set to `1` to log every SQL statement as `sql_query` at `INFO`. |

The SQL log never includes the query parameters. Parameters can hold password hashes and email addresses, so only the statement text is written.

## 4. Events and what they time

| Message | Logger | Level | Written when | Extra fields |
| --- | --- | --- | --- | --- |
| `http_request` | `app.http` | `INFO`, or `WARNING` when status is 500+, the request is slow, or `sql_queries` is at or above `SQL_QUERY_WARN_COUNT` | End of every HTTP request | `method`, `path`, `client_ip`, `status`, `duration_ms`, `sql_queries`, `sql_ms` |
| `http_request_failed` | `app.http` | `ERROR` | A handler raised an exception | same fields as `http_request`, plus `error` |
| `slow_query` | `app.sql` | `WARNING` | A SQL statement took at least `SLOW_QUERY_MS` | `duration_ms`, `sql` |
| `sql_query` | `app.sql` | `INFO` | Every statement, only when `LOG_SQL=1` | `duration_ms`, `sql` |
| `startup_complete` | `app.main` | `INFO` | The app finished its startup work | `redis_cache`, `serverless`, `purge_task`, `duration_ms` |
| `schema_outdated` | `app.main` | `ERROR` | Startup found tables or columns that the database does not have; the app stops | `missing` |
| `auth_registered` | `app.auth.auth` | `INFO` | A new account is created | `user_id` |
| `auth_login_succeeded` | `app.auth.auth` | `INFO` | A correct password | `user_id` |
| `auth_login_failed` | `app.auth.auth` | `WARNING` | Wrong password, unknown email or inactive account | `reason` |
| `auth_rate_limited` | `app.auth.auth` | `WARNING` | A login or register attempt hit the rate limit | `action`, `retry_after_s` |
| `ws_connected` | `app.routers.messaging` | `INFO` | A chat socket passed the ticket check | `user_id` |
| `ws_rejected` | `app.routers.messaging` | `WARNING` | A socket had a bad origin or a bad ticket | `reason` |
| `ws_disconnected` | `app.routers.messaging` | `INFO` | A socket closed, for any reason | `seconds`, `frames` |
| `ws_message_saved` | `app.routers.messaging` | `DEBUG` | A chat message is saved to the database | `conversation_id`, `duration_ms` |
| `ws_idle_timeout` | `app.routers.messaging` | `INFO` | A socket sent nothing for 90 seconds and is closed | `idle_seconds` |
| `ws_message_save_failed` | `app.routers.messaging` | `ERROR` | Saving a WebSocket message failed | `conversation_id`, `error` |
| `cache_hit`, `cache_miss` | `app.cache` | `DEBUG` | A first-page read checks Redis | `conversation_id`, `duration_ms` (`items` on a hit) |
| `cache_populated` | `app.cache` | `DEBUG` | Messages are written to Redis after a database read | `conversation_id`, `items`, `duration_ms` |
| `cache_message_added` | `app.cache` | `DEBUG` | A new message is added to Redis | `conversation_id`, `duration_ms` |
| `cache_paused` | `app.cache` | `WARNING` | A Redis error paused the cache for 30 seconds | `seconds`, `reason`, `error` |
| `cache_entry_dropped` | `app.cache` | `WARNING` | A stored cache entry could not be read and was removed | `conversation_id`, `error` |
| `chat_list_cache_hit` | `app.cache` | `DEBUG` | A user's chat list came from Redis | `items`, `duration_ms` |
| `chat_list_cache_miss` | `app.cache` | `DEBUG` | A user's chat list is not in Redis | `duration_ms` |
| `chat_list_cache_stored` | `app.cache` | `DEBUG` | A chat list was written to Redis after a database read | `items`, `duration_ms` |
| `chat_list_cache_invalidated` | `app.cache` | `DEBUG` | Cached chat lists were cleared after a change | `users`, `duration_ms` |
| `chat_list_cache_dropped` | `app.cache` | `WARNING` | A stored chat list could not be read and was removed | `error` (stack trace) |
| `purged_expired_messages` | `app.chat_manager` | `INFO` when rows were deleted, `DEBUG` when 0 | The hourly cleanup task ran | `deleted`, `duration_ms` |

Warnings and errors from the cache (Redis errors pause the cache for 30 seconds) and from failed database writes also go to this format with the request id, so a failure can be tied to the request that caused it.

How the SQL counters work: the request middleware puts a small `RequestStats` object in a ContextVar before the route runs. The SQL hooks in `database.py` add one statement and its time to that object only when a request is active. Startup and purge-task queries are still timed and logged, but they are not added to some other request's totals. The `sql_ms` value is the time of the statements themselves. It can be smaller than `duration_ms`, which also covers password hashing, JSON work and network time.

## 5. Request ids

- The middleware reads `X-Request-ID` from the incoming request. If it is missing, it generates a random 32-character id. A value from a client is cut to 64 characters.
- The id is added to the response as `X-Request-ID`, so a user can report it and you can find the exact request.
- Every log line written while that request runs (including SQL and cache lines) carries the same `request_id`.
- A WebSocket connection is not an HTTP request. It gets an id of the form `ws-<16 hex characters>` for all its lines.
- To keep an id from an API gateway or another service, forward the `X-Request-ID` header. Do not let untrusted clients choose an id for a request they did not start unless your proxy replaces it.

## 6. Using the logs on one machine

```bash
cd backend
export DATABASE_URL="postgresql+asyncpg://chat:chat@localhost:5432/chat"
export SECRET_KEY="local-only-secret-key-0123456789abcdef0123456789"

# Readable text, with debug detail:
LOG_FORMAT=text LOG_LEVEL=DEBUG .venv/bin/uvicorn app.main:app --reload

# JSON, then filter with jq:
.venv/bin/uvicorn app.main:app | jq 'select(.message == "slow_query")'
.venv/bin/uvicorn app.main:app | jq 'select(.request_id == "8d0c2f1a4b5e4c6d9a0b1c2d3e4f5a6b")'
```

To find slow requests and N+1 requests from a JSON log stream:

```bash
# Requests that took 500 ms or more, slowest first
jq -s 'map(select(.message == "http_request" and .duration_ms >= 500)) | sort_by(.duration_ms) | reverse' app.log

# Requests that ran many SQL statements: likely an N+1 loop
jq 'select(.message == "http_request" and .sql_queries >= 10)' app.log

# Requests that the server already flagged for many queries
jq 'select(.message == "http_request" and .level == "WARNING")' app.log

# Requests where SQL took most of the time
jq 'select(.message == "http_request" and .duration_ms > 0 and (.sql_ms / .duration_ms) > 0.7)' app.log

# Group by route to see which endpoint runs the most queries
jq -r 'select(.message == "http_request") | "\(.method) \(.path) queries=\(.sql_queries) sql_ms=\(.sql_ms) total_ms=\(.duration_ms)"' app.log | sort | uniq -c | sort -rn
```

What to look for:

- **Slow request:** `duration_ms` is high but `sql_ms` is low. The time goes to code or an external call, not to the database.
- **Slow database work:** `sql_ms` is close to `duration_ms`. Find the matching `slow_query` lines by `request_id` and check the statement and its indexes (section 9).
- **N+1 request:** `sql_queries` is high and grows with the number of rows, for example 12 for a list of 10 chats. The fix is one query with a join or window function, as `list_conversations` does in `messaging.py`. The route tests do not catch this; the `sql_queries` field does.

In Docker, the app writes to stdout, so `docker compose logs -f api` shows the lines. The compose file sets `LOG_FORMAT=json` and `LOG_LEVEL=INFO`.

## 7. Many instances (distributed setup)

The app does not ship logs to another service itself. It writes every line to stdout, and the platform collects stdout from each container or server:

- **Docker / Kubernetes**: the container runtime keeps stdout. A collector (for example Fluent Bit, Vector or Promtail) reads it and forwards it to the log store.
- **One shared store**: send every instance to the same place (Loki, CloudWatch Logs, Datadog Logs, ...) and keep the JSON fields. Do not join logs by file, since each instance has its own file.
- **Correlation**: search by `request_id` to see all lines of one request across services that pass `X-Request-ID`. Search by `user_id` to see one account's actions. Group `slow_query` lines by `sql` to find the statement that needs an index.
- **No logs in Redis**: the app does not put log lines into the Redis cache. The cache is allowed to fail and pause; logging must not depend on it.

Set the same log settings on every instance. If the collector expects a timestamp field named `time` or a level in lowercase, adjust `JsonFormatter` once in `backend/app/logging_config.py`.

## 8. Rules for new log lines

- Use `logger.info("event_name", extra={...})` with a short, stable event name in `message`. Do not build the message with an f-string: the changing values must be separate fields.
- Never log tokens, passwords, `SECRET_KEY`, WebSocket tickets or query parameters. Emails and message text are user data: log the `user_id` and the `conversation_id` instead.
- Log an event once, at the place where it happens. The request middleware already logs the status and duration of every HTTP request, so a route does not need its own "request finished" line.
- Use `WARNING` for things an operator must look at (failed login bursts, rate limits, slow queries, slow requests, requests with many queries). Use `ERROR` / `logger.exception` for failures that break an action.
- Use `DEBUG` for high-volume timing detail (cache hits, each saved message).
- Time code with `elapsed_ms(started)` from `app.logging_config` after `started = time.perf_counter()`, so every `duration_ms` value has the same unit and rounding.

## 9. Finding a missing index from the logs

`slow_query` shows the statement text and its `duration_ms`. To see why it is slow on Postgres, run:

```sql
EXPLAIN (ANALYZE, BUFFERS) <the statement>;
```

A `Seq Scan` on a large table with a filter on one column is the usual sign of a missing index. The index list and the queries each index serves are in `docs/DATA-MODEL.md` section 2. Section 10 below lists the query review done with this logger.

## 10. Query review and indexes added

All SQL in `backend/app` was checked against the indexes in `backend/app/models.py`:

| Query (file) | Filter / order | Index used |
| --- | --- | --- |
| `get_messages`, `get_conversation_messages` | `conversation_id = ?`, not expired, order by `sent_at`, `id` | `ix_messages_conv_created_id` |
| Newest message per chat and unread count (`messaging.py`) | `conversation_id IN (...)`, `expires_at > now`, `sent_at` | `ix_messages_conv_created_id`, `ix_messages_expires_at` |
| Purge task (`chat_manager.py`) | `expires_at <= now` | `ix_messages_expires_at` |
| Chat list and open direct chat (`messaging.py`) | `conversation_member.user_id = ?` | **new** `ix_conversation_member_user_id` |
| Discoverable users (`messaging.py`) | `user_regions.region_id IN (...)` | **new** `ix_user_regions_region_id` |
| Permission checks (`auth/permissions.py`) | link tables by `user_id` / `group_id` | primary keys, plus the new reverse indexes for deletes |
| Login and register (`auth/auth.py`) | `users.email`, `users.username` | `ix_users_email`, `ix_users_username` |

Six indexes were missing and are added in migration `f4c2a9b1d3e7`:

1. `ix_conversation_member_user_id` on `conversation_member(user_id)` is the most important one. The primary key is `(conversation_id, user_id)`, which cannot serve a lookup by `user_id` alone. Every chat list and every "open direct chat" call filters by `user_id`.
2. `ix_user_regions_region_id` on `user_regions(region_id)` serves the visibility check "who shares my region" and region deletes.
3. `ix_messages_sender_id` on `messages(sender_id)` serves the `ON DELETE CASCADE` cleanup when a user is deleted. Without it, Postgres scans the whole messages table.
4. `ix_user_groups_group_id` on `user_groups(group_id)` serves group deletes.
5. `ix_group_permissions_permission_id` on `group_permissions(permission_id)` serves permission deletes.
6. `ix_user_permissions_permission_id` on `user_permissions(permission_id)` serves permission deletes.

The same migration drops `ix_messages_conversation_id`, an old single-column index that `ix_messages_conv_created_id` already covers. No index was added for `conversations.type`: it has only two values, so an index on it would not help most queries. No index was added for `users.is_active` or `users.visibility` for the same reason.
