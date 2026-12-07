"""Platform configuration.

Every path the platform touches is resolved here, once, from the environment.
Nothing else in the package reads ``os.environ`` for a location.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Version of the feature definitions. Bumping it is how a definition change
#: lands without rewriting history: snapshots are keyed by this string.
FEATURE_SET_VERSION = "fs1"

#: First version of the fact contract. Recorded on every batch so a fact can
#: always be read back against the rules that produced it.
FACT_SCHEMA_VERSION = "1"


@dataclass(frozen=True)
class Paths:
    root: Path
    landing: Path
    warehouse: Path

    @property
    def facts(self) -> Path:
        return self.warehouse / "facts"

    @property
    def fact_links(self) -> Path:
        return self.warehouse / "fact_links"

    @property
    def quarantine(self) -> Path:
        return self.warehouse / "quarantine"

    @property
    def runs(self) -> Path:
        return self.warehouse / "runs"


def paths() -> Paths:
    root = Path(os.environ.get("ORA_DATA_DIR", REPO_ROOT / "data"))
    warehouse = Path(os.environ.get("ORA_WAREHOUSE_DIR", root / "warehouse"))
    return Paths(root=root, landing=root / "landing", warehouse=warehouse)


def database_url() -> str | None:
    """Postgres DSN, or None when the deployment runs file-only.

    The Postgres path is opt-in everywhere: tests, the loader and the quality
    checks all degrade to the DuckDB-backed store when this is unset, so a
    clone with no Docker still runs the whole pipeline.
    """
    return os.environ.get("DATABASE_URL") or None
