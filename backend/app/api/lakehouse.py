"""Read-only Apache Iceberg Lakehouse snapshot metadata and DuckDB 2.0 parity API.

Purpose:
    Exposes `GET /api/v1/lakehouse/snapshots` so operators and the Executive Cockpit can
    inspect PyIceberg SQLite catalog snapshots and DuckDB 2.0 `iceberg_scan` parity.

Responsibilities:
    - Offloads synchronous PyIceberg metadata reads and DuckDB 2.0 `iceberg_scan` row counts
      to worker threads via `asyncio.to_thread` to keep the FastAPI event loop non-blocking.
    - Returns sanitized snapshot summaries without exposing local host filesystem paths or
      raw internal stack traces.

Dependencies:
    - `fastapi`, `pydantic`, `app.core.config`, and `app.lakehouse.sync_iceberg`.

Integration:
    Mounted in `app.main` and verified by `tests/unit/test_phase3_apis.py`.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.core.config import get_settings
from app.governance.auth import require_privileged_auditor
from app.governance.personas import UserContext
from app.lakehouse.sync_iceberg import _catalog, query_iceberg_row_count

logger = logging.getLogger("sentinelbi.api.lakehouse")

router = APIRouter(prefix="/api/v1/lakehouse", tags=["lakehouse"])


class IcebergSnapshotInfo(BaseModel):
    """Summary metadata for a single Apache Iceberg table snapshot."""

    model_config = ConfigDict(extra="forbid")

    snapshot_id: int
    parent_snapshot_id: int | None = None
    sequence_number: int | None = None
    timestamp_ms: int
    timestamp_utc: str
    operation: str = "append"
    summary: dict[str, str] = Field(default_factory=dict)


class LakehouseSnapshotsResponse(BaseModel):
    """Response contract for `GET /api/v1/lakehouse/snapshots`."""

    model_config = ConfigDict(extra="forbid")

    table: str
    catalog_type: str = "pyiceberg_sqlite"
    current_snapshot_id: int | None = None
    snapshot_count: int
    duckdb_row_count: int
    snapshots: list[IcebergSnapshotInfo] = Field(default_factory=list)


def _read_snapshots_sync(lakehouse_dir: Path) -> LakehouseSnapshotsResponse:
    """Read PyIceberg snapshot metadata and DuckDB 2.0 row count synchronously."""
    catalog = _catalog(lakehouse_dir)
    table = catalog.load_table("retail.fact_sales")
    duckdb_rows = query_iceberg_row_count(lakehouse_dir)

    current_snap = table.current_snapshot()
    current_snap_id = int(current_snap.snapshot_id) if current_snap is not None else None

    snap_items: list[IcebergSnapshotInfo] = []
    for snap in table.metadata.snapshots:
        ts_ms = int(snap.timestamp_ms)
        ts_utc = datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        op_name = "append"
        summary_dict: dict[str, str] = {}
        if snap.summary is not None:
            op_name = str(snap.summary.operation.value)
            summary_dict = {str(k): str(v) for k, v in snap.summary.additional_properties.items()}
        snap_items.append(
            IcebergSnapshotInfo(
                snapshot_id=int(snap.snapshot_id),
                parent_snapshot_id=(
                    int(snap.parent_snapshot_id) if snap.parent_snapshot_id is not None else None
                ),
                sequence_number=(
                    int(snap.sequence_number) if snap.sequence_number is not None else None
                ),
                timestamp_ms=ts_ms,
                timestamp_utc=ts_utc,
                operation=op_name,
                summary=summary_dict,
            )
        )

    snap_items.sort(key=lambda s: s.timestamp_ms, reverse=True)
    return LakehouseSnapshotsResponse(
        table="retail.fact_sales",
        current_snapshot_id=current_snap_id,
        snapshot_count=len(snap_items),
        duckdb_row_count=duckdb_rows,
        snapshots=snap_items,
    )


@router.get("/snapshots", response_model=LakehouseSnapshotsResponse)
async def list_lakehouse_snapshots(
    _principal: Annotated[UserContext, Depends(require_privileged_auditor)],
) -> LakehouseSnapshotsResponse:
    """Return Apache Iceberg snapshot history and DuckDB 2.0 row parity for `retail.fact_sales`."""
    settings = get_settings()
    try:
        return await asyncio.to_thread(_read_snapshots_sync, settings.lakehouse_dir)
    except Exception:
        logger.exception("Failed to inspect PyIceberg / DuckDB lakehouse snapshots")
        raise HTTPException(
            status_code=503,
            detail="Lakehouse snapshot catalog is temporarily unavailable.",
        ) from None
