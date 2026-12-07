"""Segment to recommended next action.

Rules, not a model, and labelled as such. The plan's fifth hard part is what CLV
is allowed to mean; the same discipline applies here: an action a marketer is
going to spend money on should be explainable in one sentence, and a rule is
explainable in one sentence.

The recommendation is a pure function of the segment, the score basis and the
profile. It never reads the fact table and never estimates a return.
"""

from __future__ import annotations

from typing import Any

#: segment -> (action, rationale, priority). Priority 1 is most urgent.
SEGMENT_ACTIONS: dict[str, tuple[str, list[str], int]] = {
    "champions": (
        "protect_and_expand",
        [
            "recent, frequent and high value",
            "reward loyalty before a competitor does; no discount needed",
        ],
        3,
    ),
    "cannot_lose": (
        "senior_outreach",
        [
            "high historical value but not recent",
            "worth a personal contact rather than a campaign",
        ],
        1,
    ),
    "at_risk": (
        "win_back",
        [
            "used to buy often and has stopped",
            "win-back offer with a capped discount, measured against a control group",
        ],
        1,
    ),
    "at_risk_low_value": (
        "low_cost_reactivation",
        [
            "lapsing and low value",
            "email only; the margin does not support a discount",
        ],
        4,
    ),
    "loyal": (
        "grow_basket",
        [
            "recent and frequent, mid value",
            "cross-sell the adjacent range rather than discounting",
        ],
        3,
    ),
    "potential_loyalist": (
        "nurture",
        [
            "recent, few orders, decent value",
            "second-purchase nudge is the highest-leverage contact",
        ],
        2,
    ),
    "new": (
        "welcome_series",
        [
            "one recent order",
            "the second order is the one that predicts retention",
        ],
        2,
    ),
    "promising": (
        "second_order_nudge",
        ["recent with some frequency but low value", "encourage a repeat at full price"],
        3,
    ),
    "need_attention": (
        "check_in",
        [
            "mid recency and value, no clear pattern",
            "a light touch; do not spend budget here first",
        ],
        4,
    ),
    "hibernating": (
        "suppress_or_cheapest_channel",
        [
            "not recent and low value",
            "suppress from paid channels; keep on the cheapest one",
        ],
        5,
    ),
}

DEFAULT_ACTION = (
    "no_action_yet",
    ["no segment membership yet, so there is nothing to act on"],
    0,
)


def recommend(
    *,
    segment: str | None,
    scores: list[dict[str, Any]],
    profile: dict[str, Any] | None,
    stale: bool,
    basis: dict[str, Any],
) -> dict[str, Any]:
    action, rationale, priority = SEGMENT_ACTIONS.get(segment or "", DEFAULT_ACTION)
    rationale = list(rationale)
    if profile and profile.get("frequency_orders") == 0:
        rationale.append("no completed orders on record")
    if stale:
        rationale.append(
            "the score snapshot is past its service level, so this is the rule-based "
            "segment rather than a current model output"
        )
    return {
        "action": action,
        "segment": segment,
        "rationale": rationale,
        "priority": priority,
        "is_estimate": False,
        "basis": {
            "source": "rule_fallback" if stale else "rule",
            "segment": segment,
            "as_of": basis.get("as_of"),
            "model_version": basis.get("model_version"),
            "feature_set_version": basis.get("feature_set_version"),
            "run_id": basis.get("run_id"),
            "stale": stale,
            "metrics_used": sorted({row["metric"] for row in scores}),
        },
    }
