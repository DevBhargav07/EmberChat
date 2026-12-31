"""Region creation and region-request flow checks."""

import uuid

from test_app import auth_headers, new_user, promote_to_superuser


def _unique_name(prefix: str) -> str:
    return f"{prefix} {uuid.uuid4().hex[:8]}"


def _superuser(client):
    _, admin = new_user(client)
    promote_to_superuser(admin["user_id"])
    return admin


def _region_names(client, token: str) -> set[str]:
    response = client.get("/chat/regions", headers=auth_headers(token))
    assert response.status_code == 200, response.text
    return {region["name"] for region in response.json()}


def test_region_endpoints_require_authentication(client):
    assert client.get("/chat/regions").status_code == 401
    assert client.get("/chat/region-requests").status_code == 401
    assert (
        client.post("/chat/regions", json={"name": "No Auth Region"}).status_code == 401
    )
    assert (
        client.post(
            "/chat/region-requests", json={"name": "No Auth Region"}
        ).status_code
        == 401
    )


def test_only_superuser_can_create_region(client):
    _, member = new_user(client)
    admin = _superuser(client)
    name = _unique_name("New Place")

    denied = client.post(
        "/chat/regions",
        headers=auth_headers(member["access_token"]),
        json={"name": name},
    )
    assert denied.status_code == 403

    created = client.post(
        "/chat/regions",
        headers=auth_headers(admin["access_token"]),
        json={"name": f"  {name}  "},
    )
    assert created.status_code == 201, created.text
    assert created.json()["name"] == name
    assert name in _region_names(client, member["access_token"])

    duplicate = client.post(
        "/chat/regions",
        headers=auth_headers(admin["access_token"]),
        json={"name": name.upper()},
    )
    assert duplicate.status_code == 400


def test_member_request_is_private_and_superuser_can_approve(client):
    _, member = new_user(client)
    _, other = new_user(client)
    admin = _superuser(client)
    name = _unique_name("Requested Place")

    created = client.post(
        "/chat/region-requests",
        headers=auth_headers(member["access_token"]),
        json={"name": name, "reason": "Our new office is here"},
    )
    assert created.status_code == 201, created.text
    request = created.json()
    assert request["status"] == "pending"
    assert request["requested_by_username"]
    assert request["requested_by_id"] == member["user_id"]
    assert request["region_id"] is None

    # The owner sees the request. Another normal user does not.
    own = client.get(
        "/chat/region-requests", headers=auth_headers(member["access_token"])
    ).json()
    assert any(item["id"] == request["id"] for item in own)
    other_list = client.get(
        "/chat/region-requests", headers=auth_headers(other["access_token"])
    ).json()
    assert all(item["id"] != request["id"] for item in other_list)

    # A superuser sees every request.
    all_requests = client.get(
        "/chat/region-requests", headers=auth_headers(admin["access_token"])
    ).json()
    assert any(item["id"] == request["id"] for item in all_requests)

    # A normal user cannot approve or reject.
    denied = client.post(
        f"/chat/region-requests/{request['id']}/approve",
        headers=auth_headers(member["access_token"]),
    )
    assert denied.status_code == 403
    denied_reject = client.post(
        f"/chat/region-requests/{request['id']}/reject",
        headers=auth_headers(member["access_token"]),
    )
    assert denied_reject.status_code == 403

    approved = client.post(
        f"/chat/region-requests/{request['id']}/approve",
        headers=auth_headers(admin["access_token"]),
    )
    assert approved.status_code == 200, approved.text
    approved_body = approved.json()
    assert approved_body["status"] == "approved"
    assert approved_body["region_id"] is not None
    assert approved_body["reviewed_by_username"]
    assert name in _region_names(client, member["access_token"])

    # The request cannot be approved twice.
    again = client.post(
        f"/chat/region-requests/{request['id']}/approve",
        headers=auth_headers(admin["access_token"]),
    )
    assert again.status_code == 400


def test_superuser_can_reject_request_without_creating_region(client):
    _, member = new_user(client)
    admin = _superuser(client)
    name = _unique_name("Rejected Place")

    request = client.post(
        "/chat/region-requests",
        headers=auth_headers(member["access_token"]),
        json={"name": name},
    ).json()

    rejected = client.post(
        f"/chat/region-requests/{request['id']}/reject",
        headers=auth_headers(admin["access_token"]),
        json={"note": "Region already covered by another area"},
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()
    assert body["status"] == "rejected"
    assert body["region_id"] is None
    assert body["review_note"] == "Region already covered by another area"
    assert name not in _region_names(client, member["access_token"])

    own = client.get(
        "/chat/region-requests", headers=auth_headers(member["access_token"])
    ).json()
    assert next(item for item in own if item["id"] == request["id"])["status"] == "rejected"


def test_region_request_validation(client):
    _, member = new_user(client)
    admin = _superuser(client)
    existing = _unique_name("Existing Place")
    assert (
        client.post(
            "/chat/regions",
            headers=auth_headers(admin["access_token"]),
            json={"name": existing},
        ).status_code
        == 201
    )

    already_exists = client.post(
        "/chat/region-requests",
        headers=auth_headers(member["access_token"]),
        json={"name": existing.upper()},
    )
    assert already_exists.status_code == 400

    pending_name = _unique_name("Pending Place")
    first = client.post(
        "/chat/region-requests",
        headers=auth_headers(member["access_token"]),
        json={"name": pending_name},
    )
    assert first.status_code == 201
    duplicate = client.post(
        "/chat/region-requests",
        headers=auth_headers(admin["access_token"]),
        json={"name": pending_name.lower()},
    )
    assert duplicate.status_code == 400

    short_name = client.post(
        "/chat/region-requests",
        headers=auth_headers(member["access_token"]),
        json={"name": " x "},
    )
    assert short_name.status_code in (400, 422)
