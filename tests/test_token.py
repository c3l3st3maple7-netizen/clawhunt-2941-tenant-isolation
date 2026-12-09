"""Access-token verification: RS256 against the IdP's JWKS (no shared secret)."""

from __future__ import annotations

import pytest

from app.tenant.errors import TokenConfigError, TokenInvalid
from app.tenant.token import decode, load_jwks, reset_jwks_cache
from tests.support import (
    ORG_A,
    SITE_A1,
    SITE_A2,
    USER_A,
    USER_B,
    make_token,
    make_unsigned_token,
)


def test_valid_token_yields_claims() -> None:
    claims = decode(make_token())
    assert claims.org_id == ORG_A
    assert claims.user_id == USER_A
    assert claims.site_ids == (SITE_A1, SITE_A2)
    assert claims.primary_site_id == SITE_A1


def test_tampered_payload_is_rejected() -> None:
    token = make_token()
    other = make_token(user_id=USER_B)  # different payload, signed for itself
    header, _payload, signature = token.split(".")
    forged_payload = other.split(".")[1]
    with pytest.raises(TokenInvalid):
        decode(".".join([header, forged_payload, signature]))


def test_corrupted_signature_is_rejected() -> None:
    with pytest.raises(TokenInvalid):
        decode(make_token(corrupt=True))


def test_expired_token_is_rejected() -> None:
    with pytest.raises(TokenInvalid):
        decode(make_token(expires_in=-60))


def test_token_without_expiry_is_rejected() -> None:
    with pytest.raises(TokenInvalid):
        decode(make_token(include_exp=False))


def test_hs256_is_rejected() -> None:
    """No shared-secret mode exists: an HS256 header can never be accepted."""

    with pytest.raises(TokenInvalid) as excinfo:
        decode(make_unsigned_token("HS256"))
    assert "RS256" in str(excinfo.value)


def test_alg_none_is_rejected() -> None:
    with pytest.raises(TokenInvalid):
        decode(make_unsigned_token("none"))


def test_unknown_key_id_is_rejected() -> None:
    with pytest.raises(TokenInvalid):
        decode(make_token(kid="some-other-key"))


def test_not_a_jwt_is_rejected() -> None:
    with pytest.raises(TokenInvalid):
        decode("definitely-not-a-jwt")


def test_missing_jwks_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TENANT_JWKS", raising=False)
    monkeypatch.delenv("TENANT_JWKS_URL", raising=False)
    reset_jwks_cache()
    try:
        with pytest.raises(TokenConfigError):
            decode(make_token())
    finally:
        monkeypatch.undo()
        reset_jwks_cache()
    assert load_jwks(), "the test key must be back after the environment is restored"
