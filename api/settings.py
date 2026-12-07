"""Deployment settings, resolved once.

Nothing else in the app tier reads ``os.environ`` for a location or a secret.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from cip.config import REPO_ROOT, Paths


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """One immutable settings object, passed explicitly.

    Tests build one directly; ``from_env`` is only for the two entry points
    (``api.app.main:create_app`` and ``worker.__main__``).
    """

    #: Postgres DSN. ``None`` means DuckDB-backed state, as in the foundation.
    database_url: str | None = None
    #: Root the warehouse and landing directories hang off.
    data_dir: Path = REPO_ROOT / "data" / "platform"
    #: Where the fact Parquet lives. Analytical jobs read this and nothing else.
    warehouse_dir: Path | None = None
    #: Where audience exports are written, with their manifests beside them.
    export_dir: Path = REPO_ROOT / "data" / "exports"

    jwt_secret: str = "dev-only-insecure-secret-change-me"
    jwt_algorithm: str = "HS256"
    jwt_ttl_seconds: int = 8 * 3600
    jwt_issuer: str = "retail-cip"

    #: Run the worker inside the API process. Required when state is DuckDB,
    #: because DuckDB allows one writer per file and the API writes audit rows.
    embedded_worker: bool = False
    worker_poll_seconds: float = 1.0
    worker_id: str = "worker-local"

    #: Freshness service level per materialised dataset, in hours. The 360 view
    #: degrades to the rule-based segment and says so past this.
    freshness_sla_hours: dict[str, float] = field(
        default_factory=lambda: {
            "customer_score": 36.0,
            "customer_profile": 36.0,
            "segment_daily": 36.0,
            "cohort_cell": 24 * 8.0,
        }
    )
    #: The local hour by which a successful scoring run must exist (the plan's
    #: first alert). Only used to compute the alert, never to schedule.
    scoring_deadline_hour: int = 6

    def paths(self) -> Paths:
        warehouse = self.warehouse_dir or (self.data_dir / "warehouse")
        return Paths(root=self.data_dir, landing=self.data_dir / "landing", warehouse=warehouse)

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(os.environ.get("ORA_DATA_DIR", REPO_ROOT / "data" / "platform"))
        warehouse = os.environ.get("ORA_WAREHOUSE_DIR")
        export_dir = Path(os.environ.get("APP_EXPORT_DIR", REPO_ROOT / "data" / "exports"))
        return cls(
            database_url=os.environ.get("DATABASE_URL") or None,
            data_dir=data_dir,
            warehouse_dir=Path(warehouse) if warehouse else None,
            export_dir=export_dir,
            jwt_secret=os.environ.get("APP_JWT_SECRET", cls.jwt_secret),
            jwt_ttl_seconds=int(os.environ.get("APP_JWT_TTL_SECONDS", cls.jwt_ttl_seconds)),
            embedded_worker=_bool("APP_EMBEDDED_WORKER", False),
            worker_poll_seconds=float(os.environ.get("APP_WORKER_POLL_SECONDS", 1.0)),
            worker_id=os.environ.get("APP_WORKER_ID", "worker-local"),
        )

    @property
    def engine(self) -> str:
        return "postgres" if self.database_url else "duckdb"


def now() -> datetime:
    """The clock. Indirected so a test can freeze it where that matters."""
    return _utcnow()
