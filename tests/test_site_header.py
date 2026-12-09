"""Acceptance criterion 3 — ``X-Site-Id`` must belong to the caller, else 403."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.support import MEMBER_A, MEMBER_B, ORG_A, SITE_A1, SITE_A2, SITE_B1, USER_A, make_token


def _headers(**extra: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token()}", **extra}


def test_own_site_header_is_accepted(client: TestClient) -> None:
    response = client.get("/api/v1/whoami", headers=_headers(**{"X-Site-Id": str(SITE_A2)}))
    assert response.status_code == 200
    body = response.json()
    assert body["site_id"] == str(SITE_A2)
    assert body["org_id"] == str(ORG_A)
    assert body["user_id"] == str(USER_A)


def test_site_of_another_group_is_403_not_404(client: TestClient) -> None:
    response = client.get("/api/v1/whoami", headers=_headers(**{"X-Site-Id": str(SITE_B1)}))
    assert response.status_code == 403
    assert response.json()["code"] == "SITE_FORBIDDEN"


def test_missing_header_uses_primary_site(client: TestClient) -> None:
    response = client.get("/api/v1/whoami", headers=_headers())
    assert response.status_code == 200
    assert response.json()["site_id"] == str(SITE_A1)


def test_malformed_site_header_is_422(client: TestClient) -> None:
    response = client.get("/api/v1/whoami", headers=_headers(**{"X-Site-Id": "not-a-uuid"}))
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_SITE_ID"


def test_missing_token_is_401(client: TestClient) -> None:
    response = client.get("/api/v1/members")
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_MISSING"


def test_token_with_a_broken_signature_is_401(client: TestClient) -> None:
    forged = make_token(corrupt=True)
    response = client.get("/api/v1/members", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_INVALID"


def test_members_endpoint_is_tenant_filtered_over_http(client: TestClient) -> None:
    response = client.get("/api/v1/members", headers=_headers())
    assert response.status_code == 200
    names = {row["name"] for row in response.json()}
    assert names == {"Aurora Metals", "Aurora Logistics", "Aurora Studio"}


def test_other_group_member_is_404_over_http(client: TestClient) -> None:
    response = client.get(f"/api/v1/members/{MEMBER_B[0]}", headers=_headers())
    assert response.status_code == 404


def test_other_group_update_and_delete_are_404(client: TestClient) -> None:
    patch = client.patch(
        f"/api/v1/members/{MEMBER_B[0]}", headers=_headers(), json={"tier": "vip"}
    )
    delete = client.delete(f"/api/v1/members/{MEMBER_B[1]}", headers=_headers())
    assert patch.status_code == 404
    assert delete.status_code == 404

    own = client.get(f"/api/v1/members/{MEMBER_A[0]}", headers=_headers())
    assert own.status_code == 200


def test_create_member_fills_tenant_over_http(client: TestClient) -> None:
    response = client.post(
        "/api/v1/members",
        headers=_headers(**{"X-Site-Id": str(SITE_A2)}),
        json={"name": "Aurora Fresh Lead", "tier": "silver"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["org_id"] == str(ORG_A)
    assert body["created_by"] == str(USER_A)
    assert body["site_id"] == str(SITE_A2)


def test_detail_endpoint_hides_other_groups_notes(client: TestClient) -> None:
    response = client.get(f"/api/v1/members/{MEMBER_A[0]}/detail", headers=_headers())
    assert response.status_code == 200
    bodies = [note["body"] for note in response.json()["notes"]]
    assert "Renewal call booked" in bodies
    assert all("Borealis" not in body for body in bodies)


def test_expired_token_is_401(client: TestClient) -> None:
    expired = make_token(expires_in=-60)
    response = client.get("/api/v1/whoami", headers={"Authorization": f"Bearer {expired}"})
    assert response.status_code == 401
    assert response.json()["code"] == "TOKEN_INVALID"


def test_unknown_site_uuid_is_403(client: TestClient) -> None:
    response = client.get(
        "/api/v1/whoami", headers=_headers(**{"X-Site-Id": "99999999-9999-4999-8999-999999999999"})
    )
    assert response.status_code == 403
    assert response.json()["code"] == "SITE_FORBIDDEN"


def test_token_that_grants_another_groups_site_is_still_forbidden(client: TestClient) -> None:
    """A misconfigured IdP must not open data: the site row is invisible under RLS."""

    misconfigured = make_token(site_ids=(SITE_A1, SITE_B1), primary_site_id=SITE_A1)
    response = client.get(
        "/api/v1/members",
        headers={"Authorization": f"Bearer {misconfigured}", "X-Site-Id": str(SITE_B1)},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "SITE_FORBIDDEN"
