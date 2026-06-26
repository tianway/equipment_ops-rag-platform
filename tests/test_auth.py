import hmac
import json
import time
from base64 import urlsafe_b64encode
from hashlib import sha256

import pytest

from equipment_ops_rag_platform.core.auth import _decode_hs256_jwt


def test_decode_hs256_jwt_accepts_valid_token() -> None:
    payload = _decode_hs256_jwt(
        _jwt({"sub": "user-1", "tenant_id": "tenant-1"}),
        "dev-only-change-me",
    )

    assert payload["sub"] == "user-1"
    assert payload["tenant_id"] == "tenant-1"


def test_decode_hs256_jwt_rejects_bad_signature() -> None:
    with pytest.raises(ValueError, match="signature"):
        _decode_hs256_jwt(
            _jwt({"sub": "user-1", "tenant_id": "tenant-1"}, secret="wrong"),
            "dev-only-change-me",
        )


def test_decode_hs256_jwt_rejects_expired_token() -> None:
    with pytest.raises(ValueError, match="expired"):
        _decode_hs256_jwt(
            _jwt({"sub": "user-1", "tenant_id": "tenant-1", "exp": time.time() - 1}),
            "dev-only-change-me",
        )


def _jwt(payload: dict[str, object], secret: str = "dev-only-change-me") -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    header_segment = _b64_json(header)
    payload_segment = _b64_json(payload)
    signed_payload = f"{header_segment}.{payload_segment}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signed_payload, sha256).digest()
    return f"{header_segment}.{payload_segment}.{_b64(signature)}"


def _b64_json(payload: dict[str, object]) -> str:
    return _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))


def _b64(payload: bytes) -> str:
    return urlsafe_b64encode(payload).decode("ascii").rstrip("=")
