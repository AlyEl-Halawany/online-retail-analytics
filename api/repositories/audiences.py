"""Saved audiences: a rule, its evaluation at an anchor run, and the drift.

The distinction this module exists to keep: an audience is **a rule**, and its
member list is **that rule's evaluation at one run**. Storing the members at the
anchor is not redundancy. ``customer_profile`` is replaced wholesale on every
rescore, so the selection the rule made on the 9th cannot be recomputed from
today's tables; the only honest way to say "this campaign was built for these
people" is to have written them down.

That is also what makes drift meaningful. Drift is the difference between two
evaluations of the same rule at two times, so it is a number of **customers**,
not a difference of money. Two evaluations can move in opposite directions on
revenue while the headcount barely changes, and a money diff would hide that.

Scope applies here as everywhere: a segment-scoped manager may only define and
read audiences inside their segments. A rule that names a segment outside their
scope is refused rather than silently narrowed, because a quietly narrowed
audience is a campaign sent to the wrong people with the right label on it.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from auth.roles import Action, Scope, ScopeViolation

from ..db.store import Db, as_date, as_utc
from . import Conflict, NotFound
from . import ops
from .audit import AuditSink
from .customers import surrogate_id

#: A rule is a conjunction of predicates over the precomputed read models.
#: Anything not in this set is refused: an audience definition is a contract
#: with the frontend and with a campaign, and an unknown key is a typo that
#: would otherwise widen the audience silently.
RULE_KEYS = frozenset(
    {
        "segments",
        "min_monetary_net",
        "max_monetary_net",
        "max_recency_days",
        "min_rfm_score",
        "max_rfm_score",
        "countries",
    }
)

RULE_VERSION_NAMESPACE = "audience-rule-1"

STATE_PINNED = "pinned"
STATE_EDITABLE = "editable"
STATES = (STATE_PINNED, STATE_EDITABLE)

#: The most members an audience may hold. Above this a rule is a scan wearing a
#: name, and an export of it is a mistake rather than a campaign.
MAX_MEMBERS = 50_000


# ---------------------------------------------------------------------------
# The rule
# ---------------------------------------------------------------------------


def normalise_rule(raw: dict | None) -> dict:
    """Validate and canonicalise a rule. Unknown keys are refused, not ignored."""
    if not isinstance(raw, dict):
        raise ValueError("a rule must be an object")
    unknown = set(raw) - RULE_KEYS
    if unknown:
        raise ValueError(f"unknown rule field(s): {', '.join(sorted(unknown))}")
    rule: dict = {}
    segments = raw.get("segments")
    if segments is not None:
        if not isinstance(segments, list) or not all(isinstance(s, str) for s in segments):
            raise ValueError("segments must be a list of segment names")
        rule["segments"] = sorted({s.strip() for s in segments if s.strip()})
    for key in ("min_monetary_net", "max_monetary_net"):
        if raw.get(key) is not None:
            try:
                rule[key] = str(Decimal(str(raw[key])).quantize(Decimal("0.0001")))
            except Exception as exc:
                raise ValueError(f"{key} must be a decimal amount") from exc
    for key in ("max_recency_days", "min_rfm_score", "max_rfm_score"):
        if raw.get(key) is not None:
            try:
                rule[key] = int(raw[key])
            except Exception as exc:
                raise ValueError(f"{key} must be an integer") from exc
    countries = raw.get("countries")
    if countries is not None:
        if not isinstance(countries, list) or not all(isinstance(c, str) for c in countries):
            raise ValueError("countries must be a list of country names")
        rule["countries"] = sorted({c.strip() for c in countries if c.strip()})
    if not rule:
        raise ValueError(
            "a rule needs at least one condition; an empty rule is the whole customer base"
        )
    if (
        rule.get("min_monetary_net") is not None
        and rule.get("max_monetary_net") is not None
        and Decimal(rule["min_monetary_net"]) > Decimal(rule["max_monetary_net"])
    ):
        raise ValueError("min_monetary_net is above max_monetary_net")
    return rule


def rule_text(rule: dict) -> str:
    """The rule in words, generated from the rule itself.

    Generated rather than stored by the author, so the sentence on the screen
    cannot drift from the predicate the evaluation runs.
    """
    parts: list[str] = []
    if rule.get("segments"):
        parts.append("segment is " + " or ".join(rule["segments"]))
    if rule.get("min_monetary_net") is not None:
        parts.append(f"net revenue at least {rule['min_monetary_net']}")
    if rule.get("max_monetary_net") is not None:
        parts.append(f"net revenue at most {rule['max_monetary_net']}")
    if rule.get("max_recency_days") is not None:
        parts.append(f"ordered within {rule['max_recency_days']} days")
    if rule.get("min_rfm_score") is not None:
        parts.append(f"RFM score at least {rule['min_rfm_score']}")
    if rule.get("max_rfm_score") is not None:
        parts.append(f"RFM score at most {rule['max_rfm_score']}")
    if rule.get("countries"):
        parts.append("country is " + " or ".join(rule["countries"]))
    return " and ".join(parts)


def rule_version(rule: dict, *, segment_version: str | None, feature_set_version: str | None) -> str:
    """A fingerprint of the rule and the versions it was evaluated under.

    Two audiences with the same version were selected by the same predicate
    against the same definitions, which is what lets a campaign say what it was
    built on rather than when.
    """
    payload = json.dumps(
        {
            "namespace": RULE_VERSION_NAMESPACE,
            "rule": rule,
            "segment_version": segment_version,
            "feature_set_version": feature_set_version,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def _current_versions(db: Db) -> tuple[date | None, str | None, str | None]:
    as_of = as_date(db.scalar("SELECT max(as_of) FROM segment_daily"))
    segment_version = None
    feature_set_version = None
    if as_of is not None:
        segment_version = db.scalar(
            "SELECT max(segment_version) FROM segment_daily WHERE as_of = " + db.placeholder,
            [as_of],
        )
    feature_set_version = db.scalar(
        "SELECT max(feature_set_version) FROM customer_profile"
    )
    return as_of, segment_version, feature_set_version


def evaluate(
    db: Db,
    rule: dict,
    *,
    as_of: date | None = None,
    segment_version: str | None = None,
) -> list[dict]:
    """Run the rule over the precomputed read models.

    No fact table is touched: this reads ``segment_membership`` and
    ``customer_profile`` and joins the latest ``rfm_score`` per customer. It is
    cheap enough to run on a request, and it is the same query for the anchor
    evaluation and for today's, which is the property drift depends on.
    """
    as_of = as_of or _current_versions(db)[0]
    if as_of is None:
        return []
    if segment_version is None:
        segment_version = db.scalar(
            "SELECT max(segment_version) FROM segment_membership WHERE as_of = "
            + db.placeholder,
            [as_of],
        )
    if segment_version is None:
        return []
    rows = db.query(
        "SELECT m.customer_id, m.segment, p.monetary_net, p.recency_days, p.country, "
        "(SELECT s.value FROM customer_score s WHERE s.customer_id = m.customer_id "
        " AND s.metric = 'rfm_score' ORDER BY s.as_of DESC LIMIT 1) AS rfm_score "
        "FROM segment_membership m LEFT JOIN customer_profile p "
        "ON p.customer_id = m.customer_id "
        "WHERE m.as_of = " + db.placeholder
        + " AND m.segment_version = " + db.placeholder
        + " AND m.is_current = " + db.placeholder
        + " ORDER BY m.customer_id",
        [as_of, segment_version, True],
    )
    wanted = set(rule.get("segments") or [])
    countries = set(rule.get("countries") or [])
    min_monetary = (
        Decimal(rule["min_monetary_net"]) if rule.get("min_monetary_net") is not None else None
    )
    max_monetary = (
        Decimal(rule["max_monetary_net"]) if rule.get("max_monetary_net") is not None else None
    )
    max_recency = rule.get("max_recency_days")
    min_rfm = rule.get("min_rfm_score")
    max_rfm = rule.get("max_rfm_score")

    selected = []
    for row in rows:
        if wanted and row["segment"] not in wanted:
            continue
        if min_monetary is not None and (
            row["monetary_net"] is None or Decimal(str(row["monetary_net"])) < min_monetary
        ):
            continue
        if max_monetary is not None and (
            row["monetary_net"] is None or Decimal(str(row["monetary_net"])) > max_monetary
        ):
            continue
        if max_recency is not None and (
            row["recency_days"] is None or int(row["recency_days"]) > int(max_recency)
        ):
            continue
        if min_rfm is not None and (row["rfm_score"] is None or float(row["rfm_score"]) < min_rfm):
            continue
        if max_rfm is not None and (row["rfm_score"] is None or float(row["rfm_score"]) > max_rfm):
            continue
        if countries and row["country"] not in countries:
            continue
        selected.append(
            {
                "customer_id": row["customer_id"],
                "segment": row["segment"],
                "monetary_net": None
                if row["monetary_net"] is None
                else Decimal(str(row["monetary_net"])),
            }
        )
    return selected


def _sum_money(rows: list[dict]) -> Decimal:
    total = Decimal("0")
    for row in rows:
        if row["monetary_net"] is not None:
            total += Decimal(str(row["monetary_net"]))
    return total


# ---------------------------------------------------------------------------
# Reads and writes
# ---------------------------------------------------------------------------


def _row(row: dict | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    out["rule"] = json.loads(out["rule"])
    for key in ("anchor_as_of",):
        out[key] = as_date(out.get(key))
    for key in ("created_at", "updated_at"):
        out[key] = as_utc(out.get(key))
    for key in ("revenue_at_anchor",):
        out[key] = None if out.get(key) is None else str(Decimal(str(out[key])))
    out["size_at_anchor"] = int(out["size_at_anchor"])
    return out


def get(db: Db, audience_id: str) -> dict:
    row = _row(db.one("SELECT * FROM audience WHERE audience_id = " + db.placeholder, [audience_id]))
    if row is None:
        raise NotFound("audience", audience_id)
    return row


def _check_scope(scope: Scope, rule: dict) -> None:
    scope.require_customer_level("a saved audience")
    for segment in rule.get("segments") or []:
        scope.require_segment(segment)


def create(
    db: Db,
    *,
    name: str,
    rule: dict,
    state: str,
    scope: Scope,
    audit: AuditSink,
    created_by: str,
    now: datetime | None = None,
) -> dict:
    clock = now or datetime.now(timezone.utc)
    _check_scope(scope, rule)
    as_of, segment_version, feature_set_version = _current_versions(db)
    if as_of is None:
        raise Conflict("nothing has been scored yet; an audience needs a run to anchor to")
    members = evaluate(db, rule, as_of=as_of, segment_version=segment_version)
    if len(members) > MAX_MEMBERS:
        raise ValueError(
            f"this rule selects {len(members):,} customers, above the {MAX_MEMBERS:,} "
            "limit for a saved audience"
        )
    anchor_run = db.scalar(
        "SELECT run_id FROM segment_daily WHERE as_of = " + db.placeholder
        + " ORDER BY computed_at DESC LIMIT 1",
        [as_of],
    )
    audience_id = f"aud-{uuid.uuid4().hex[:16]}"
    version = rule_version(
        rule, segment_version=segment_version, feature_set_version=feature_set_version
    )
    db.execute(
        "INSERT INTO audience (audience_id, name, rule, rule_text, rule_version, "
        "anchor_run_id, anchor_as_of, anchor_segment_version, size_at_anchor, "
        "revenue_at_anchor, state, created_by, created_at, updated_at) VALUES ("
        + ", ".join([db.placeholder] * 14)
        + ")",
        [
            audience_id,
            name,
            json.dumps(rule, sort_keys=True, separators=(",", ":")),
            rule_text(rule),
            version,
            anchor_run or "unknown",
            as_of,
            segment_version,
            len(members),
            _sum_money(members),
            state,
            created_by,
            clock,
            clock,
        ],
    )
    if members:
        db.executemany(
            "INSERT INTO audience_member (audience_id, customer_id, segment, monetary_net, "
            "added_at) VALUES (" + ", ".join([db.placeholder] * 5) + ")",
            [
                (audience_id, row["customer_id"], row["segment"], row["monetary_net"], clock)
                for row in members
            ],
        )
    audit.record(
        action=Action.AUDIENCE_WRITE.value,
        resource_type="audience",
        resource_id=audience_id,
        outcome="created",
        as_of=as_of,
        detail={
            "name": name,
            "state": state,
            "rule_version": version,
            "size_at_anchor": len(members),
            "anchor_run_id": anchor_run,
        },
    )
    return get(db, audience_id)


def list_audiences(db: Db, *, limit: int = 50) -> list[dict]:
    rows = db.query(
        "SELECT * FROM audience ORDER BY created_at DESC LIMIT " + db.placeholder, [int(limit)]
    )
    return [_row(row) for row in rows]


def _anchor_members(db: Db, audience_id: str) -> list[dict]:
    rows = db.query(
        "SELECT customer_id, segment, monetary_net FROM audience_member WHERE audience_id = "
        + db.placeholder,
        [audience_id],
    )
    for row in rows:
        row["monetary_net"] = (
            None if row["monetary_net"] is None else Decimal(str(row["monetary_net"]))
        )
    return rows


def view(
    db: Db,
    audience: dict,
    *,
    scope: Scope,
    audit: AuditSink | None = None,
    now: datetime | None = None,
) -> dict:
    """The audience with its two evaluations and the drift between them.

    ``size_today`` is a fresh evaluation of the same rule against the current
    read models. ``drift_customers`` is the difference in headcount, and the
    entered/left counts are set differences against the stored anchor members,
    so the number is checked rather than inferred from two totals.
    """
    clock = now or datetime.now(timezone.utc)
    as_of, segment_version, feature_set_version = _current_versions(db)
    today = evaluate(db, audience["rule"], as_of=as_of, segment_version=segment_version)
    anchor = _anchor_members(db, audience["audience_id"])

    in_scope_today = [row for row in today if scope.allows_segments([row["segment"]])]
    anchor_ids = {row["customer_id"] for row in anchor}
    today_ids = {row["customer_id"] for row in in_scope_today}

    basis = ops.basis(
        db, datasets=["customer_profile", "customer_score", "segment_daily"], now=clock
    )
    warnings = list(basis.get("warnings") or [])
    if audience["anchor_as_of"] != as_of:
        warnings.append(
            f"the anchor is {audience['anchor_as_of']} and the current run is {as_of}; "
            "drift spans the runs in between"
        )
    if not anchor:
        warnings.append("this audience has no stored members; drift cannot be split into entered and left")

    return {
        "audience_id": audience["audience_id"],
        "name": audience["name"],
        "rule": audience["rule"],
        "rule_text": audience["rule_text"],
        "rule_version": audience["rule_version"],
        "state": audience["state"],
        "anchor": {
            "run_id": audience["anchor_run_id"],
            "as_of": audience["anchor_as_of"],
            "segment_version": audience["anchor_segment_version"],
            "size": audience["size_at_anchor"],
            "revenue_net": audience["revenue_at_anchor"],
        },
        "today": {
            "as_of": as_of,
            "segment_version": segment_version,
            "size": len(in_scope_today),
            "revenue_net": str(_sum_money(in_scope_today).quantize(Decimal("0.0001"))),
        },
        "drift_customers": len(in_scope_today) - audience["size_at_anchor"],
        "entered": len(today_ids - anchor_ids),
        "left": len(anchor_ids - today_ids),
        "drift_note": (
            "drift is the difference between two evaluations of the same rule, "
            "counted in customers, not in money"
        ),
        "created_by": audience["created_by"],
        "created_at": audience["created_at"],
        "basis": basis,
        "warnings": warnings,
        "feature_set_version": feature_set_version,
    }


def members(
    db: Db,
    audience: dict,
    *,
    scope: Scope,
    audit: AuditSink,
    limit: int = 100,
) -> dict:
    """The stored anchor members, scoped and audited like any customer list."""
    scope.require_customer_level("audience membership")
    rows = db.query(
        "SELECT customer_id, segment, monetary_net, added_at FROM audience_member "
        "WHERE audience_id = " + db.placeholder + " ORDER BY customer_id LIMIT "
        + db.placeholder,
        [audience["audience_id"], int(limit) + 1],
    )
    visible = [row for row in rows if scope.allows_segments([row["segment"]])]
    truncated = len(visible) > limit
    visible = visible[:limit]
    for row in visible:
        row["added_at"] = as_utc(row["added_at"])
        row["monetary_net"] = (
            None if row["monetary_net"] is None else str(Decimal(str(row["monetary_net"])))
        )
    basis = ops.basis(
        db,
        datasets=["customer_profile", "customer_score", "segment_daily"],
        now=datetime.now(timezone.utc),
    )
    audit.record(
        action=Action.AUDIENCE_WRITE.value,
        resource_type="audience",
        resource_id=audience["audience_id"],
        outcome="members_read",
        as_of=audience["anchor_as_of"],
        detail={"rows_returned": len(visible), "truncated": truncated},
    )
    return {
        "audience_id": audience["audience_id"],
        "anchor_as_of": audience["anchor_as_of"],
        "items": visible,
        "count": len(visible),
        "truncated": truncated,
        "source": "stored_anchor_members",
        "basis": basis,
    }
