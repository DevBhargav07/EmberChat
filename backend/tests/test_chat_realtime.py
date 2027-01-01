"""Checks for typing, delivery and read receipts over the chat socket."""

import uuid

from test_app import auth_headers, make_visible, new_user, promote_to_superuser, run_sql


def _region_id(client, token) -> int:
    name = f"Test Region {uuid.uuid4().hex[:8]}"
    run_sql("INSERT INTO regions (name) VALUES (:name)", name=name)
    regions = client.get("/chat/regions", headers=auth_headers(token)).json()
    return next(region["id"] for region in regions if region["name"] == name)


def _direct_chat(client):
    """Alice (superuser) opens a direct chat with visible Bob."""
    _, alice = new_user(client)
    promote_to_superuser(alice["user_id"])
    make_visible(client, alice)
    _, bob = new_user(client)
    made_visible = client.put(
        "/chat/me/visibility",
        headers=auth_headers(bob["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    assert made_visible.status_code == 200, made_visible.text
    opened = client.post(
        "/chat/conversations/direct",
        headers=auth_headers(alice["access_token"]),
        json={"user_id": bob["user_id"]},
    )
    assert opened.status_code == 200, opened.text
    return alice, bob, opened.json()["id"]


def _ws_ticket(client, token: str) -> str:
    response = client.post("/chat/ws-ticket", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return response.json()["ticket"]


def _conversation(client, token: str, conversation_id: int) -> dict:
    response = client.get("/chat/conversations", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return next(c for c in response.json() if c["id"] == conversation_id)


def test_typing_event_reaches_the_other_member(client):
    alice, bob, conversation_id = _direct_chat(client)
    profile = client.get("/users/me", headers=auth_headers(alice["access_token"])).json()

    with client.websocket_connect(
        f"/chat/ws?ticket={_ws_ticket(client, bob['access_token'])}"
    ) as bob_ws:
        with client.websocket_connect(
            f"/chat/ws?ticket={_ws_ticket(client, alice['access_token'])}"
        ) as alice_ws:
            alice_ws.send_json({"type": "typing", "conversation_id": conversation_id})

            event = bob_ws.receive_json()
            assert event["type"] == "typing"
            assert event["conversation_id"] == conversation_id
            assert event["user_id"] == alice["user_id"]
            assert event["username"] == profile["username"]


def test_message_echo_client_id_and_receipts_over_socket(client):
    alice, bob, conversation_id = _direct_chat(client)

    with client.websocket_connect(
        f"/chat/ws?ticket={_ws_ticket(client, bob['access_token'])}"
    ) as bob_ws:
        # Bob is online, so the message is delivered at once.
        with client.websocket_connect(
            f"/chat/ws?ticket={_ws_ticket(client, alice['access_token'])}"
        ) as alice_ws:
            alice_ws.send_json(
                {
                    "type": "message",
                    "conversation_id": conversation_id,
                    "content": "hello bob",
                    "client_id": "temp-1",
                }
            )

            alice_message = alice_ws.receive_json()
            assert alice_message["type"] == "message"
            assert alice_message["client_id"] == "temp-1"
            assert alice_message["message"]["content"] == "hello bob"
            alice_delivered = alice_ws.receive_json()
            assert alice_delivered["type"] == "delivered"
            assert alice_delivered["user_id"] == bob["user_id"]
            assert alice_delivered["at"]

            bob_message = bob_ws.receive_json()
            assert bob_message["type"] == "message"
            bob_delivered = bob_ws.receive_json()
            assert bob_delivered["type"] == "delivered"
            assert bob_delivered["user_id"] == bob["user_id"]

            read = client.post(
                f"/chat/conversations/{conversation_id}/read",
                headers=auth_headers(bob["access_token"]),
            )
            assert read.status_code == 204
            alice_read = alice_ws.receive_json()
            assert alice_read["type"] == "read"
            assert alice_read["user_id"] == bob["user_id"]
            assert bob_ws.receive_json()["type"] == "read"

    convo = _conversation(client, alice["access_token"], conversation_id)
    assert convo["other_last_delivered_at"] is not None
    assert convo["other_last_read_at"] is not None


def test_offline_recipient_is_not_marked_delivered_until_read(client):
    alice, bob, conversation_id = _direct_chat(client)

    with client.websocket_connect(
        f"/chat/ws?ticket={_ws_ticket(client, alice['access_token'])}"
    ) as alice_ws:
        alice_ws.send_json(
            {"type": "message", "conversation_id": conversation_id, "content": "offline bob"}
        )
        assert alice_ws.receive_json()["type"] == "message"

    convo = _conversation(client, alice["access_token"], conversation_id)
    assert convo["other_last_delivered_at"] is None
    assert convo["other_last_read_at"] is None

    read = client.post(
        f"/chat/conversations/{conversation_id}/read",
        headers=auth_headers(bob["access_token"]),
    )
    assert read.status_code == 204
    convo = _conversation(client, alice["access_token"], conversation_id)
    assert convo["other_last_delivered_at"] is not None
    assert convo["other_last_read_at"] is not None


def test_message_is_blocked_when_regions_no_longer_match(client):
    alice, bob, conversation_id = _direct_chat(client)

    europe = _region_id(client, alice["access_token"])
    asia = _region_id(client, alice["access_token"])
    make_visible(client, alice, visibility="region", region_ids=[europe])
    make_visible(client, bob, visibility="region", region_ids=[europe])

    convo = _conversation(client, alice["access_token"], conversation_id)
    assert convo["can_send"] is True
    assert convo["send_block_reason"] is None

    # Bob moves to a different region: the two users no longer match.
    make_visible(client, bob, visibility="region", region_ids=[asia])

    convo = _conversation(client, alice["access_token"], conversation_id)
    assert convo["can_send"] is False
    assert convo["send_block_reason"]
    assert "region" in convo["send_block_reason"].lower()

    with client.websocket_connect(
        f"/chat/ws?ticket={_ws_ticket(client, alice['access_token'])}"
    ) as alice_ws:
        alice_ws.send_json(
            {
                "type": "message",
                "conversation_id": conversation_id,
                "content": "blocked hello",
                "client_id": "blocked-1",
            }
        )
        event = alice_ws.receive_json()
        assert event["type"] == "error"
        assert event["client_id"] == "blocked-1"
        assert "match" in event["detail"].lower()

    # The blocked message was not saved.
    page = client.get(
        f"/chat/conversations/{conversation_id}/messages",
        headers=auth_headers(alice["access_token"]),
    )
    assert page.status_code == 200
    assert page.json()["items"] == []


def test_public_user_cannot_send_to_regional_user_without_shared_region(client):
    alice, bob, conversation_id = _direct_chat(client)

    europe = _region_id(client, alice["access_token"])
    # alice stays public (everyone), bob becomes regional.
    make_visible(client, bob, visibility="region", region_ids=[europe])

    # alice has no regions, so bob does not accept her: no shared region.
    people = client.get("/chat/users", headers=auth_headers(alice["access_token"])).json()
    assert all(person["id"] != bob["user_id"] for person in people)

    alice_convo = _conversation(client, alice["access_token"], conversation_id)
    bob_convo = _conversation(client, bob["access_token"], conversation_id)
    assert alice_convo["can_send"] is False
    assert bob_convo["can_send"] is False
    assert "region" in alice_convo["send_block_reason"].lower()
    assert "region" in bob_convo["send_block_reason"].lower()

    with client.websocket_connect(
        f"/chat/ws?ticket={_ws_ticket(client, alice['access_token'])}"
    ) as alice_ws:
        alice_ws.send_json(
            {
                "type": "message",
                "conversation_id": conversation_id,
                "content": "hello regional",
                "client_id": "public-1",
            }
        )
        event = alice_ws.receive_json()
        assert event["type"] == "error"
        assert event["client_id"] == "public-1"
        assert "region" in event["detail"].lower()

    page = client.get(
        f"/chat/conversations/{conversation_id}/messages",
        headers=auth_headers(alice["access_token"]),
    )
    assert page.status_code == 200
    assert page.json()["items"] == []


def test_hidden_user_blocks_regional_partner(client):
    alice, bob, conversation_id = _direct_chat(client)

    europe = _region_id(client, alice["access_token"])
    make_visible(client, alice, visibility="region", region_ids=[europe])
    make_visible(client, bob, visibility="region", region_ids=[europe])
    make_visible(client, bob, visibility="nobody")

    convo = _conversation(client, alice["access_token"], conversation_id)
    assert convo["can_send"] is False
    assert convo["send_block_reason"]
    assert "hidden" in convo["send_block_reason"].lower()


def test_failed_message_echoes_client_id(client):
    _, _, conversation_id = _direct_chat(client)
    _, mallory = new_user(client)

    with client.websocket_connect(
        f"/chat/ws?ticket={_ws_ticket(client, mallory['access_token'])}"
    ) as ws:
        ws.send_json(
            {
                "type": "message",
                "conversation_id": conversation_id,
                "content": "let me in",
                "client_id": "temp-9",
            }
        )
        event = ws.receive_json()
        assert event["type"] == "error"
        assert event["client_id"] == "temp-9"
