"""Workspace authentication status and passcode-to-token exchange endpoints.

Purpose:
    Allows browser clients in authenticated staging/production deployments to sign in via an
    operator-configured workspace passcode (`COCKPIT_ACCESS_CODE`) without manual DevTools
    token pasting, while keeping `REQUIRE_API_AUTH=true` strictly enforced across all BI APIs.

Responsibilities:
    - Exposes `GET /api/v1/auth/status` so the frontend knows whether Bearer auth and
      workspace passcode login are enabled (never leaking secrets).
    - Exposes `POST /api/v1/auth/session` to verify `COCKPIT_ACCESS_CODE` in constant time
      with per-client brute-force rate limiting and mint short-lived persona Bearer tokens.

Dependencies:
    - `fastapi`, `pydantic`, `app.core.config`, `app.governance.auth`, `app.governance.personas`.
"""

from __future__ import annotations

import hmac
import ipaddress
import threading
import time
from collections import deque

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.config import get_settings
from app.governance.auth import mint_persona_token
from app.governance.personas import resolve_persona

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_COCKPIT_UI_PERSONAS: tuple[str, ...] = (
    "Global_VP",
    "APAC_Manager",
    "EMEA_Analyst",
    "Auditor_RO",
)
_SESSION_TTL_SECONDS = 43_200  # 12 hours
_MAX_FAILED_ATTEMPTS = 10
_FAILURE_WINDOW_SECONDS = 60.0
_MAX_TRACKED_CLIENTS = 2048

_TRUSTED_PROXY_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),
)

_rate_lock = threading.Lock()
_failed_attempts: dict[str, deque[float]] = {}


class AuthStatusResponse(BaseModel):
    """Public authentication capabilities metadata (contains zero secrets)."""

    model_config = ConfigDict(extra="forbid")

    auth_required: bool
    passcode_login_enabled: bool
    environment: str


class AuthSessionRequest(BaseModel):
    """Passcode sign-in payload for `POST /api/v1/auth/session`."""

    model_config = ConfigDict(extra="forbid")

    passcode: str = Field(min_length=1, max_length=256)
    persona: str = Field(default="Global_VP", min_length=1, max_length=64)

    @field_validator("persona")
    @classmethod
    def _validate_persona(cls, value: str) -> str:
        return resolve_persona(value).persona


class AuthSessionResponse(BaseModel):
    """Signed short-lived persona tokens issued after valid passcode verification."""

    model_config = ConfigDict(extra="forbid")

    active_persona: str
    token: str
    expires_at: int
    persona_tokens: dict[str, str]


def _strip_host_port(raw_token: str) -> str:
    token = raw_token.strip()
    if token.startswith("["):
        end_idx = token.find("]")
        if end_idx > 1:
            return token[1:end_idx]
    if token.count(":") == 1:
        host, port = token.rsplit(":", 1)
        if port.isdigit():
            return host
    return token


def _parse_ip(raw_token: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    candidate = _strip_host_port(raw_token)
    if not candidate:
        return None
    try:
        parsed = ipaddress.ip_address(candidate)
    except ValueError:
        return None
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        return parsed.ipv4_mapped
    return parsed


def _is_trusted_proxy_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(addr in network for network in _TRUSTED_PROXY_NETWORKS)


def _normalize_ip_bucket(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> str:
    if isinstance(addr, ipaddress.IPv6Address):
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def _client_key(request: Request, *, trust_proxy_headers: bool = True) -> str:
    peer_host = request.client.host if request.client and request.client.host else None
    peer_ip = _parse_ip(peer_host) if peer_host else None
    peer_is_trusted_proxy = (peer_host == "testclient") or (
        peer_ip is not None and _is_trusted_proxy_ip(peer_ip)
    )

    if trust_proxy_headers and peer_is_trusted_proxy:
        xff_values = request.headers.getlist("x-forwarded-for")
        if xff_values:
            raw_tokens = [
                part.strip()
                for header_val in xff_values
                for part in header_val.split(",")
                if part.strip()
            ]
            parsed_ips = [ip for tok in raw_tokens if (ip := _parse_ip(tok)) is not None]
            for candidate_ip in reversed(parsed_ips):
                if not _is_trusted_proxy_ip(candidate_ip):
                    return _normalize_ip_bucket(candidate_ip)
            if parsed_ips:
                return _normalize_ip_bucket(parsed_ips[-1])

    if peer_ip is not None:
        return _normalize_ip_bucket(peer_ip)
    if peer_host:
        return peer_host[:64]
    return "unknown"


def _prune_failures(bucket: deque[float], now: float) -> None:
    cutoff = now - _FAILURE_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()


def _check_rate_limit(client_key: str) -> None:
    now = time.monotonic()
    with _rate_lock:
        bucket = _failed_attempts.get(client_key)
        if bucket is None:
            return
        _prune_failures(bucket, now)
        if not bucket:
            _failed_attempts.pop(client_key, None)
            return
        if len(bucket) >= _MAX_FAILED_ATTEMPTS:
            raise HTTPException(
                status_code=429,
                detail="Too many failed sign-in attempts. Please wait 60 seconds.",
                headers={"Retry-After": str(int(_FAILURE_WINDOW_SECONDS))},
            )


def _record_failure(client_key: str) -> None:
    now = time.monotonic()
    with _rate_lock:
        if client_key not in _failed_attempts and len(_failed_attempts) >= _MAX_TRACKED_CLIENTS:
            stale_keys = [
                k
                for k, v in _failed_attempts.items()
                if not v or (now - v[-1]) >= _FAILURE_WINDOW_SECONDS
            ]
            for stale_key in stale_keys:
                _failed_attempts.pop(stale_key, None)
            while len(_failed_attempts) >= _MAX_TRACKED_CLIENTS:
                oldest_key = min(
                    _failed_attempts,
                    key=lambda k: _failed_attempts[k][-1] if _failed_attempts[k] else 0.0,
                )
                _failed_attempts.pop(oldest_key, None)
        bucket = _failed_attempts.setdefault(client_key, deque())
        _prune_failures(bucket, now)
        bucket.append(now)


def _clear_failures(client_key: str) -> None:
    with _rate_lock:
        _failed_attempts.pop(client_key, None)


def reset_auth_rate_limiter() -> None:
    """Clear in-memory failed login counters (used in deterministic unit tests)."""
    with _rate_lock:
        _failed_attempts.clear()


@router.get("/status", response_model=AuthStatusResponse)
async def auth_status() -> AuthStatusResponse:
    """Return whether API Bearer auth and workspace passcode sign-in are active."""
    settings = get_settings()
    auth_required = settings.environment != "development" or settings.require_api_auth
    return AuthStatusResponse(
        auth_required=auth_required,
        passcode_login_enabled=bool(settings.cockpit_access_code.strip()),
        environment=settings.environment,
    )


@router.post("/session", response_model=AuthSessionResponse)
async def create_auth_session(
    body: AuthSessionRequest,
    request: Request,
) -> AuthSessionResponse:
    """Verify the configured workspace passcode and mint signed persona Bearer tokens."""
    settings = get_settings()
    expected_code = settings.cockpit_access_code.strip()
    if not expected_code:
        raise HTTPException(
            status_code=503,
            detail="Workspace passcode sign-in is not configured on this server.",
        )

    auth_secret = settings.resolved_api_auth_secret
    if not auth_secret:
        raise HTTPException(
            status_code=503,
            detail="Authentication signing secret is not configured.",
        )

    client_key = _client_key(request, trust_proxy_headers=settings.trust_proxy_headers)
    _check_rate_limit(client_key)

    provided_bytes = body.passcode.strip().encode("utf-8")
    expected_bytes = expected_code.encode("utf-8")
    if not hmac.compare_digest(provided_bytes, expected_bytes):
        _record_failure(client_key)
        raise HTTPException(
            status_code=401,
            detail="Invalid workspace passcode.",
        )

    _clear_failures(client_key)
    issued_at = int(time.time())
    expires_at = issued_at + _SESSION_TTL_SECONDS
    persona_tokens: dict[str, str] = {}
    for persona_name in _COCKPIT_UI_PERSONAS:
        persona_tokens[persona_name] = mint_persona_token(
            persona_name,
            auth_secret,
            ttl_seconds=_SESSION_TTL_SECONDS,
            issued_at=issued_at,
        )
    if body.persona not in persona_tokens:
        persona_tokens[body.persona] = mint_persona_token(
            body.persona,
            auth_secret,
            ttl_seconds=_SESSION_TTL_SECONDS,
            issued_at=issued_at,
        )

    return AuthSessionResponse(
        active_persona=body.persona,
        token=persona_tokens[body.persona],
        expires_at=expires_at,
        persona_tokens=persona_tokens,
    )
