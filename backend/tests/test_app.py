"""End-to-end checks for the security and chat behaviour we rely on."""

import uuid

import pytest
from sqlalchemy import create_engine, text
from starlette.websockets import WebSocketDisconnect

from app.config import settings


def run_sql(statement: str, **params) -> None:
    """Run one statement outside the app's async session (test setup only).

    Works for SQLite and Postgres, so the same tests run on both.
    """
    # +asyncpg -> +psycopg2: psycopg2-binary is in requirements.txt, psycopg3 is not.
    sync_url = settings.database_url.replace("+aiosqlite", "").replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url)
    try:
        with engine.begin() as connection:
            connection.execute(text(statement), params)
    finally:
        engine.dispose()


def promote_to_superuser(user_id: int) -> None:
    """Give a test account the privileges the real app grants via groups."""
    # TRUE works on both: Postgres wants a boolean, SQLite accepts the keyword.
    run_sql("UPDATE users SET is_superuser = TRUE WHERE id = :id", id=user_id)


def _credentials() -> dict:
    suffix = uuid.uuid4().hex[:10]
    return {
        "email": f"user-{suffix}@example.com",
        "username": f"user{suffix}",  # username min length is 5
        "password": "StrongPass123!",
    }


def register(client, credentials: dict):
    return client.post("/auth/register", json=credentials)


def login(client, credentials: dict) -> dict:
    response = client.post(
        "/auth/login",
        data={"username": credentials["email"], "password": credentials["password"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def auth_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def new_user(client) -> tuple[dict, dict]:
    credentials = _credentials()
    assert register(client, credentials).status_code == 201
    return credentials, login(client, credentials)


def make_visible(client, session: dict, visibility: str = "everyone", region_ids=None) -> None:
    """Set a user's visibility so they can discover and chat with others."""
    response = client.put(
        "/chat/me/visibility",
        headers=auth_headers(session["access_token"]),
        json={"visibility": visibility, "region_ids": region_ids or []},
    )
    assert response.status_code == 200, response.text


# --------------------------------------------------------------------- basics


def test_health(client):
    response = client.get("/chat/health")
    assert response.status_code == 200
    assert response.json() == {"response": "ok"}


def test_security_headers(client):
    response = client.get("/chat/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "camera=()" in response.headers["Permissions-Policy"]


def test_hsts_only_for_https(client):
    assert "Strict-Transport-Security" not in client.get("/chat/health").headers
    forwarded = client.get("/chat/health", headers={"x-forwarded-proto": "https"})
    assert "max-age=31536000" in forwarded.headers["Strict-Transport-Security"]


# ------------------------------------------------------------------ auth flow


def test_register_and_login_do_not_leak_password(client):
    credentials = _credentials()
    created = register(client, credentials)
    assert created.status_code == 201
    body = created.json()
    assert "password" not in body
    assert body["email"] == credentials["email"]

    token = login(client, credentials)
    assert token["token_type"] == "bearer"
    assert token["access_token"]
    assert token["user_id"] > 0


def test_short_password_is_rejected(client):
    credentials = _credentials()
    credentials["password"] = "short"
    assert register(client, credentials).status_code == 422


def test_duplicate_email_is_rejected(client):
    credentials = _credentials()
    assert register(client, credentials).status_code == 201
    again = dict(credentials, username=f"other{uuid.uuid4().hex[:8]}")
    assert register(client, again).status_code == 400


def test_register_lowercases_email_and_login_ignores_case_and_spaces(client):
    credentials = _credentials()
    mixed_email = f"Mixed-{uuid.uuid4().hex[:8]}@Example.COM"
    payload = dict(credentials, email=mixed_email)
    created = register(client, payload)
    assert created.status_code == 201
    assert created.json()["email"] == mixed_email.lower()

    response = client.post(
        "/auth/login",
        data={"username": f"  {mixed_email.upper()}  ", "password": credentials["password"]},
    )
    assert response.status_code == 200
    assert response.json()["access_token"]


def test_profile_returns_id_and_direct_permissions(client):
    _, session = new_user(client)
    response = client.get("/users/me", headers=auth_headers(session["access_token"]))
    assert response.status_code == 200
    profile = response.json()
    assert profile["id"] == session["user_id"]
    assert isinstance(profile["permissions"], list)


def test_user_list_includes_groups_and_permissions(client):
    _, admin = new_user(client)
    promote_to_superuser(admin["user_id"])
    _, member = new_user(client)
    response = client.get("/users/", headers=auth_headers(admin["access_token"]))
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()}
    assert member["user_id"] in rows
    assert rows[member["user_id"]]["groups"] == []
    assert rows[member["user_id"]]["permissions"] == []
    assert isinstance(rows[admin["user_id"]]["groups"], list)
    assert isinstance(rows[admin["user_id"]]["permissions"], list)


def test_login_lockout_after_repeated_failures(client):
    credentials, _ = new_user(client)
    bad = {"username": credentials["email"], "password": "wrong-password"}
    for _ in range(5):
        assert client.post("/auth/login", data=bad).status_code == 401

    blocked = client.post("/auth/login", data=bad)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1


# --------------------------------------------------------------- authorization


def test_endpoints_require_authentication(client):
    for path in ("/users/me", "/users/", "/chat/conversations", "/chat/users"):
        assert client.get(path).status_code == 401, path
    assert client.post("/chat/ws-ticket").status_code == 401


def test_user_list_requires_permission(client):
    _, session = new_user(client)
    response = client.get("/users/", headers=auth_headers(session["access_token"]))
    assert response.status_code == 403


def test_ws_ticket_is_short_lived_and_scoped(client):
    _, session = new_user(client)
    response = client.post(
        "/chat/ws-ticket", headers=auth_headers(session["access_token"])
    )
    assert response.status_code == 200
    assert response.json()["expires_in"] == 30
    assert response.json()["ticket"]


def test_access_token_is_not_accepted_as_ws_ticket(client):
    _, session = new_user(client)
    token = session["access_token"]
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/chat/ws?ticket={token}") as ws:
            ws.receive_json()
    assert closed.value.code == 4401


def test_foreign_origin_is_rejected_for_socket(client):
    _, session = new_user(client)
    ticket = client.post(
        "/chat/ws-ticket", headers=auth_headers(session["access_token"])
    ).json()["ticket"]
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(
            f"/chat/ws?ticket={ticket}", headers={"origin": "https://evil.example"}
        ) as ws:
            ws.receive_json()
    assert closed.value.code == 4403


# ------------------------------------------------------------------ chat flow


def test_chat_round_trip_over_websocket(client):
    alice_creds, alice = new_user(client)
    promote_to_superuser(alice["user_id"])
    make_visible(client, alice)
    bob_creds, bob = new_user(client)

    # Bob must be discoverable before Alice may start a chat with him.
    made_visible = client.put(
        "/chat/me/visibility",
        headers=auth_headers(bob["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    assert made_visible.status_code == 200, made_visible.text

    people = client.get("/chat/users", headers=auth_headers(alice["access_token"]))
    assert any(p["id"] == bob["user_id"] for p in people.json())

    opened = client.post(
        "/chat/conversations/direct",
        headers=auth_headers(alice["access_token"]),
        json={"user_id": bob["user_id"]},
    )
    assert opened.status_code == 200, opened.text
    conversation_id = opened.json()["id"]

    # Opening the same direct chat twice must reuse it, not create a duplicate.
    again = client.post(
        "/chat/conversations/direct",
        headers=auth_headers(alice["access_token"]),
        json={"user_id": bob["user_id"]},
    )
    assert again.json()["id"] == conversation_id

    ticket = client.post(
        "/chat/ws-ticket", headers=auth_headers(alice["access_token"])
    ).json()["ticket"]

    with client.websocket_connect(f"/chat/ws?ticket={ticket}") as ws:
        ws.send_json(
            {"type": "message", "conversation_id": conversation_id, "content": "hello bob"}
        )
        event = ws.receive_json()
        assert event["type"] == "message"
        assert event["message"]["content"] == "hello bob"
        message_id = event["message"]["id"]

    page = client.get(
        f"/chat/conversations/{conversation_id}/messages",
        headers=auth_headers(alice["access_token"]),
        params={"limit": 10},
    )
    assert page.status_code == 200
    assert [m["id"] for m in page.json()["items"]] == [message_id]

    bob_list = client.get(
        "/chat/conversations", headers=auth_headers(bob["access_token"])
    ).json()
    bob_conversation = next(c for c in bob_list if c["id"] == conversation_id)
    assert bob_conversation["last_message"]["id"] == message_id
    assert bob_conversation["unread_count"] == 1

    assert (
        client.post(
            f"/chat/conversations/{conversation_id}/read",
            headers=auth_headers(bob["access_token"]),
        ).status_code
        == 204
    )
    bob_list = client.get(
        "/chat/conversations", headers=auth_headers(bob["access_token"])
    ).json()
    assert next(c for c in bob_list if c["id"] == conversation_id)["unread_count"] == 0


def test_message_pagination_and_membership(client):
    alice_creds, alice = new_user(client)
    promote_to_superuser(alice["user_id"])
    make_visible(client, alice)
    bob_creds, bob = new_user(client)
    outsider_creds, outsider = new_user(client)

    client.put(
        "/chat/me/visibility",
        headers=auth_headers(bob["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    conversation_id = client.post(
        "/chat/conversations/direct",
        headers=auth_headers(alice["access_token"]),
        json={"user_id": bob["user_id"]},
    ).json()["id"]

    ticket = client.post(
        "/chat/ws-ticket", headers=auth_headers(alice["access_token"])
    ).json()["ticket"]
    with client.websocket_connect(f"/chat/ws?ticket={ticket}") as ws:
        for index in range(3):
            ws.send_json(
                {
                    "type": "message",
                    "conversation_id": conversation_id,
                    "content": f"message {index}",
                }
            )
            assert ws.receive_json()["type"] == "message"

    first = client.get(
        f"/chat/conversations/{conversation_id}/messages",
        headers=auth_headers(alice["access_token"]),
        params={"limit": 2},
    ).json()
    assert first["has_more"] is True
    assert first["next_cursor"] is not None

    older = client.get(
        f"/chat/conversations/{conversation_id}/messages",
        headers=auth_headers(alice["access_token"]),
        params={"limit": 2, "before": first["next_cursor"]},
    ).json()
    assert older["has_more"] is False
    assert older["items"]

    denied = client.get(
        f"/chat/conversations/{conversation_id}/messages",
        headers=auth_headers(outsider["access_token"]),
    )
    assert denied.status_code == 404


def test_non_member_cannot_join_conversation(client):
    _, alice = new_user(client)
    promote_to_superuser(alice["user_id"])
    _, bob = new_user(client)
    _, mallory = new_user(client)
    client.put(
        "/chat/me/visibility",
        headers=auth_headers(bob["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    conversation_id = client.post(
        "/chat/conversations/direct",
        headers=auth_headers(alice["access_token"]),
        json={"user_id": bob["user_id"]},
    ).json()["id"]

    ticket = client.post(
        "/chat/ws-ticket", headers=auth_headers(mallory["access_token"])
    ).json()["ticket"]
    with client.websocket_connect(f"/chat/ws?ticket={ticket}") as ws:
        ws.send_json(
            {"type": "message", "conversation_id": conversation_id, "content": "hi"}
        )
        event = ws.receive_json()
        assert event["type"] == "error"
