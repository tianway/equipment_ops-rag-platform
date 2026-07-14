import base64
import hashlib
import hmac
import json
import time
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ValidationError

from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.domain import TenantId


class AuthenticatedPrincipal(BaseModel):
    subject: str
    tenant_id: str
    scopes: tuple[str, ...] = ()


bearer_scheme = HTTPBearer(auto_error=False)


def require_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthenticatedPrincipal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized()
    try:
        payload = _decode_hs256_jwt(credentials.credentials, settings.auth_jwt_secret)
    except ValueError as exc:
        raise _unauthorized() from exc

    subject = payload.get("sub")
    tenant_id = payload.get("tenant_id")
    if not isinstance(subject, str) or not subject:
        raise _unauthorized()
    if not isinstance(tenant_id, str):
        raise _unauthorized()
    try:
        tenant_id = str(TenantId(tenant_id))
    except ValidationError as exc:
        raise _unauthorized() from exc
    scopes = payload.get("scopes", ())
    if not isinstance(scopes, list | tuple) or not all(isinstance(scope, str) for scope in scopes):
        raise _unauthorized()
    return AuthenticatedPrincipal(subject=subject, tenant_id=tenant_id, scopes=tuple(scopes))


def require_scope(principal: AuthenticatedPrincipal, scope: str) -> None:
    if scope not in principal.scopes:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


def _decode_hs256_jwt(token: str, secret: str) -> dict[str, object]:
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError("JWT must have three segments")
    header = _decode_json_segment(parts[0])
    if header.get("alg") != "HS256":
        raise ValueError("JWT must use HS256")
    signed_payload = f"{parts[0]}.{parts[1]}".encode("ascii")
    expected_signature = hmac.new(
        secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).digest()
    actual_signature = _base64url_decode(parts[2])
    if not hmac.compare_digest(expected_signature, actual_signature):
        raise ValueError("JWT signature mismatch")

    payload = _decode_json_segment(parts[1])
    expires_at = payload.get("exp")
    if expires_at is not None:
        if not isinstance(expires_at, int | float) or expires_at < time.time():
            raise ValueError("JWT expired")
    return payload


def _decode_json_segment(segment: str) -> dict[str, object]:
    payload = json.loads(_base64url_decode(segment))
    if not isinstance(payload, dict):
        raise ValueError("JWT segment must decode to an object")
    return payload


def _base64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized",
        headers={"WWW-Authenticate": "Bearer"},
    )
