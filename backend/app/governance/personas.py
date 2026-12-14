"""Immutable server-side BI persona registry and UserContext contract.

Purpose:
    Centralizes RBAC role, allowed RLS region tokens, deterministic region hash, and
    PII authorization flags so downstream layers never trust client-supplied security claims.

Responsibilities:
    - Defines frozen `UserContext` Pydantic model with validated region codes and SHA-256
      `region_hash` used by RedisVL 4-Tag RBAC pre-filtering.
    - Provides `PERSONA_REGISTRY` and fail-closed `resolve_persona(persona_name)`.

Dependencies:
    - `pydantic` and `app.db.session.normalize_allowed_regions`.

Integration:
    Consumed by `app.governance.sql_firewall`, `app.cache.semantic_cache`,
    `app.finops.optimizer`, `app.agents.graph`, and `app.api.chat`.
"""

from __future__ import annotations

import hashlib
import re

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from app.db.session import normalize_allowed_regions

_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class UserContext(BaseModel):
    """Immutable server-resolved identity, RLS region scope, and PII clearance."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    persona: str = Field(min_length=1, max_length=64)
    role: str = Field(min_length=1, max_length=64)
    allowed_regions: str = Field(max_length=128)
    pii_cleared: bool = False

    @field_validator("persona", "role")
    @classmethod
    def _validate_token(cls, value: str) -> str:
        if not _SAFE_TOKEN_RE.fullmatch(value):
            raise ValueError(f"Unsafe persona/role token: {value!r}")
        return value

    @field_validator("allowed_regions")
    @classmethod
    def _validate_regions(cls, value: str) -> str:
        return normalize_allowed_regions(value)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def region_hash(self) -> str:
        """Deterministic 16-char SHA-256 digest of sorted regions for Redis Tag filter."""
        sorted_regions = ",".join(sorted(r for r in self.allowed_regions.split(",") if r))
        return hashlib.sha256(sorted_regions.encode("utf-8")).hexdigest()[:16]


PERSONA_REGISTRY: dict[str, UserContext] = {
    "Global_VP": UserContext(
        persona="Global_VP",
        role="executive",
        allowed_regions="APAC,EMEA,NA,LATAM",
        pii_cleared=True,
    ),
    "APAC_Manager": UserContext(
        persona="APAC_Manager",
        role="regional_manager",
        allowed_regions="APAC",
        pii_cleared=False,
    ),
    "EMEA_Manager": UserContext(
        persona="EMEA_Manager",
        role="regional_manager",
        allowed_regions="EMEA",
        pii_cleared=False,
    ),
    "EMEA_Analyst": UserContext(
        persona="EMEA_Analyst",
        role="regional_analyst",
        allowed_regions="EMEA",
        pii_cleared=False,
    ),
    "NA_Manager": UserContext(
        persona="NA_Manager",
        role="regional_manager",
        allowed_regions="NA",
        pii_cleared=False,
    ),
    "LATAM_Manager": UserContext(
        persona="LATAM_Manager",
        role="regional_manager",
        allowed_regions="LATAM",
        pii_cleared=False,
    ),
    "Compliance_Auditor": UserContext(
        persona="Compliance_Auditor",
        role="auditor",
        allowed_regions="APAC,EMEA,NA,LATAM",
        pii_cleared=False,
    ),
    "Auditor_RO": UserContext(
        persona="Auditor_RO",
        role="auditor",
        allowed_regions="APAC,EMEA,NA,LATAM",
        pii_cleared=False,
    ),
}


def resolve_persona(persona_name: str) -> UserContext:
    """Resolve a server-side `UserContext` by persona name, failing closed on unknown values."""
    cleaned = persona_name.strip()
    user = PERSONA_REGISTRY.get(cleaned)
    if user is None:
        valid = ", ".join(sorted(PERSONA_REGISTRY))
        raise ValueError(f"Unknown persona {persona_name!r}. Valid personas: {valid}")
    return user
