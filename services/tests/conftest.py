"""Fixtures for the service tests.

Everything here is synthetic and small: the tests that need the real extract
skip when it is not loaded, and the ones that prove a property (determinism,
censoring, the likelihood) do not need a warehouse at all.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


def data_root() -> Path:
    """The root the product itself resolves: ORA_DATA_DIR, else <repo>/data.

    Asking cip.config rather than re-deriving the path here is the point: the
    skip check and the fixtures must look where the service looks, or a
    checkout with no data errors instead of skipping.
    """
    from cip.config import paths

    return paths().root


@pytest.fixture(scope="session")
def loaded_paths():
    """The real warehouse, when it has been loaded."""
    from cip.config import paths

    resolved = paths()
    facts = resolved.warehouse / "facts"
    if not facts.is_dir() or not any(facts.rglob("*.parquet")):
        pytest.skip(f"no loaded warehouse under {facts}; run scripts/load.py")

    return resolved


@pytest.fixture(scope="session")
def store(loaded_paths):
    from cip.storage.store import open_store

    handle = open_store(loaded_paths)
    yield handle
    handle.close()


@pytest.fixture
def synthetic_snapshot(customers: int = 400, seed: int = 3) -> pd.DataFrame:
    """A snapshot-shaped frame with the ties that make RFM hard.

    Frequency is deliberately lumpy - a third of the base buys once - because
    that is the structure that broke the old scorer.
    """
    rng = np.random.default_rng(seed)
    frequency = rng.choice([1, 1, 1, 2, 2, 3, 5, 9, 17], size=customers)
    monetary = np.round(rng.gamma(2.0, 400.0, size=customers) * frequency, 2)
    recency = rng.integers(1, 700, size=customers)
    first = [date(2010, 1, 1) + timedelta(days=int(v)) for v in rng.integers(0, 600, size=customers)]
    last = [f + timedelta(days=int(r)) for f, r in zip(first, recency)]
    return pd.DataFrame(
        {
            "customer_key": [f"C{i:05d}" for i in range(customers)],
            "as_of": date(2011, 12, 9),
            "feature_set_version": "fs1",
            "country": "United Kingdom",
            "first_order_date": first,
            "last_order_date": last,
            "recency_days": recency,
            "frequency_orders": frequency,
            "monetary_net": monetary,
            "avg_order_value": monetary / frequency,
            "revenue_last_90d": monetary * 0.2,
            "revenue_prior_90d": monetary * 0.2,
            "credit_lines": np.zeros(customers, dtype="int64"),
            "return_rate": np.zeros(customers),
            "rfm_score": np.zeros(customers, dtype="int64"),
            "segment": ["unknown"] * customers,
        }
    )
