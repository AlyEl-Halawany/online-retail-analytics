"""RFM: the same data must produce the same segments, in any row order.

This is the test the rebuild was asked for. It shuffles the input and asserts
the output is identical - and, so that the test cannot pass by accident on data
where ties do not exist, it also asserts that the old scorer *does* move on the
same shuffle. A test that only shows the new code is stable, without showing the
old code was not, would not have caught the original defect.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from services.rfm import compute

AS_OF = date(2011, 12, 9)


def test_shuffle_does_not_move_a_score(synthetic_snapshot):
    frame = synthetic_snapshot
    first, _ = compute.compute(frame, AS_OF)

    for seed in (1, 2, 99):
        shuffled = frame.sample(frac=1.0, random_state=seed).reset_index(drop=True)
        other, _ = compute.compute(shuffled, AS_OF)
        assert other["population"] == first["population"]
        assert other["cut_points"] == first["cut_points"]
        assert other["segments"] == first["segments"]
        assert other["stability"]["this_rule"]["customers_moved_any_score"] == 0


def test_membership_is_identical_after_a_shuffle(synthetic_snapshot):
    frame = synthetic_snapshot
    _, membership = compute.compute(frame, AS_OF)
    shuffled = frame.sample(frac=1.0, random_state=5).reset_index(drop=True)
    _, other = compute.compute(shuffled, AS_OF)
    pd.testing.assert_frame_equal(membership, other)


def test_legacy_scorer_moves_on_the_same_shuffle(synthetic_snapshot):
    """The defect is reproducible, which is what makes the fix meaningful."""
    payload, _ = compute.compute(synthetic_snapshot, AS_OF)
    legacy = payload["stability"]["legacy_rank_first"]
    assert legacy["customers_moved_f_score"] > 0
    assert legacy["customers_moved_segment"] > 0


def test_ties_get_equal_scores(synthetic_snapshot):
    """Every customer with one invoice has the same frequency score."""
    scored = compute.assign(compute.score(synthetic_snapshot))
    single = scored[scored["frequency_orders"] == 1]
    assert single["rfm_frequency_score"].nunique() == 1


def test_every_customer_lands_in_a_named_segment(synthetic_snapshot):
    payload, membership = compute.compute(synthetic_snapshot, AS_OF)
    assert payload["coverage"]["unassigned"] == 0
    assert set(membership["segment"]).issubset(set(compute.SEGMENTS))
    assert len(membership) == payload["population"]["customers"]


def test_cut_points_are_quantiles_of_the_values(synthetic_snapshot):
    cuts = compute.cut_points(synthetic_snapshot["monetary_net"])
    values = sorted(synthetic_snapshot["monetary_net"])
    assert cuts == sorted(cuts)
    assert values[0] <= cuts[0] <= values[-1]
