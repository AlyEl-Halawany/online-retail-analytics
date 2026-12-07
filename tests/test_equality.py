"""The proof that incremental recompute equals a full rebuild.

Both modes must start from the same state: the incremental run reads the state
the earlier full run wrote. The comparison is on the whole frame, dtypes
included, because a silent dtype change is how "equal" numbers stop being equal.
"""

from __future__ import annotations

from datetime import date

import pytest
from pandas.testing import assert_frame_equal

pytestmark = [pytest.mark.equality, pytest.mark.integration]

EARLIER = date(2011, 10, 31)
LATER = date(2011, 12, 9)


def test_incremental_equals_full(loaded_paths):
    from cip.features import snapshots
    from cip.storage.store import open_store

    store = open_store(loaded_paths)
    try:
        snapshots.reset_state(store)
        snapshots.full_snapshot(loaded_paths, store, EARLIER)
        incremental = snapshots.incremental_snapshot(
            loaded_paths, store, LATER, since=EARLIER
        )
        snapshots.reset_state(store)
        full = snapshots.full_snapshot(loaded_paths, store, LATER)
    finally:
        store.close()

    assert len(incremental.frame) == len(full.frame)
    assert_frame_equal(
        incremental.frame.sort_values("customer_key").reset_index(drop=True),
        full.frame.sort_values("customer_key").reset_index(drop=True),
        check_dtype=True,
    )
