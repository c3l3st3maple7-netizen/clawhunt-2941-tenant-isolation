"""Shared fixtures data: two fictional groups, three rows each."""

from __future__ import annotations

import base64
import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from app.db import session_scope
from app.tenant.context import TenantContext, tenant_context
from app.tenant.token import reset_jwks_cache

ORG_A = UUID("11111111-1111-4111-8111-111111111111")
ORG_B = UUID("22222222-2222-4222-8222-222222222222")

SITE_A1 = UUID("aaaaaaa1-aaaa-4aaa-8aaa-aaaaaaaaaaa1")
SITE_A2 = UUID("aaaaaaa2-aaaa-4aaa-8aaa-aaaaaaaaaaa2")
SITE_B1 = UUID("bbbbbbb1-bbbb-4bbb-8bbb-bbbbbbbbbbb1")

USER_A = UUID("a0000001-0000-4000-8000-0000000000a1")
USER_B = UUID("b0000001-0000-4000-8000-0000000000b1")

MEMBER_A = (
    UUID("aaaa0000-0000-4000-8000-000000000001"),
    UUID("aaaa0000-0000-4000-8000-000000000002"),
    UUID("aaaa0000-0000-4000-8000-000000000003"),
)
MEMBER_B = (
    UUID("bbbb0000-0000-4000-8000-000000000001"),
    UUID("bbbb0000-0000-4000-8000-000000000002"),
    UUID("bbbb0000-0000-4000-8000-000000000003"),
)

NOTE_A = (
    UUID("aaaa1000-0000-4000-8000-000000000001"),
    UUID("aaaa1000-0000-4000-8000-000000000002"),
    UUID("aaaa1000-0000-4000-8000-000000000003"),
)
NOTE_B = (
    UUID("bbbb1000-0000-4000-8000-000000000001"),
    UUID("bbbb1000-0000-4000-8000-000000000002"),
    UUID("bbbb1000-0000-4000-8000-000000000003"),
)


TEST_KID = "test-key-1"
_TEST_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _b64url_uint(value: int) -> str:
    return _b64url(value.to_bytes((value.bit_length() + 7) // 8, "big"))


def jwks_document() -> dict[str, object]:
    """The public half of the throw-away test key, in JWKS form."""

    numbers = _TEST_KEY.public_key().public_numbers()
    return {
        "keys": [
            {
                "kty": "RSA",
                "kid": TEST_KID,
                "alg": "RS256",
                "use": "sig",
                "n": _b64url_uint(numbers.n),
                "e": _b64url_uint(numbers.e),
            }
        ]
    }


# The application verifies RS256 against this JWKS — public keys only, no shared secret.
os.environ["TENANT_JWKS"] = json.dumps(jwks_document())
reset_jwks_cache()


def make_token(
    *,
    org_id: UUID = ORG_A,
    user_id: UUID = USER_A,
    site_ids: tuple[UUID, ...] = (SITE_A1, SITE_A2),
    primary_site_id: UUID | None = SITE_A1,
    kid: str = TEST_KID,
    expires_in: int = 3600,
    include_exp: bool = True,
    corrupt: bool = False,
) -> str:
    """Mint an RS256 token signed by the test key (the way the IdP would)."""

    header = {"alg": "RS256", "typ": "JWT", "kid": kid}
    payload: dict[str, object] = {
        "iss": "memberspace-test",
        "sub": str(user_id),
        "org_id": str(org_id),
        "user_id": str(user_id),
        "site_ids": [str(site) for site in site_ids],
        "primary_site_id": None if primary_site_id is None else str(primary_site_id),
    }
    if include_exp:
        payload["exp"] = int(time.time()) + expires_in
    segments = [
        _b64url(json.dumps(header, separators=(",", ":")).encode()),
        _b64url(json.dumps(payload, separators=(",", ":")).encode()),
    ]
    signing_input = ".".join(segments).encode()
    signature = _TEST_KEY.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    if corrupt:
        signature = bytes([signature[0] ^ 0xFF]) + signature[1:]
    segments.append(_b64url(signature))
    return ".".join(segments)


def make_unsigned_token(alg: str) -> str:
    """A token that only pretends to be signed (alg ``none`` / ``HS256`` styles)."""

    header = {"alg": alg, "typ": "JWT", "kid": TEST_KID}
    payload = {
        "iss": "memberspace-test",
        "org_id": str(ORG_A),
        "user_id": str(USER_A),
        "site_ids": [str(SITE_A1)],
        "primary_site_id": str(SITE_A1),
        "exp": int(time.time()) + 600,
    }
    segments = [
        _b64url(json.dumps(header, separators=(",", ":")).encode()),
        _b64url(json.dumps(payload, separators=(",", ":")).encode()),
        _b64url(b"not-a-real-signature"),
    ]
    return ".".join(segments)


def seed(conn: Connection) -> None:
    """Reset and load the two fictional groups (owner connection, RLS bypassed)."""

    conn.execute(text("TRUNCATE member_notes, members, sites, organizations CASCADE"))
    conn.execute(
        text("INSERT INTO organizations (id, name) VALUES (:a, :an), (:b, :bn)"),
        {"a": ORG_A, "an": "Group Aurora", "b": ORG_B, "bn": "Group Borealis"},
    )
    conn.execute(
        text(
            "INSERT INTO sites (id, org_id, name, is_primary) VALUES "
            "(:a1, :a, 'Aurora Riverside Club', true), "
            "(:a2, :a, 'Aurora Airport Club', false), "
            "(:b1, :b, 'Borealis Harbour Club', true)"
        ),
        {"a1": SITE_A1, "a2": SITE_A2, "b1": SITE_B1, "a": ORG_A, "b": ORG_B},
    )
    conn.execute(
        text(
            "INSERT INTO members (id, org_id, site_id, name, tier, balance_fen) VALUES "
            "(:a1, :a, :sa1, 'Aurora Metals', 'gold', 120000), "
            "(:a2, :a, :sa1, 'Aurora Logistics', 'silver', 45000), "
            "(:a3, :a, :sa2, 'Aurora Studio', 'standard', 0), "
            "(:b1, :b, :sb1, 'Borealis Foods', 'gold', 99000), "
            "(:b2, :b, :sb1, 'Borealis Travel', 'silver', 12000), "
            "(:b3, :b, :sb1, 'Borealis Media', 'standard', 0)"
        ),
        {
            "a": ORG_A,
            "b": ORG_B,
            "sa1": SITE_A1,
            "sa2": SITE_A2,
            "sb1": SITE_B1,
            "a1": MEMBER_A[0],
            "a2": MEMBER_A[1],
            "a3": MEMBER_A[2],
            "b1": MEMBER_B[0],
            "b2": MEMBER_B[1],
            "b3": MEMBER_B[2],
        },
    )
    conn.execute(
        text(
            "INSERT INTO member_notes (id, org_id, site_id, member_id, body) VALUES "
            "(:n1, :a, :sa1, :a1, 'Renewal call booked'), "
            "(:n2, :a, :sa1, :a1, 'Prefers the riverside boardroom'), "
            "(:n3, :a, :sa2, :a3, 'Asked about the SOP workbench'), "
            "(:n4, :b, :sb1, :b1, 'Borealis private note 1'), "
            "(:n5, :b, :sb1, :b2, 'Borealis private note 2'), "
            "(:n6, :b, :sb1, :b3, 'Borealis private note 3')"
        ),
        {
            "a": ORG_A,
            "b": ORG_B,
            "sa1": SITE_A1,
            "sa2": SITE_A2,
            "sb1": SITE_B1,
            "a1": MEMBER_A[0],
            "a3": MEMBER_A[2],
            "b1": MEMBER_B[0],
            "b2": MEMBER_B[1],
            "b3": MEMBER_B[2],
            "n1": NOTE_A[0],
            "n2": NOTE_A[1],
            "n3": NOTE_A[2],
            "n4": NOTE_B[0],
            "n5": NOTE_B[1],
            "n6": NOTE_B[2],
        },
    )


@contextmanager
def tenant_session(
    *,
    org_id: UUID = ORG_A,
    user_id: UUID = USER_A,
    site_id: UUID = SITE_A1,
    site_ids: tuple[UUID, ...] = (SITE_A1, SITE_A2),
) -> Iterator[Session]:
    """Open an app-role session bound to a tenant (what the middleware does per request)."""

    tenant = TenantContext(org_id=org_id, user_id=user_id, site_id=site_id, site_ids=site_ids)
    with tenant_context(tenant):
        with session_scope(tenant_org_id=org_id) as session:
            yield session
