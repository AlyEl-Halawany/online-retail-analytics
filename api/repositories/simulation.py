"""Campaign simulation: what an offer to an audience is expected to return.

The hard rule here is that this tier does not own a response model. There is no
trained uplift model behind this endpoint and it does not pretend otherwise: the
numbers come from a named, versioned table of planning assumptions, the response
says so in a ``model`` block with ``kind: "assumption"``, and every figure is
reproducible by hand from that block.

Two things follow, and they are the point:

* **A stale basis is refused, not decorated.** If the read models are past their
  service level, the simulation returns ``status: "refused"`` with every number
  null and the reason in ``warnings``. A projection with a footnote is read as a
  projection; a null is read as "ask again tomorrow".
* **Nothing is invented to fill a gap.** No audience revenue, an empty audience,
  an unknown channel: each is a refusal with its own reason, never a zero.

A simulation is stored, because a projection somebody acted on has to be
recoverable with the assumptions and the basis that produced it.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from auth.roles import Action, Scope

from ..db.store import Db, as_utc
from . import NotFound
from . import ops
from .audit import AuditSink
from . import audiences as audiences_repo

#: The version of the assumption table below. Bump it when any number moves:
#: a stored simulation names the version it used, so a change is visible in the
#: record rather than in a diff nobody reads.
ASSUMPTION_VERSION = "planning-assumptions-1"

#: Assumed incremental response per channel, as a share of the audience's net
#: revenue over the campaign window. These are planning assumptions taken from
#: the brief's stated ranges for direct marketing response, not fitted
#: parameters. They are deliberately round: a number with four decimals would
#: imply a precision this table does not have.
CHANNEL_UPLIFT: dict[str, float] = {
    "email": 0.04,
    "sms": 0.02,
    "paid_social": 0.03,
    "direct_mail": 0.06,
    "sales_call": 0.08,
}

#: How the point estimate is bracketed. The interval is a planning range, not a
#: confidence interval from a model: it says "somewhere between a fifth and
#: twice the central case", which is what a planning assumption can honestly
#: support.
LOW_FACTOR = 0.2
HIGH_FACTOR = 2.0

#: The confidence attached to an assumption-based projection. It is low on
#: purpose: the point of the field is to stop a planning number being read as a
#: forecast.
ASSUMPTION_CONFIDENCE = 0.4

#: Offer depth at which the assumption table's uplift is calibrated, and how
#: response scales with depth. Half the response at no discount, half again at
#: double the calibration depth, capped both ways.
CALIBRATION_DISCOUNT_PCT = 10.0


def _offer_multiplier(discount_pct: float) -> float:
    """Response scales with offer depth, linearly around the calibration point."""
    if CALIBRATION_DISCOUNT_PCT <= 0:  # pragma: no cover - constant guard
        return 1.0
    multiplier = 0.5 + (discount_pct / (2 * CALIBRATION_DISCOUNT_PCT))
    return max(0.5, min(1.5, multiplier))


def _round(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.0001")))


def simulate(
    db: Db,
    *,
    audience: dict,
    channel: str,
    offer: dict,
    scope: Scope,
    audit: AuditSink,
    requested_by: str,
    now: datetime | None = None,
) -> dict:
    clock = now or datetime.now(timezone.utc)
    warnings: list[str] = []

    if channel not in CHANNEL_UPLIFT:
        raise ValueError(
            f"unknown channel {channel!r}; known channels are "
            + ", ".join(sorted(CHANNEL_UPLIFT))
        )
    discount_raw = offer.get("discount_pct")
    if discount_raw is None:
        raise ValueError("an offer needs discount_pct")
    try:
        discount_pct = float(discount_raw)
    except Exception as exc:
        raise ValueError("discount_pct must be a number") from exc
    if discount_pct < 0 or discount_pct > 100:
        raise ValueError("discount_pct must be between 0 and 100")

    basis = ops.basis(
        db, datasets=["customer_profile", "customer_score", "segment_daily"], now=clock
    )
    audience_view = audiences_repo.view(db, audience, scope=scope, now=clock)

    def refuse(reason: str, extra: list[str] | None = None) -> dict:
        result = {
            "simulation_id": None,
            "audience_id": audience["audience_id"],
            "channel": channel,
            "offer": offer,
            "status": "refused",
            "expected_incremental_revenue": None,
            "revenue_low": None,
            "revenue_high": None,
            "confidence": None,
            "audience_size": audience_view["today"]["size"],
            "audience_revenue_net": audience_view["today"]["revenue_net"],
            "model": model_block(),
            "basis": basis,
            "warnings": [reason] + (extra or []) + list(basis.get("warnings") or []),
        }
        audit.record(
            action=Action.SIMULATION_RUN.value,
            resource_type="audience",
            resource_id=audience["audience_id"],
            outcome="refused",
            as_of=basis.get("as_of"),
            detail={"channel": channel, "reason": reason},
        )
        return result

    if basis.get("stale"):
        return refuse(
            "the read models this simulation depends on are past their service level; "
            "a projection from stale inputs would be a guess with a decimal point"
        )
    size = audience_view["today"]["size"]
    if size == 0:
        return refuse("the audience currently selects no customers, so there is nothing to project")
    revenue = Decimal(audience_view["today"]["revenue_net"])
    if revenue <= 0:
        return refuse(
            "the audience's net revenue is zero or unknown in the current read models, "
            "so an incremental figure would be invented"
        )

    uplift = CHANNEL_UPLIFT[channel]
    multiplier = _offer_multiplier(discount_pct)
    point = (revenue * Decimal(str(uplift)) * Decimal(str(multiplier))).quantize(
        Decimal("0.0001")
    )
    low = (point * Decimal(str(LOW_FACTOR))).quantize(Decimal("0.0001"))
    high = (point * Decimal(str(HIGH_FACTOR))).quantize(Decimal("0.0001"))

    warnings.extend(audience_view.get("warnings") or [])
    warnings.append(
        "this is a planning projection from a named assumption table, not a fitted "
        "response model; treat the range as the honest part of the answer"
    )

    simulation_id = f"sim-{uuid.uuid4().hex[:16]}"
    db.execute(
        "INSERT INTO campaign_simulation (simulation_id, audience_id, channel, offer, "
        "assumption_version, expected_incremental_revenue, revenue_low, revenue_high, "
        "confidence, status, basis, warnings, requested_by, created_at) VALUES ("
        + ", ".join([db.placeholder] * 14)
        + ")",
        [
            simulation_id,
            audience["audience_id"],
            channel,
            json.dumps(offer, sort_keys=True, separators=(",", ":")),
            ASSUMPTION_VERSION,
            point,
            low,
            high,
            Decimal(str(ASSUMPTION_CONFIDENCE)),
            "ok",
            json.dumps(
                {
                    "as_of": str(basis.get("as_of")),
                    "run_id": basis.get("run_id"),
                    "model_version": basis.get("model_version"),
                    "feature_set_version": basis.get("feature_set_version"),
                },
                sort_keys=True,
            ),
            json.dumps(warnings),
            requested_by,
            clock,
        ],
    )
    audit.record(
        action=Action.SIMULATION_RUN.value,
        resource_type="audience",
        resource_id=audience["audience_id"],
        outcome="ok",
        as_of=basis.get("as_of"),
        detail={
            "simulation_id": simulation_id,
            "channel": channel,
            "discount_pct": discount_pct,
            "expected_incremental_revenue": _round(point),
            "assumption_version": ASSUMPTION_VERSION,
        },
    )
    return {
        "simulation_id": simulation_id,
        "audience_id": audience["audience_id"],
        "channel": channel,
        "offer": offer,
        "status": "ok",
        "expected_incremental_revenue": _round(point),
        "revenue_low": _round(low),
        "revenue_high": _round(high),
        "confidence": ASSUMPTION_CONFIDENCE,
        "audience_size": size,
        "audience_revenue_net": audience_view["today"]["revenue_net"],
        "model": model_block(),
        "basis": basis,
        "warnings": warnings,
        "created_at": clock,
    }


def model_block() -> dict:
    return {
        "name": ASSUMPTION_VERSION,
        "kind": "assumption",
        "channel_uplift": CHANNEL_UPLIFT,
        "low_factor": LOW_FACTOR,
        "high_factor": HIGH_FACTOR,
        "confidence": ASSUMPTION_CONFIDENCE,
        "calibration_discount_pct": CALIBRATION_DISCOUNT_PCT,
        "note": (
            "Expected incremental revenue = audience net revenue x channel uplift x "
            "offer multiplier, where the multiplier is 0.5 + discount_pct / 20, "
            "clamped to [0.5, 1.5]. Replace this table with the model workstream's "
            "response model when one exists; nothing else in the response changes."
        ),
    }


def history(db: Db, audience_id: str, limit: int = 20) -> list[dict]:
    rows = db.query(
        "SELECT simulation_id, channel, offer, assumption_version, "
        "expected_incremental_revenue, revenue_low, revenue_high, confidence, status, "
        "basis, warnings, requested_by, created_at FROM campaign_simulation "
        "WHERE audience_id = " + db.placeholder + " ORDER BY created_at DESC LIMIT "
        + db.placeholder,
        [audience_id, int(limit)],
    )
    out = []
    for row in rows:
        entry = dict(row)
        entry["offer"] = json.loads(entry["offer"])
        entry["basis"] = json.loads(entry["basis"])
        entry["warnings"] = json.loads(entry["warnings"]) if entry["warnings"] else []
        entry["created_at"] = as_utc(entry["created_at"])
        for key in ("expected_incremental_revenue", "revenue_low", "revenue_high"):
            entry[key] = None if entry[key] is None else _round(Decimal(str(entry[key])))
        entry["confidence"] = (
            None if entry["confidence"] is None else float(entry["confidence"])
        )
        out.append(entry)
    return out


def get_simulation(db: Db, simulation_id: str) -> dict:
    row = db.one(
        "SELECT simulation_id, audience_id, channel, offer, assumption_version, "
        "expected_incremental_revenue, revenue_low, revenue_high, confidence, status, "
        "basis, warnings, requested_by, created_at FROM campaign_simulation "
        "WHERE simulation_id = " + db.placeholder,
        [simulation_id],
    )
    if row is None:
        raise NotFound("simulation", simulation_id)
    entry = dict(row)
    entry["offer"] = json.loads(entry["offer"])
    entry["basis"] = json.loads(entry["basis"])
    entry["warnings"] = json.loads(entry["warnings"]) if entry["warnings"] else []
    entry["created_at"] = as_utc(entry["created_at"])
    for key in ("expected_incremental_revenue", "revenue_low", "revenue_high"):
        entry[key] = None if entry[key] is None else _round(Decimal(str(entry[key])))
    entry["confidence"] = None if entry["confidence"] is None else float(entry["confidence"])
    return entry
