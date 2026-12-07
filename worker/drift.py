"""Drift: is tonight's population the one the model was trained on.

One number per input feature and one for the predictions, computed on every
scoring run against a **fixed reference window** - the distribution recorded when
the promoted model was trained. Fixing the reference is what makes the series
comparable: a rolling reference would report "no drift" every time by moving with
the data.

The metric is the population stability index:

    PSI = sum over bins of (current_share - reference_share) * ln(current_share / reference_share)

It is used because it is interpretable (a share of the population moved between
two bins), additive over bins, and the same number for a feature as for a
prediction. Bins are the reference distribution's own deciles for features and
fixed tenths for a probability, so an unchanged population scores near zero by
construction rather than by luck.

Empty bins are the one real trap: a share of zero makes the log infinite. The
convention used here is a floor of 1e-6 on both shares, which caps the penalty
from a bin that emptied out instead of letting one customer dominate the number.
That convention is stated in the stored thresholds so a reader can reproduce the
figure.
"""

from __future__ import annotations

import math

#: A share of exactly zero makes PSI infinite. One in a million is small enough
#: that a genuinely empty bin still scores badly, and large enough that it
#: scores finitely.
EPSILON = 1e-6

#: Ten bins for a probability: fixed tenths, because a probability's range is
#: known and fixed, and reference deciles would move with the reference sample.
PREDICTION_EDGES = [index / 10 for index in range(11)]


def _shares(values: list[float], edges: list[float]) -> list[float]:
    counts = [0] * (len(edges) - 1)
    for value in values:
        index = _bin(value, edges)
        counts[index] += 1
    total = sum(counts) or 1
    return [count / total for count in counts]


def _bin(value: float, edges: list[float]) -> int:
    for index in range(len(edges) - 1):
        if edges[index] <= value < edges[index + 1]:
            return index
    return len(edges) - 2


def psi(reference: list[float], current: list[float], edges: list[float]) -> float:
    """PSI between two samples over fixed bin edges."""
    ref = _shares(reference, edges)
    cur = _shares(current, edges)
    total = 0.0
    for ref_share, cur_share in zip(ref, cur):
        r = max(ref_share, EPSILON)
        c = max(cur_share, EPSILON)
        total += (c - r) * math.log(c / r)
    return total


def decile_edges(values: list[float]) -> list[float]:
    """Ten reference deciles, de-duplicated, with the ends widened.

    A feature that is mostly one value (a count of zero, say) produces repeated
    deciles. Collapsing them keeps every bin non-empty in the reference, which
    is the property the floor exists to protect.
    """
    if not values:
        return [0.0, 1.0]
    ordered = sorted(values)
    edges = [min(ordered[0], 0.0)]
    for step in range(1, 10):
        index = min(len(ordered) - 1, int(round(step / 10 * (len(ordered) - 1))))
        edges.append(ordered[index])
    edges.append(max(ordered[-1], edges[-1] + 1e-9))
    deduped: list[float] = []
    for edge in edges:
        if not deduped or edge > deduped[-1]:
            deduped.append(edge)
    if len(deduped) < 2:  # pragma: no cover - a single-valued feature
        deduped = [deduped[0], deduped[0] + 1e-9]
    return deduped


def reference_distribution(feature_rows: list[dict], predictions: list[float]) -> dict:
    """The reference window, recorded once when a model is promoted.

    It stores the edges and the shares, not the raw values: the reference has to
    be small enough to live in the registry row and stable enough that tonight's
    run is compared against exactly the same bins.
    """
    features: dict[str, dict] = {}
    for name in feature_rows[0] if feature_rows else {}:
        values = [float(row[name]) for row in feature_rows if row.get(name) is not None]
        if not values:
            continue
        edges = decile_edges(values)
        features[name] = {"edges": edges, "shares": _shares(values, edges), "n": len(values)}
    prediction = {
        "edges": PREDICTION_EDGES,
        "shares": _shares([float(p) for p in predictions], PREDICTION_EDGES),
        "n": len(predictions),
        "mean": sum(predictions) / len(predictions) if predictions else None,
    }
    return {"features": features, "prediction": prediction}


def compute(
    reference: dict, feature_rows: list[dict], predictions: list[float]
) -> tuple[list[dict], float | None]:
    """PSI per feature and for the predictions, against the stored reference."""
    out: list[dict] = []
    for name, spec in (reference.get("features") or {}).items():
        current = [float(row[name]) for row in feature_rows if row.get(name) is not None]
        if not current:
            out.append({"feature": name, "psi": None, "reason": "no current values"})
            continue
        out.append(
            {
                "feature": name,
                "psi": round(
                    _psi_from_shares(spec["shares"], _shares(current, spec["edges"])), 6
                ),
                "reference_n": spec.get("n"),
                "current_n": len(current),
                "current_mean": round(sum(current) / len(current), 6),
            }
        )
    prediction_spec = reference.get("prediction") or {}
    prediction_psi = None
    if prediction_spec and predictions:
        prediction_psi = round(
            _psi_from_shares(
                prediction_spec["shares"], _shares([float(p) for p in predictions], prediction_spec["edges"])
            ),
            6,
        )
    return out, prediction_psi


def _psi_from_shares(reference_shares: list[float], current_shares: list[float]) -> float:
    total = 0.0
    for ref_share, cur_share in zip(reference_shares, current_shares):
        r = max(ref_share, EPSILON)
        c = max(cur_share, EPSILON)
        total += (c - r) * math.log(c / r)
    return total
