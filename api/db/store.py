"""The state store handle for the app tier.

One class, :class:`Db`, over the foundation's engine-portable connection:
Postgres in deployment, DuckDB when there is no server. It exists because the
app tier needs three things ``cip.storage.store.Store`` does not give it:

* **explicit transactions**, for the audit append (read the previous hash, then
  insert, without another writer slipping between the two);
* **rows as dicts with native Python types** (``Decimal``, ``date``,
  ``datetime``), so a value can be compared and JSON-encoded without pandas in
  the middle;
* **one place that applies the app-tier DDL**.

Everything above this module talks in SQL strings and dicts. Nothing above it
opens a connection.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator, Sequence

from cip.storage.store import Store, open_store

from ..settings import Settings

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"
SCHEMA_PATH = SQL_DIR / "app_schema.sql"
SCHEMA_POSTGRES_PATH = SQL_DIR / "app_schema_postgres.sql"
#: The CLV read model, applied by ``apply_schema`` right after the app schema.
CLV_SCHEMA_PATH = SQL_DIR / "clv_schema.sql"
CLV_SCHEMA_POSTGRES_PATH = SQL_DIR / "clv_schema_postgres.sql"
#: The scoring side's own state, in its own file: the registry and the drift
#: record belong to the trainer, not to the application schema.
MODEL_SCHEMA_PATH = SQL_DIR / "model_schema.sql"
MODEL_SCHEMA_POSTGRES_PATH = SQL_DIR / "model_schema_postgres.sql"

#: Tables the app tier owns. Used by the test fixtures to reset between tests
#: and by nothing else; a reset in application code would be a bug.
APP_TABLES = (
    "app_user",
    "customer_identity",
    "identity_link",
    "customer_profile",
    "customer_score",
    "customer_recent_activity",
    "segment_definition",
    "segment_membership",
    "segment_daily",
    "cohort_cell",
    "data_freshness",
    "audience_export",
    "audience",
    "audience_member",
    "campaign_simulation",
    "watchlist",
    "watchlist_member",
    "model_version",
    "model_drift",
    "app_job",
    "app_job_event",
    "job_log",
    "app_setting",
    "audit_event",
)


def as_utc(value: Any) -> datetime | None:
    """Normalise a timestamp read back from either engine.

    Postgres returns an aware datetime for a timestamptz column. DuckDB can
    return a naive one that is already UTC. Everything above this line compares
    against ``datetime.now(timezone.utc)``, so the difference has to be settled
    here rather than in five call sites.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    raise TypeError(f"not a timestamp: {value!r}")


def as_date(value: Any) -> date | None:
    if value is None or isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return date.fromisoformat(value[:10])
    raise TypeError(f"not a date: {value!r}")


class Db:
    """A thin, transaction-aware handle on the state store."""

    def __init__(self, store: Store, settings: Settings):
        self.store = store
        self.settings = settings
        self.engine = store.engine
        self._depth = 0
        self._lock = threading.RLock()

    # -- plumbing ----------------------------------------------------------
    @property
    def placeholder(self) -> str:
        return self.store.placeholder

    def _cursor(self):
        return self.store.conn.cursor() if self.engine == "postgres" else self.store.conn

    def _run(self, cursor, sql: str, params: Sequence | None) -> None:
        """Execute with parameters only when there are some.

        psycopg parses placeholders as soon as a parameter sequence is passed,
        even an empty one, and a PL/pgSQL body legitimately contains a bare
        ``%`` (``RAISE EXCEPTION '... % ...'``). Sending no parameters at all
        keeps DDL and DDL-adjacent SQL out of the parser's way.
        """
        if params:
            cursor.execute(sql, list(params))
        else:
            cursor.execute(sql)

    def query(self, sql: str, params: Sequence | None = None) -> list[dict]:
        cursor = self._cursor()
        self._run(cursor, sql, params)
        columns = [description[0] for description in cursor.description or ()]
        rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
        # psycopg opens an implicit transaction for a bare SELECT and leaves it
        # open. Left open, the *next* ``tx()`` becomes a savepoint inside it and
        # its write is never committed, so a worker's claim silently rolled back
        # when the connection closed and a second worker ran the same job. A
        # read is finished when it has been read: end it here.
        if self.engine == "postgres" and self._depth == 0:
            self.store.conn.commit()
        return rows

    def one(self, sql: str, params: Sequence | None = None) -> dict | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def scalar(self, sql: str, params: Sequence | None = None) -> Any:
        row = self.one(sql, params)
        if row is None:
            return None
        return next(iter(row.values()))

    def execute(self, sql: str, params: Sequence | None = None) -> None:
        cursor = self._cursor()
        self._run(cursor, sql, params)
        if self.engine == "postgres" and self._depth == 0:
            self.store.conn.commit()

    def executemany(self, sql: str, rows: Sequence[Sequence]) -> int:
        """One prepared statement, many parameter tuples.

        Both engines have a real path for this (psycopg's executemany, DuckDB's
        prepared execution). It is used for the read-model writes, where a
        row-at-a-time loop over 12,000 score rows is a visible cost.
        """
        payload = [list(row) for row in rows]
        if not payload:
            return 0
        cursor = self._cursor()
        cursor.executemany(sql, payload)
        if self.engine == "postgres" and self._depth == 0:
            self.store.conn.commit()
        return len(payload)

    def execute_rowcount(self, sql: str, params: Sequence | None = None) -> int:
        cursor = self._cursor()
        self._run(cursor, sql, params)
        count = cursor.rowcount
        if self.engine == "postgres" and self._depth == 0:
            self.store.conn.commit()
        return count

    @contextmanager
    def tx(self) -> Iterator["Db"]:
        """One transaction, on either engine.

        Postgres gets psycopg's transaction block, which nests as a savepoint.
        DuckDB gets an explicit BEGIN/COMMIT, and the in-process lock, because
        a single-writer file database has no other way to serialise two threads
        that both read-then-write.
        """
        if self.engine == "postgres":
            with self.store.conn.transaction():
                self._depth += 1
                try:
                    yield self
                finally:
                    self._depth -= 1
            return
        with self._lock:
            self.store.conn.execute("BEGIN TRANSACTION")
            self._depth += 1
            try:
                yield self
            except BaseException:
                self.store.conn.execute("ROLLBACK")
                raise
            else:
                self.store.conn.execute("COMMIT")
            finally:
                self._depth -= 1

    def advisory_lock(self, key: int) -> None:
        """Serialise the audit append across processes, on Postgres only."""
        if self.engine == "postgres":
            self.store.conn.execute("SELECT pg_advisory_xact_lock(%s)", [key])

    def close(self) -> None:
        self.store.close()

    # -- DDL ---------------------------------------------------------------
    def apply_schema(self) -> None:
        for statement in split_sql(SCHEMA_PATH.read_text(encoding="utf-8")):
            self.execute(statement)
        for statement in split_sql(MODEL_SCHEMA_PATH.read_text(encoding="utf-8")):
            self.execute(statement)
        if self.engine == "postgres":
            for path in (SCHEMA_POSTGRES_PATH, MODEL_SCHEMA_POSTGRES_PATH):
                for statement in split_sql(path.read_text(encoding="utf-8")):
                    self.execute(statement)
        # The CLV read model ships in its own script so two workstreams can add
        # tables without editing the same file. Applied here, after the app
        # schema, so the request path always has it.
        for path in (CLV_SCHEMA_PATH, CLV_SCHEMA_POSTGRES_PATH):
            if path.exists():
                for statement in split_sql(path.read_text(encoding="utf-8")):
                    self.execute(statement)

    def truncate_app_tables(self) -> None:
        """Test and local-reset helper. Not reachable from the API."""
        for table in APP_TABLES:
            self.execute(f"DELETE FROM {table}")


def split_sql(sql: str) -> list[str]:
    """Split a script on semicolons, outside comments, strings and dollar quotes.

    The foundation's splitter cuts on every semicolon that is not in a ``--``
    comment, which is enough for plain DDL and not enough for a PL/pgSQL
    function body: the trigger definitions here end a statement inside
    ``$fn$ ... $fn$``, and a naive split hands Postgres half a function. This
    one tracks single quotes and dollar-quoted blocks as well.
    """
    statements: list[str] = []
    buffer: list[str] = []
    index = 0
    length = len(sql)
    dollar_tag: str | None = None
    in_single = False
    while index < length:
        char = sql[index]
        if dollar_tag is not None:
            if sql.startswith(dollar_tag, index):
                buffer.append(dollar_tag)
                index += len(dollar_tag)
                dollar_tag = None
                continue
            buffer.append(char)
            index += 1
            continue
        if in_single:
            buffer.append(char)
            if char == "'":
                in_single = False
            index += 1
            continue
        if char == "-" and sql.startswith("--", index):
            end = sql.find("\n", index)
            if end == -1:
                break
            index = end + 1
            buffer.append("\n")
            continue
        if char == "'":
            in_single = True
            buffer.append(char)
            index += 1
            continue
        if char == "$":
            closing = sql.find("$", index + 1)
            tag = sql[index : closing + 1] if closing != -1 else ""
            if closing != -1 and (tag == "$$" or tag[1:-1].replace("_", "").isalnum()):
                dollar_tag = tag
                buffer.append(tag)
                index = closing + 1
                continue
        if char == ";":
            statement = "".join(buffer).strip()
            if statement:
                statements.append(statement)
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def connect(settings: Settings) -> Db:
    """Open the state store and make sure the app-tier schema is there."""
    store = open_store(settings.paths(), url=settings.database_url)
    db = Db(store, settings)
    db.apply_schema()
    return db


def jsonable(value: Any) -> Any:
    """A value the JSON encoder accepts, for payload and result columns."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value
