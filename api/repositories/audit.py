"""The audit log: append-only, hash-chained, queryable by an admin.

Two properties, and both are tested:

* **Append-only.** On Postgres a trigger refuses UPDATE, DELETE and TRUNCATE.
  On DuckDB there is no trigger, so every row carries ``prev_hash`` and
  ``row_hash``: editing or removing a row breaks verification for that row and
  every row after it. The chain is what makes the file-backed path's audit log
  worth keeping, not a comment saying "please do not update".
* **Complete for customer-level reads.** The repositories call an
  :class:`AuditSink` before returning data, and refusals are recorded too: who
  tried to look at what and was told no is the more interesting half of a
  privacy log.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Protocol

from ..db.store import Db, as_utc

GENESIS = "0" * 64

#: Fields that go into the hash, in a fixed order. Anything added here changes
#: every future row's hash, so it is a deliberate act rather than a convenience.
HASH_FIELDS = (
    "seq",
    "event_id",
    "ts",
    "actor_id",
    "actor_role",
    "action",
    "resource_type",
    "resource_id",
    "as_of",
    "outcome",
    "reason",
    "request_id",
    "client_ip",
    "detail",
)


class AuditSink(Protocol):
    """What a repository needs in order to record a read."""

    def record(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        outcome: str = "allowed",
        reason: str | None = None,
        as_of: date | None = None,
        detail: dict | None = None,
    ) -> None: ...


def _canonical(row: dict) -> str:
    """The exact bytes the hash covers.

    Timestamps are normalised to UTC before they are hashed. A database hands a
    ``timestamptz`` back in the session's timezone, so hashing the local
    rendering would make every row look altered the moment the server's zone
    differs from the writer's, and an alarm that cries wolf is worse than none.
    """
    payload = {}
    for name in HASH_FIELDS:
        value = row.get(name)
        if isinstance(value, datetime):
            if value.tzinfo is not None:
                value = value.astimezone(timezone.utc)
            value = value.isoformat()
        elif isinstance(value, date):
            value = value.isoformat()
        elif value is not None:
            value = str(value)
        payload[name] = value
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def row_hash(prev_hash: str, row: dict) -> str:
    return hashlib.sha256((prev_hash + "\x1f" + _canonical(row)).encode("utf-8")).hexdigest()


@dataclass
class DbAuditLog:
    """The durable sink. One row per read, one transaction per row."""

    db: Db
    actor_id: str
    actor_role: str
    request_id: str | None = None
    client_ip: str | None = None
    clock: object = None
    #: Serialises the read-then-insert on Postgres across processes. The value
    #: is arbitrary and only has to be unique within this database.
    lock_key: int = 0x5A17

    def _now(self) -> datetime:
        return self.clock() if callable(self.clock) else datetime.now(timezone.utc)

    def record(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        outcome: str = "allowed",
        reason: str | None = None,
        as_of: date | None = None,
        detail: dict | None = None,
    ) -> dict:
        row = {
            "event_id": uuid.uuid4().hex,
            "ts": self._now(),
            "actor_id": self.actor_id,
            "actor_role": self.actor_role,
            "action": action,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "as_of": as_of,
            "outcome": outcome,
            "reason": reason,
            "request_id": self.request_id,
            "client_ip": self.client_ip,
            "detail": json.dumps(detail, default=str) if detail else None,
        }
        with self.db.tx():
            self.db.advisory_lock(self.lock_key)
            previous = self.db.scalar(
                "SELECT row_hash FROM audit_event ORDER BY seq DESC LIMIT 1"
            ) or GENESIS
            seq = int(self.db.scalar("SELECT nextval('audit_event_seq')"))
            row["seq"] = seq
            row["prev_hash"] = previous
            row["row_hash"] = row_hash(previous, row)
            self.db.execute(
                "INSERT INTO audit_event (seq, event_id, ts, actor_id, actor_role, action, "
                "resource_type, resource_id, as_of, outcome, reason, request_id, client_ip, "
                "detail, prev_hash, row_hash) VALUES ("
                + ", ".join([self.db.placeholder] * 16)
                + ")",
                [
                    row["seq"],
                    row["event_id"],
                    row["ts"],
                    row["actor_id"],
                    row["actor_role"],
                    row["action"],
                    row["resource_type"],
                    row["resource_id"],
                    row["as_of"],
                    row["outcome"],
                    row["reason"],
                    row["request_id"],
                    row["client_ip"],
                    row["detail"],
                    row["prev_hash"],
                    row["row_hash"],
                ],
            )
        return row


@dataclass
class RecordingAudit:
    """A sink that keeps events in memory. Used by tests and by dry runs."""

    events: list[dict] = field(default_factory=list)

    def record(self, **kwargs) -> None:
        self.events.append(kwargs)


def query_events(
    db: Db,
    *,
    actor_id: str | None = None,
    resource_type: str | None = None,
    resource_id: str | None = None,
    action: str | None = None,
    outcome: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: int = 100,
) -> list[dict]:
    clauses: list[str] = []
    params: list = []
    for column, value in (
        ("actor_id", actor_id),
        ("resource_type", resource_type),
        ("resource_id", resource_id),
        ("action", action),
        ("outcome", outcome),
    ):
        if value is not None:
            clauses.append(f"{column} = {db.placeholder}")
            params.append(value)
    if since is not None:
        clauses.append(f"ts >= {db.placeholder}")
        params.append(since)
    if until is not None:
        clauses.append(f"ts <= {db.placeholder}")
        params.append(until)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(int(limit))
    rows = db.query(
        "SELECT seq, event_id, ts, actor_id, actor_role, action, resource_type, "
        "resource_id, as_of, outcome, reason, request_id, client_ip, detail, prev_hash, "
        "row_hash FROM audit_event"
        + where
        + f" ORDER BY seq DESC LIMIT {db.placeholder}",
        params,
    )
    for row in rows:
        row["ts"] = as_utc(row["ts"])
    return rows


def verify_chain(db: Db) -> dict:
    """Recompute the chain. The first bad row is the answer, not a count."""
    rows = db.query(
        "SELECT seq, event_id, ts, actor_id, actor_role, action, resource_type, "
        "resource_id, as_of, outcome, reason, request_id, client_ip, detail, prev_hash, "
        "row_hash FROM audit_event ORDER BY seq"
    )
    previous = GENESIS
    for row in rows:
        row["ts"] = as_utc(row["ts"])
        if row["prev_hash"] != previous:
            return {
                "ok": False,
                "checked": len(rows),
                "first_bad_seq": row["seq"],
                "reason": "prev_hash does not match the previous row",
            }
        expected = row_hash(previous, row)
        if expected != row["row_hash"]:
            return {
                "ok": False,
                "checked": len(rows),
                "first_bad_seq": row["seq"],
                "reason": "row_hash does not match the row contents",
            }
        previous = row["row_hash"]
    return {"ok": True, "checked": len(rows), "head": previous}
