"""FastAPI authentication and persona authorization dependencies for SentinelBI.

Purpose:
    Enforces fail-closed bearer authentication and persona/role authorization in staging and
    production while supporting an explicit development-only Persona Switcher for local demos.

Responsibilities:
    - Verifies signed HMAC-SHA256 bearer tokens (`<persona>.<exp_unix>.<sig_hex>`) via
      `hmac.compare_digest` whenever `environment != "development"` or `require_api_auth=True`.
    - Prevents unauthenticated privilege escalation and cross-persona impersonation on
      `/api/v1/chat/stream`, `/api/v1/audit/*`, and `/api/v1/lakehouse/*`.
    - Restricts global audit ledger, chain verification, and lakehouse snapshot endpoints to
      privileged roles (`executive`, `auditor`).

Dependencies:
    - `fastapi`, `hmac`, `hashlib`, `time`, `app.core.config`, `app.governance.personas`.

Integration:
    Injected via `Depends(...)` across `app.api.{chat,audit,lakehouse}`.
"""

from __future__ import annotations

import hashlib
import hmac
import time

from fastapi import HTTPException, Request

from app.core.config import Settings, get_settings
from app.governance.personas import UserContext, resolve_persona

_AUDIT_ALLOWED_ROLES: frozenset[str] = frozenset({"executive", "auditor"})


def mint_persona_token(
    persona: str,
    secret: str,
    *,
    ttl_seconds: int = 3600,
    issued_at: int | None = None,
) -> str:
    """Mint a short-lived HMAC-SHA256 bearer token bound to a server-defined persona."""
    user = resolve_persona(persona)
    if not secret:
        raise ValueError("Token signing secret cannot be empty")
    now_ts = issued_at if issued_at is not None else int(time.time())
    exp_ts = now_ts + ttl_seconds
    payload = f"{user.persona}.{exp_ts}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_persona_token(token: str, secret: str) -> UserContext:
    """Verify an HMAC-SHA256 persona bearer token in constant time and return `UserContext`."""
    if not secret:
        raise ValueError("Token signing secret cannot be empty")
    parts = token.strip().rsplit(".", 2)
    if len(parts) != 3:
        raise ValueError("Malformed bearer token")
    persona_name, exp_raw, provided_sig = parts
    try:
        exp_ts = int(exp_raw)
    except ValueError as exc:
        raise ValueError("Invalid token expiration") from exc
    if exp_ts < int(time.time()):
        raise ValueError("Bearer token expired")
    payload = f"{persona_name}.{exp_ts}"
    expected_sig = hmac.new(
        secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig.encode("utf-8"), expected_sig.encode("utf-8")):
        raise ValueError("Invalid bearer token signature")
    return resolve_persona(persona_name)


def _auth_enforced(settings: Settings) -> bool:
    return settings.environment != "development" or settings.require_api_auth


def _extract_bearer_token(request: Request) -> str | None:
    auth_header = (request.headers.get("authorization") or "").strip()
    if not auth_header:
        return None
    scheme, _, token = auth_header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Invalid Authorization header format.")
    return token.strip()


def resolve_chat_user(request: Request, requested_persona: str) -> UserContext:
    """Resolve the authorized `UserContext` for `/api/v1/chat/stream`.

    - When auth is enforced (non-development or `require_api_auth=True`), requires a valid
      Bearer token and rejects requests whose `persona` does not match the token's identity.
    - In local `development` demo mode without a Bearer token, resolves `requested_persona`
      from the server-side `PERSONA_REGISTRY`.
    """
    settings = get_settings()
    token = _extract_bearer_token(request)

    if token is not None:
        secret = settings.api_auth_secret
        if not secret:
            raise HTTPException(status_code=503, detail="Authentication secret is not configured.")
        try:
            principal = verify_persona_token(token, secret)
        except ValueError:
            raise HTTPException(
                status_code=401, detail="Invalid or expired bearer token."
            ) from None
        if principal.persona != requested_persona:
            raise HTTPException(
                status_code=403,
                detail="Requested persona does not match authenticated principal.",
            )
        return principal

    if _auth_enforced(settings):
        raise HTTPException(
            status_code=401,
            detail="Authentication required for analytics streaming endpoint.",
        )

    try:
        return resolve_persona(requested_persona)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def require_authenticated_user(request: Request) -> UserContext:
    """Authorize any valid authenticated persona for governed read-only metadata endpoints."""
    settings = get_settings()
    token = _extract_bearer_token(request)

    if token is not None:
        secret = settings.api_auth_secret
        if not secret:
            raise HTTPException(status_code=503, detail="Authentication secret is not configured.")
        try:
            return verify_persona_token(token, secret)
        except ValueError:
            raise HTTPException(
                status_code=401, detail="Invalid or expired bearer token."
            ) from None

    if _auth_enforced(settings):
        raise HTTPException(
            status_code=401,
            detail="Authentication required for semantic governance endpoint.",
        )

    header_persona = (request.headers.get("x-sentinel-persona") or "").strip()
    if header_persona:
        try:
            return resolve_persona(header_persona)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    return resolve_persona("APAC_Manager")


def require_privileged_auditor(request: Request) -> UserContext:
    """Authorize callers for global audit ledger, chain verification, and lakehouse endpoints."""
    settings = get_settings()
    token = _extract_bearer_token(request)

    if token is not None:
        secret = settings.api_auth_secret
        if not secret:
            raise HTTPException(status_code=503, detail="Authentication secret is not configured.")
        try:
            principal = verify_persona_token(token, secret)
        except ValueError:
            raise HTTPException(
                status_code=401, detail="Invalid or expired bearer token."
            ) from None
        if principal.role not in _AUDIT_ALLOWED_ROLES:
            raise HTTPException(
                status_code=403,
                detail="Insufficient role privileges for governance/audit endpoint.",
            )
        return principal

    if _auth_enforced(settings):
        raise HTTPException(
            status_code=401,
            detail="Authentication required for governance/audit endpoint.",
        )

    # In local development demo mode, respect explicit persona header if supplied.
    header_persona = (request.headers.get("x-sentinel-persona") or "").strip()
    if header_persona:
        try:
            dev_user = resolve_persona(header_persona)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        if dev_user.role not in _AUDIT_ALLOWED_ROLES:
            raise HTTPException(
                status_code=403,
                detail="Insufficient persona privileges for governance/audit endpoint.",
            )
        return dev_user

    return resolve_persona("Compliance_Auditor")
