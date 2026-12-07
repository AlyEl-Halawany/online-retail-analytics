"""The Postgres path, gated on ORA_TEST_DATABASE_URL.

Everything above runs on DuckDB alone. This is the only test that needs a
server, and it covers the one thing that actually differs between the two
engines: how a DataFrame crosses the wire (COPY, NULLs, Decimal, dates).
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

pytestmark = pytest.mark.postgres

URL = os.environ.get("ORA_TEST_DATABASE_URL")


@pytest.fixture()
def pg_store(loaded_paths):
    if not URL:
        pytest.skip("ORA_TEST_DATABASE_URL is not set")
    from cip.storage.store import open_store

    store = open_store(loaded_paths, url=URL)
    yield store
    store.close()


def test_bulk_copy_preserves_null_decimal_and_date(pg_store):
    frame = pd.DataFrame(
        {
            "a": [1, 2],
            "b": [Decimal("1.2345"), None],
            "c": [date(2011, 12, 9), date(2011, 1, 1)],
        }
    )
    pg_store.execute("CREATE TEMP TABLE wire (a INT, b NUMERIC(18,4), c DATE)")
    pg_store.copy_df("wire", frame, ["a", "b", "c"])
    back = pg_store.query_df("SELECT a, b, c FROM wire ORDER BY a")

    assert list(back["a"]) == [1, 2]
    assert back["b"].iloc[0] == Decimal("1.2345")
    assert pd.isna(back["b"].iloc[1])
    assert back["c"].iloc[0] == date(2011, 12, 9)


def test_snapshot_roundtrip_in_postgres(loaded_paths):
    if not URL:
        pytest.skip("ORA_TEST_DATABASE_URL is not set")
    from cip.features import snapshots
    from cip.storage.store import open_store

    store = open_store(loaded_paths, url=URL)
    try:
        snapshots.reset_state(store)
        full = snapshots.snapshot(loaded_paths, store, date(2011, 12, 9), "full")
        stored = store.scalar(
            "SELECT count(*) FROM feature_snapshot WHERE as_of = " + store.placeholder,
            [date(2011, 12, 9)],
        )
    finally:
        store.close()

    assert int(stored) == len(full.frame)
