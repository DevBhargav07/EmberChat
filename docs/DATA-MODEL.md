# Data model: what this application stores and where

This is the one file to read when you need to know what data the chat app holds, how the parts relate, and how long each piece lives. The source of truth is `backend/app/models.py`; this document explains it.

## 1. Where data lives

The app keeps data in four places. Each one has a different job.

| Place | What lives there | Survives a restart? |
| --- | --- | --- |
| **Database** (Postgres in production, SQLite for local tests) | Users, groups, permissions, regions, chats, messages | Yes |
| **Redis** | A short copy of the newest messages of each chat | No. It is a cache only. Lose it and the app still works. |
| **Server memory** | Open WebSocket connections, login/register rate counters | No |
| **Browser** (`localStorage`) | Login token and a copy of the user's name, groups and permissions | Yes, until the user logs out or clears the site data |

The rule is simple: **the database holds the truth.** Redis, memory and the browser hold copies that can be rebuilt.

## 2. Tables and how they relate

```text
                +-----------+        +-------------+
                |  regions  |<------>| user_regions |<------+
                +-----------+        +-------------+       |
                                                           |
+-------+     +-------------+    +--------------+     +---------+
| users |<--->|  user_groups |--->|    groups    |     |   (users)|
+-------+     +-------------+    +--------------+     +---------+
    ^                                  ^
    |                +-----------------+------------------+
    |                |                 |                  |
    |        +---------------+  +----------------+  +----------------+
    +------->| user_permissions| | group_permissions| |  permissions   |
             +---------------+  +----------------+  +----------------+

+---------------+      +----------------------+      +----------+
| conversations |<---->| conversation_member  |----->|  users   |
+---------------+      +----------------------+      +----------+
       ^
       | 1 : many
+----------+     +---------+
| messages |---->|  users  |  (sender)
+----------+     +---------+
```

### `users` — one row per account

| Column | Type | Notes |
| --- | --- | --- |
| `id` | integer, primary key | |
| `email` | text, unique | Used to log in. The login form field is named `username` but holds the email. |
| `username` | text, unique | 5 to 150 characters. Shown in chats. |
| `password` | text | **Never the clear password.** Argon2 hash of the SHA-256 of the password. |
| `is_active` | boolean | An inactive user cannot open a WebSocket and cannot log in. |
| `is_superuser` | boolean | Passes every permission check. |
| `created_at` | timestamp | Set by the database on insert. |
| `visibility` | enum: `everyone`, `region`, `nobody` | Who may find this user in `/chat/users`. Default `nobody`. |

### `regions` and `user_regions` — who is in which region

- `regions`: `id`, `name` (unique). An admin-defined area, such as a city or a team.
- `user_regions`: `user_id` + `region_id` as the primary key. A many-to-many link. A user with visibility `region` is visible only to users who share a region.

### `permissions` — one row per named right

| Column | Notes |
| --- | --- |
| `id` | Primary key |
| `model_name` | Table the permission belongs to, or `chat` for `start_chat` |
| `codename` | Unique name the code checks, such as `view_users` or `start_chat` |
| `name` | Human label, such as `Can view users` |
| `description` | Optional text |

The app creates most rows itself on startup (section 5).

### `groups`, `user_groups`, `group_permissions`, `user_permissions` — how rights are given

- `groups`: `id`, `name` (unique). Examples: `Admin`, `Manager`, `Moderator`, `Support`, `Member`, `Guest`.
- `user_groups`: links a user to a group.
- `group_permissions`: links a group to a permission.
- `user_permissions`: links a user **directly** to a permission, outside any group.

A user has permission `X` when the user is a superuser, **or** has a direct `user_permissions` row for `X`, **or** belongs to a group that has `group_permissions` for `X`. This logic lives in `check_permission()` in `backend/app/auth/permissions.py`.

### `conversations` and `conversation_member` — who talks to whom

- `conversations`: `id`, `type` (`direct` today; `group` is planned), `created_at`.
- `conversation_member`: `conversation_id` + `user_id` as the primary key, plus:
  - `role`: `member` by default.
  - `joined_at`: when the user joined.
  - `last_read_at`: nullable. The unread count is the number of live messages from other people sent after this time. A null value means "never read", so every message counts.
  - `last_delivered_at`: nullable. The time this member's open app last received a message. An online recipient gets it set when the message is pushed; an offline recipient gets it set when they mark the chat read.

Opening a direct chat twice returns the same conversation: the code searches for a `direct` conversation that has both users as members.

### Delivery and read receipts

- **Sent:** the server saved the message. The sender sees the message at once with a clock icon. When the server confirms, the clock becomes one tick and the time is the server time.
- **Received:** the recipient's open chat socket got the message. The server sets `last_delivered_at` and sends a `delivered` event. The sender sees a double tick labelled "Received".
- **Seen:** the recipient marked the chat read (`POST /chat/conversations/{id}/read`). The server sets `last_read_at` and `last_delivered_at` and sends a `read` event. The sender sees a blue double tick labelled "Seen".
- The sender's screen compares each message's `sent_at` with `other_last_delivered_at` and `other_last_read_at` from the chat list. One timestamp covers every older message.
- A recipient who was offline is not marked "received" until they read the chat. This matches a phone that was switched off.

### `messages` — the chat content

| Column | Type | Notes |
| --- | --- | --- |
| `id` | integer, primary key | Also the pagination cursor: "older than `id`". |
| `conversation_id` | integer, FK to `conversations.id`, `ON DELETE CASCADE` | |
| `sender_id` | integer, FK to `users.id`, `ON DELETE CASCADE` | |
| `content` | text | The socket handler strips the text and keeps at most 4000 characters. |
| `sent_at` | timestamp with time zone | When the message was sent. |
| `expires_at` | timestamp with time zone | `sent_at` + 24 hours. Stored per row, so a custom timer later needs no schema change. |

### Indexes

An index makes a filtered or sorted query fast, at the cost of a little write time. These exist today:

| Table | Index | Columns | Serves |
| --- | --- | --- | --- |
| `users` | `ix_users_email` (unique) | `email` | Login lookup, duplicate check |
| `users` | `ix_users_username` (unique) | `username` | Duplicate check, profile update |
| `regions` | `ix_regions_name` (unique) | `name` | Duplicate check |
| `permissions` | `ix_permissions_codename` (unique) | `codename` | Permission checks, startup seed |
| `groups` | `ix_groups_name` (unique) | `name` | Duplicate check |
| `user_regions` | `ix_user_regions_region_id` | `region_id` | Visibility discovery ("who shares my region"), region delete |
| `user_groups` | `ix_user_groups_group_id` | `group_id` | Group delete (foreign key cleanup) |
| `group_permissions` | `ix_group_permissions_permission_id` | `permission_id` | Permission delete (foreign key cleanup) |
| `user_permissions` | `ix_user_permissions_permission_id` | `permission_id` | Permission delete (foreign key cleanup) |
| `conversation_member` | `ix_conversation_member_user_id` | `user_id` | Chat list, opening a direct chat, WebSocket membership |
| `messages` | `ix_messages_conv_created_id` | `conversation_id, sent_at, id` | Newest page of a chat, cursor pages, last message per chat, unread counts |
| `messages` | `ix_messages_expires_at` | `expires_at` | Purge task, every "not expired yet" filter |
| `messages` | `ix_messages_sender_id` | `sender_id` | User delete (foreign key cleanup) |

Primary keys already index `(conversation_id, user_id)` on `conversation_member` and `(user_id, group_id)` on the link tables. A query that filters only on the second column of a primary key, such as `conversation_member.user_id`, cannot use that key. That is why the reverse indexes above exist. Postgres does not add an index for a foreign key by itself, so a delete cascade would scan the whole table without them.

There is no separate index for `messages.conversation_id`, because `ix_messages_conv_created_id` starts with that column. Migration `f4c2a9b1d3e7` drops the old single-column `ix_messages_conversation_id` from migrated databases and adds the six new indexes. `docs/LOGGING.md` lists which query uses which index and how slow queries are logged.

## 3. Rules the data follows

### Message lifetime

- A message lives **24 hours** (`MESSAGE_TTL` in `backend/app/chat_manager.py`). This is the one place to change it.
- Every read filters `expires_at > now`, so an expired message disappears at once, even before it is deleted.
- A background task deletes expired rows every hour. It runs only in long-lived processes (local dev, uvicorn, containers). On a serverless host (`VERCEL` is set) it does not run, and reads still hide old rows.

### Deletes

- Deleting a conversation or a user removes that row's messages and members (`ON DELETE CASCADE`).
- `conversation_member` and `user_permissions` and the other link tables use plain foreign keys; remove the link rows before you remove a group or a permission.

### Who can see a user

A user is listed in `/chat/users` when `is_active` is true and one of these holds:

- `visibility` is `everyone`, or
- `visibility` is `region` and the two users share at least one region.

`visibility` is `nobody` by default. A new user is hard to find until they choose to be visible.

### Starting a new direct chat

The other user must be visible to you, **and** you need `start_chat`, **or** be a superuser. Reopening an existing direct chat needs no permission.

### Login data

- An access token is a signed JWT (HS256, key `SECRET_KEY`) that lives **2 hours**. It carries `sub` (user id), `groups`, `permissions` and `exp` (expiry). The server does not store it. A changed group or permission takes effect when the token is renewed or the user logs in again.
- A **WebSocket ticket** is a second JWT with `scope: "ws"` that lives **30 seconds**. The browser trades a normal token for a ticket, so the long token never appears in a URL. The server does not store tickets either.
- Password checks and the ticket check are signed, not stored. To revoke every token of every user at once, change `SECRET_KEY`.

## 4. Redis cache

The cache only holds **messages** of the first page of a chat. Keys for conversation `N`:

| Key | Type | TTL | Meaning |
| --- | --- | --- | --- |
| `chat:conv:N:recent` | sorted set | 24 h (same as a message) | Up to 100 newest messages as JSON. The score is the message id, so the order matches the database. |
| `chat:conv:N:ready` | string | 10 min | `"1"` = filled from a full 100-message window, so older rows may exist. `"0"` = the whole chat fits in the cache. |
| `chat:user:N:conversations` | string (JSON list) | 60 s | The chat list of user N. It is cleared at once when a message is sent, a chat is read, or a new direct chat opens. |

- Reads use the message cache only when no `before` cursor is given.
- The chat list cache is per user. A cache hit skips the three list queries. A miss builds the list from the database and stores it.
- Without a `ready` key, the cache is a miss. A message added to an empty cache is never served as the whole chat.
- More than 10 minutes old, the ready flag expires and the next read refills from the database.
- On a Redis error the cache pauses for **30 seconds** and all reads go to the database. A dead cache cannot break chat.
- A corrupt entry is treated as a miss and both keys are deleted, so the next read refills them.

If `REDIS_URL` is empty, there is no cache at all. That is the default in tests.

## 5. Data the app writes by itself on startup

`lifespan` in `backend/app/main.py` runs these steps on every start:

1. `create_all` creates any missing table from the models. Existing tables are not changed.
2. `ensure_crud_permissions` adds a permission for each model table: `view_<table>`, `add_<table>`, `change_<table>`, `delete_<table>`. It skips the three link tables `user_groups`, `group_permissions`, `user_permissions`. It also adds `start_chat` with `model_name` = `chat`. Each insert is skipped when the codename already exists.
3. `ensure_default_groups` creates six role groups:
   - `Admin`: every permission.
   - `Manager`: every permission except codenames that start with `delete_`.
   - `Moderator`: view and change users, view groups, view conversations and messages, delete messages, start chats.
   - `Support`: view and change users, view conversations and messages, start chats.
   - `Member`: view users, regions, conversations and messages, start chats.
   - `Guest`: view conversations and messages, start chats.
4. The first superuser (lowest id) is added to `Admin`.

All of this is safe to run again: a second start adds nothing twice.

There is **no seed user**. Create the first account with `POST /auth/register`, then make it a superuser in the database:

```sql
UPDATE users SET is_superuser = TRUE WHERE email = 'you@example.com';
```

The next start adds that account to `Admin`.

## 6. Server memory (lost on restart)

| Item | Where | Bounds |
| --- | --- | --- |
| Open WebSocket connections | `manager.active` in `chat_manager.py`: user id -> set of sockets | One person can have many tabs. A socket closes after 90 s with no frame and after 120 frames in a minute. Closed sockets are removed. |
| Login rate limit | `login_limiter`: 5 tries per 5 minutes per (IP, email) | A map of at most 20,000 keys; idle keys are pruned once it passes 10,000. |
| Register rate limit | `register_limiter`: 20 sign-ups per hour per IP | Same pruning. |
| Purge task | One `asyncio` task | Started on boot, cancelled and awaited on shutdown. |

The rate limiters are per process. Two workers allow twice the attempts. A Redis-backed limiter would fix that.

## 7. Browser storage

`localStorage` in the frontend holds:

| Key | Content |
| --- | --- |
| `access_token` | The 2-hour JWT. Sent as `Authorization: Bearer ...`. |
| `username`, `user_id`, `groups`, `permissions`, `is_superuser` | A copy of the login response, used to draw the UI |
| `theme`, `sidebar_collapsed` | UI preferences |

All keys except the two UI preferences are removed on logout, including a logout from another tab. Any script on the page can read `localStorage`; that is why the token lives only 2 hours. An httpOnly cookie would keep it out of reach of scripts, but that is a separate change.

The chat page also keeps the last chat list and people list in memory (not in `localStorage`) while the tab stays open. The copy is tied to the logged-in user and trusted for 30 seconds. After that, the old list shows first and refreshes in the background.

## 8. Migrations

The tables are versioned with Alembic in `backend/alembic/versions/`. CI fails when the folder has more than one head. A change to a model needs three steps:

1. Edit the model in `backend/app/models.py`.
2. Create the migration: `alembic revision --autogenerate -m "short description"`.
3. Read the new file and fix it. Autogenerate can miss index or server-default changes.

The startup `create_all` makes a fresh database usable, but it never alters an existing table. On a database that already holds data, only migrations change the schema. The CI Postgres job runs `alembic upgrade head` on an empty database before the tests, so a broken migration fails there.

## 9. Where data lives during tests

| Test run | Database | Cache |
| --- | --- | --- |
| `backend` CI job and a local `pytest` | SQLite file `backend/test_ci.db`, deleted at start and end | `fakeredis` in memory, or none |
| `cache` CI job | SQLite file | Real Redis, database 15, flushed by the tests |
| `postgres` CI job and a local run with `DATABASE_URL=postgresql+asyncpg://...` | Postgres service `chat_test`, migrated first | none |

The tests change data outside the app in two places, `promote_to_superuser` and the cache test that deletes message rows. Both use `run_sql()` in `backend/tests/test_app.py`, which works on SQLite and Postgres. That is why the same tests run on both databases.

## 10. Data safety checklist before a schema change

- Does the new column have a default, or is it nullable? A `NOT NULL` column without a default fails on a table that already has rows.
- Does a delete need `ON DELETE CASCADE`? Check every table that points at the one you remove.
- Is the column a boolean or a timestamp? Write the migration for Postgres first. SQLite accepts almost any type, Postgres does not.
- Does the change add an index that the common query already has? One good index beats two overlapping ones.
- Run `pytest -q` on SQLite **and** on Postgres before you merge.
