"""Password reset flow: validate email, send only the link, set new password."""

import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import WebSocketDisconnect

from app.config import settings
from app.services import mail


def _credentials() -> dict:
    suffix = uuid.uuid4().hex[:10]
    return {
        "email": f"reset-{suffix}@example.com",
        "username": f"reset{suffix}",
        "password": "StrongPass123!",
    }


def _register(client) -> dict:
    credentials = _credentials()
    response = client.post("/auth/register", json=credentials)
    assert response.status_code == 201, response.text
    return credentials


def _request_reset(client, email: str):
    return client.post("/auth/password-reset/request", json={"email": email})


def _token_from_link(link: str) -> str:
    return parse_qs(urlparse(link).query)["token"][0]


def test_reset_flow_sends_only_link_and_changes_password(client, monkeypatch):
    credentials = _register(client)
    sent = []

    monkeypatch.setattr(mail, "is_mail_configured", lambda: True)
    monkeypatch.setattr(mail, "_deliver", lambda message: sent.append(message))

    response = _request_reset(client, credentials["email"])
    assert response.status_code == 200, response.text
    body = response.json()
    # The link goes to the email only, never back to the caller.
    assert body["reset_link"] is None
    assert len(sent) == 1

    message = sent[0]
    link = message.get_content().strip()
    assert link.startswith(f"{settings.frontend_url.rstrip('/')}/reset-password?token=")
    # The notification body is only the link.
    assert message.get_content().strip() == link
    assert message["To"] == credentials["email"]
    assert message["Subject"]

    token = _token_from_link(link)
    validate = client.get("/auth/password-reset/validate", params={"token": token})
    assert validate.status_code == 200
    assert validate.json() == {"valid": True}

    new_password = "NewStrongPass456!"
    confirm = client.post(
        "/auth/password-reset/confirm",
        json={"token": token, "new_password": new_password},
    )
    assert confirm.status_code == 200, confirm.text

    old_login = client.post(
        "/auth/login",
        data={"username": credentials["email"], "password": credentials["password"]},
    )
    assert old_login.status_code == 401

    new_login = client.post(
        "/auth/login",
        data={"username": credentials["email"], "password": new_password},
    )
    assert new_login.status_code == 200

    # The link is single-use.
    reuse = client.post(
        "/auth/password-reset/confirm",
        json={"token": token, "new_password": "AnotherPass789!"},
    )
    assert reuse.status_code == 400


def test_reset_request_rejects_unknown_email(client, monkeypatch):
    sent = []
    monkeypatch.setattr(mail, "is_mail_configured", lambda: True)
    monkeypatch.setattr(mail, "_deliver", lambda message: sent.append(message))

    response = _request_reset(client, f"missing-{uuid.uuid4().hex[:8]}@example.com")
    assert response.status_code == 404
    assert sent == []


def test_reset_request_rejects_invalid_email_format(client):
    response = _request_reset(client, "not-an-email")
    assert response.status_code == 422


def test_new_request_replaces_previous_link(client, monkeypatch):
    credentials = _register(client)
    sent = []
    monkeypatch.setattr(mail, "is_mail_configured", lambda: True)
    monkeypatch.setattr(mail, "_deliver", lambda message: sent.append(message))

    assert _request_reset(client, credentials["email"]).status_code == 200
    assert _request_reset(client, credentials["email"]).status_code == 200
    assert len(sent) == 2

    old_token = _token_from_link(sent[0].get_content().strip())
    new_token = _token_from_link(sent[1].get_content().strip())
    assert old_token != new_token

    old_validate = client.get("/auth/password-reset/validate", params={"token": old_token})
    assert old_validate.status_code == 400
    new_validate = client.get("/auth/password-reset/validate", params={"token": new_token})
    assert new_validate.status_code == 200


def test_invalid_token_is_rejected(client):
    token = "x" * 32
    assert (
        client.get("/auth/password-reset/validate", params={"token": token}).status_code
        == 400
    )
    assert (
        client.post(
            "/auth/password-reset/confirm",
            json={"token": token, "new_password": "ValidPass123!"},
        ).status_code
        == 400
    )


def test_short_new_password_is_rejected(client, monkeypatch):
    credentials = _register(client)
    monkeypatch.setattr(mail, "is_mail_configured", lambda: False)
    monkeypatch.setattr(settings, "expose_password_reset_link", True)

    response = _request_reset(client, credentials["email"])
    assert response.status_code == 200, response.text
    token = _token_from_link(response.json()["reset_link"])

    confirm = client.post(
        "/auth/password-reset/confirm",
        json={"token": token, "new_password": "short"},
    )
    assert confirm.status_code == 422


def test_reset_link_only_exposed_in_development_fallback(client, monkeypatch):
    credentials = _register(client)
    monkeypatch.setattr(mail, "is_mail_configured", lambda: False)

    monkeypatch.setattr(settings, "expose_password_reset_link", False)
    hidden = _request_reset(client, credentials["email"])
    assert hidden.status_code == 503
    assert "reset_link" not in hidden.json()

    monkeypatch.setattr(settings, "expose_password_reset_link", True)
    shown = _request_reset(client, credentials["email"])
    assert shown.status_code == 200
    assert "/reset-password?token=" in shown.json()["reset_link"]


def test_password_reset_invalidates_existing_sessions(client, monkeypatch):
    credentials = _register(client)
    login = client.post(
        "/auth/login",
        data={"username": credentials["email"], "password": credentials["password"]},
    )
    assert login.status_code == 200, login.text
    old_token = login.json()["access_token"]
    old_headers = {"Authorization": f"Bearer {old_token}"}

    # The old session works before the reset.
    assert client.get("/users/me", headers=old_headers).status_code == 200
    ticket_response = client.post("/chat/ws-ticket", headers=old_headers)
    assert ticket_response.status_code == 200
    old_ticket = ticket_response.json()["ticket"]

    monkeypatch.setattr(mail, "is_mail_configured", lambda: False)
    monkeypatch.setattr(settings, "expose_password_reset_link", True)
    requested = _request_reset(client, credentials["email"])
    assert requested.status_code == 200, requested.text
    token = _token_from_link(requested.json()["reset_link"])

    confirm = client.post(
        "/auth/password-reset/confirm",
        json={"token": token, "new_password": "NewStrongPass456!"},
    )
    assert confirm.status_code == 200, confirm.text

    # The old access token is rejected after the reset.
    assert client.get("/users/me", headers=old_headers).status_code == 401
    assert client.post("/chat/ws-ticket", headers=old_headers).status_code == 401

    # A WebSocket ticket issued before the reset is rejected too.
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/chat/ws?ticket={old_ticket}") as ws:
            ws.receive_json()
    assert closed.value.code == 4401

    # A fresh login after the reset works.
    new_login = client.post(
        "/auth/login",
        data={"username": credentials["email"], "password": "NewStrongPass456!"},
    )
    assert new_login.status_code == 200
    new_headers = {"Authorization": f"Bearer {new_login.json()['access_token']}"}
    assert client.get("/users/me", headers=new_headers).status_code == 200
