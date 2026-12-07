"""Shared fixtures.

The unit tests below never touch the network or a database. The tests that need
the real extract skip when it is not loaded, so `pytest tests` is useful on a
bare clone and the CI job (which fetches the extract) runs everything.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


def data_root() -> Path:
    return Path(os.environ.get("ORA_DATA_DIR", "data/platform"))


@pytest.fixture(scope="session")
def loaded_paths():
    facts = data_root() / "warehouse" / "facts"
    if not facts.is_dir() or not any(facts.rglob("*.parquet")):
        pytest.skip(f"no loaded warehouse under {data_root()}; run scripts/load.py")
    from cip.config import paths

    return paths()
