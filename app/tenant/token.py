"""Access-token verification against the identity provider's JWKS.

Only **asymmetric** signatures are accepted: RS256 (RSASSA-PKCS1-v1_5 + SHA-256),
verified against the public keys the IdP publishes as a JWKS document. There is no
shared secret anywhere in the code or the environment, so a leaked configuration can
not be used to mint tokens.

The JWKS is supplied by ``TENANT_JWKS`` (inline JSON, e.g. pinned keys or the test
key) or fetched from ``TENANT_JWKS_URL`` and cached for five minutes. This module is
the single IdP swap point: the rest of the code only consumes :class:`Claims`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

from app.config import settings
from app.tenant.errors import TokenConfigError, TokenInvalid

# DER prefix of DigestInfo for SHA-256 (RFC 8017, section 9.2, note 1).
_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
_CACHE_TTL_SECONDS = 300.0
_cache: dict[str, Any] = {"source": None, "keys": (), "fetched_at": 0.0}


@dataclass(frozen=True, slots=True)
class Claims:
    """Verified claims needed to build a :class:`~app.tenant.context.TenantContext`."""

    org_id: UUID
    user_id: UUID
    site_ids: tuple[UUID, ...]
    primary_site_id: UUID | None


@dataclass(frozen=True, slots=True)
class _JWK:
    kid: str | None
    modulus: int
    exponent: int


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(segment + padding)
    except (binascii.Error, ValueError) as exc:
        raise TokenInvalid("malformed base64 segment") from exc


def _b64url_int(segment: str) -> int:
    try:
        return int.from_bytes(_b64url_decode(segment), "big")
    except (TypeError, ValueError) as exc:
        raise TokenInvalid("malformed key material") from exc


def _parse_jwks(document: dict[str, Any]) -> tuple[_JWK, ...]:
    raw_keys = document.get("keys")
    if not isinstance(raw_keys, list):
        raise TokenConfigError("JWKS document has no 'keys' list")
    keys: list[_JWK] = []
    for entry in raw_keys:
        if not isinstance(entry, dict):
            continue
        if entry.get("kty") != "RSA" or entry.get("alg") not in (None, "RS256"):
            continue
        if entry.get("use") not in (None, "sig"):
            continue
        modulus, exponent = entry.get("n"), entry.get("e")
        if not isinstance(modulus, str) or not isinstance(exponent, str):
            continue
        try:
            keys.append(
                _JWK(
                    kid=entry.get("kid"),
                    modulus=_b64url_int(modulus),
                    exponent=_b64url_int(exponent),
                )
            )
        except TokenInvalid:
            continue
    return tuple(keys)


def load_jwks() -> tuple[_JWK, ...]:
    """Return the configured RS256 public keys, fetching the JWKS at most every 5 min."""

    inline = os.environ.get("TENANT_JWKS")
    url = os.environ.get("TENANT_JWKS_URL")
    source = f"inline:{hashlib.sha256(inline.encode()).hexdigest()}" if inline else (url or "")
    now = time.monotonic()
    if _cache["source"] == source and now - _cache["fetched_at"] < _CACHE_TTL_SECONDS:
        return cast(tuple[_JWK, ...], _cache["keys"])

    document: Any
    if inline:
        try:
            document = json.loads(inline)
        except json.JSONDecodeError as exc:
            raise TokenConfigError("TENANT_JWKS is not valid JSON") from exc
    elif url:
        try:
            request = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                document = json.loads(response.read().decode())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise TokenConfigError(f"could not load the JWKS from {url}: {exc}") from exc
    else:
        raise TokenConfigError("no JWKS is configured (set TENANT_JWKS or TENANT_JWKS_URL)")

    if not isinstance(document, dict):
        raise TokenConfigError("JWKS document is not a JSON object")
    keys = _parse_jwks(document)
    if not keys:
        raise TokenConfigError("the JWKS contains no usable RS256 signing key")
    _cache.update(source=source, keys=keys, fetched_at=now)
    return keys


def reset_jwks_cache() -> None:
    """Drop the cached JWKS (used by tests and after a key rotation)."""

    _cache.update(source=None, keys=(), fetched_at=0.0)


def _verify_rs256(key: _JWK, signing_input: bytes, signature: bytes) -> bool:
    """RSASSA-PKCS1-v1_5 (SHA-256) signature check with the public key only."""

    size = (key.modulus.bit_length() + 7) // 8
    if len(signature) != size:
        return False
    encoded = pow(int.from_bytes(signature, "big"), key.exponent, key.modulus).to_bytes(size, "big")
    digest_info = _SHA256_DIGEST_INFO + hashlib.sha256(signing_input).digest()
    padding = size - len(digest_info) - 3
    if padding < 8:
        return False
    expected = b"\x00\x01" + b"\xff" * padding + b"\x00" + digest_info
    return hmac.compare_digest(encoded, expected)


def _json_segment(segment: str, name: str) -> dict[str, Any]:
    try:
        value = json.loads(_b64url_decode(segment))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise TokenInvalid(f"{name} is not valid JSON") from exc
    if not isinstance(value, dict):
        raise TokenInvalid(f"{name} is not a JSON object")
    return value


def _uuid(value: object, name: str) -> UUID:
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise TokenInvalid(f"{name} is not a UUID") from exc


def decode(token: str) -> Claims:
    """Verify ``token`` against the JWKS and return its tenant claims."""

    parts = token.split(".")
    if len(parts) != 3:
        raise TokenInvalid("token is not a three-part JWT")

    header = _json_segment(parts[0], "header")
    if header.get("alg") != "RS256":
        # HS256 / none and friends are refused by design: no shared-secret mode exists.
        raise TokenInvalid("unsupported signing algorithm (RS256 required)")

    signing_input = f"{parts[0]}.{parts[1]}".encode()
    signature = _b64url_decode(parts[2])
    keys = load_jwks()
    kid = header.get("kid")
    if kid is None and len(keys) > 1:
        raise TokenInvalid("token has no key id and several signing keys are configured")
    candidates = [key for key in keys if kid is None or key.kid == kid]
    if not candidates:
        raise TokenInvalid("unknown key id")
    if not any(_verify_rs256(key, signing_input, signature) for key in candidates):
        raise TokenInvalid("signature mismatch")

    payload = _json_segment(parts[1], "payload")
    exp = payload.get("exp")
    if exp is None:
        raise TokenInvalid("token has no expiry")
    try:
        expired = int(exp) < int(time.time())
    except (TypeError, ValueError) as exc:
        raise TokenInvalid("expiry is not a timestamp") from exc
    if expired:
        raise TokenInvalid("token expired")

    issuer = payload.get("iss")
    if issuer is None or issuer != settings.jwt_issuer:
        raise TokenInvalid("unexpected issuer")
    audience = settings.jwt_audience
    if audience is not None:
        token_audience = payload.get("aud")
        audiences = token_audience if isinstance(token_audience, list) else [token_audience]
        if audience not in audiences:
            raise TokenInvalid("unexpected audience")

    raw_sites = payload.get("site_ids") or []
    if not isinstance(raw_sites, list):
        raise TokenInvalid("site_ids is not a list")
    site_ids = tuple(_uuid(site, "site_ids[]") for site in raw_sites)
    primary = payload.get("primary_site_id")
    primary_site_id = _uuid(primary, "primary_site_id") if primary else None
    if primary_site_id is not None and primary_site_id not in site_ids:
        raise TokenInvalid("primary_site_id is not in site_ids")

    return Claims(
        org_id=_uuid(payload.get("org_id"), "org_id"),
        user_id=_uuid(payload.get("user_id"), "user_id"),
        site_ids=site_ids,
        primary_site_id=primary_site_id,
    )


__all__ = ["Claims", "decode", "load_jwks", "reset_jwks_cache"]
