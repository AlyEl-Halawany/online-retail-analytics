"""One state store, two engines.

Deployment uses Postgres. A clone with no Docker uses DuckDB, so the pipeline,
the quality suite, the feature snapshots and the incremental-equals-full test
all run without a server. The two share this module, one schema file and one
set of queries, which is the only way the file-backed path can be trusted to
prove anything about the Postgres path.

The engine is chosen by ``DATABASE_URL``: set, Postgres; unset, DuckDB.
"""

from __future__ import annotations

import json
import uuid
from decimal import Decimal
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import pandas as pd

from ..config import Paths, database_url

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Store:
    """A thin, engine-neutral handle on the state database."""

    conn: Any
    engine: str

    # -- plumbing ----------------------------------------------------------
    @property
    def placeholder(self) -> str:
        return "%s" if self.engine == "postgres" else "?"

    def execute(self, sql: str, params: Sequence | None = None) -> None:
        cursor = self.conn.cursor() if self.engine == "postgres" else self.conn
        cursor.execute(sql, list(params) if params else [])
        if self.engine == "duckdb":
            pass
        else:
            self.conn.commit()

    def query_df(self, sql: str, params: Sequence | None = None) -> pd.DataFrame:
        if self.engine == "duckdb":
            return self.conn.execute(sql, list(params) if params else []).fetch_df()
        cursor = self.conn.cursor()
        cursor.execute(sql, list(params) if params else [])
        columns = [c.name for c in cursor.description]
        return pd.DataFrame(cursor.fetchall(), columns=columns)

    def scalar(self, sql: str, params: Sequence | None = None):
        frame = self.query_df(sql, params)
        if frame.empty:
            return None
        return frame.iloc[0, 0]

    def insert_df(
        self,
        table: str,
        frame: pd.DataFrame,
        columns: Sequence[str],
        *,
        on_conflict: str | None = None,
    ) -> int:
        if frame.empty:
            return 0
        column_sql = ", ".join(columns)
        placeholders = ", ".join([self.placeholder] * len(columns))
        sql = f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})"
        if on_conflict:
            sql += f" ON CONFLICT {on_conflict}"
        payload = frame[list(columns)].copy()
        # Every missing-value sentinel becomes None here, once, for both engines
        # and for every dtype including the nullable integer ones.
        payload = payload.astype(object).where(pd.notna(payload), None)
        for column in payload.columns:
            # A Series.map re-infers the dtype, so a None comes back as NaT or
            # NaN and the Postgres driver sends it as a value instead of NULL:
            # NaT lands in a date column as year 48113. Keep the column
            # object-typed so the None survives all the way to the driver.
            payload[column] = pd.Series(
                [_coerce(value) for value in payload[column]],
                index=payload.index,
                dtype=object,
            )
        if self.engine == "duckdb":
            # Registering the frame and selecting from it is one pass; an
            # executemany over a few hundred thousand rows is not. Arrow types
            # are pinned for money, because letting DuckDB infer a decimal
            # width from the first batch picks one too narrow for a later one.
            self.conn.register("_bulk", _arrow_table(payload))
            try:
                self.conn.execute(
                    f"INSERT INTO {table} ({column_sql}) SELECT {column_sql} FROM _bulk"
                    + (f" ON CONFLICT {on_conflict}" if on_conflict else "")
                )
            finally:
                self.conn.unregister("_bulk")
            return len(payload)
        cursor = self.conn.cursor()
        rows = [tuple(row) for row in payload.itertuples(index=False, name=None)]
        cursor.executemany(sql, rows)
        self.conn.commit()
        return len(rows)

    def copy_df(self, table: str, frame: pd.DataFrame, columns: Sequence[str]) -> int:
        """Bulk load through the engine's own bulk path.

        Postgres gets COPY; DuckDB gets a registered Arrow table. Both are one
        pass; a row-at-a-time insert over a million rows is minutes.
        """
        if frame.empty:
            return 0
        if self.engine == "duckdb":
            return self.insert_df(table, frame, columns)
        import io

        buffer = io.StringIO()
        frame[list(columns)].to_csv(buffer, index=False, header=False, na_rep="")
        buffer.seek(0)
        with self.conn.cursor() as cursor:
            with cursor.copy(
                f"COPY {table} ({', '.join(columns)}) FROM STDIN WITH (FORMAT csv, NULL '')"
            ) as copy:
                copy.write(buffer.read())
        self.conn.commit()
        return len(frame)

    def close(self) -> None:
        self.conn.close()


def _arrow_table(frame: pd.DataFrame):
    import pyarrow as pa

    arrays = []
    for column in frame.columns:
        values = frame[column]
        if values.map(lambda v: isinstance(v, Decimal)).any():
            arrays.append(pa.array(list(values), type=pa.decimal128(18, 4)))
        elif pd.api.types.is_datetime64_any_dtype(values):
            arrays.append(pa.array(values, type=pa.timestamp("us"), from_pandas=True))
        else:
            arrays.append(pa.array(values, from_pandas=True))
    return pa.Table.from_arrays(arrays, names=list(frame.columns))


def _coerce(value: Any) -> Any:
    """Turn pandas' missing-value sentinels into None, and nothing else.

    pandas has four of them (None, NaN, NaT, NA) and the database driver can
    adapt none of them; every one of them means the same thing here.
    """
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, float) and value != value:
        return None
    return value


def open_store(paths: Paths | None = None, url: str | None = None) -> Store:
    """Open the state store, applying the schema if it is not there yet."""
    resolved = url if url is not None else database_url()
    if resolved:
        import psycopg

        conn = psycopg.connect(resolved, autocommit=False)
        store = Store(conn=conn, engine="postgres")
    else:
        import duckdb

        target = (paths.warehouse if paths else Path("data/warehouse")) / "state.duckdb"
        target.parent.mkdir(parents=True, exist_ok=True)
        store = Store(conn=duckdb.connect(str(target)), engine="duckdb")
    apply_schema(store)
    return store


def apply_schema(store: Store) -> None:
    for statement in split_statements(SCHEMA_PATH.read_text(encoding="utf-8")):
        store.execute(statement)


def split_statements(sql: str) -> list[str]:
    """Split a script on semicolons, ignoring those inside ``--`` comments.

    The schema is documentation as much as DDL, and its comments contain
    semicolons; a naive split cuts a statement in half at one.
    """
    without_comments = "\n".join(
        line.split("--", 1)[0] for line in sql.splitlines()
    )
    return [part.strip() for part in without_comments.split(";") if part.strip()]


# ---------------------------------------------------------------------------
# Ledger: batches, runs, transform stats
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BatchRecord:
    batch_id: str
    dataset: str
    source_name: str
    source_sha256: str
    received_at: datetime
    business_min: date | None
    business_max: date | None
    rows_read: int
    facts_written: int
    quarantined: int
    fact_schema_version: str
    status: str = "loaded"


class Ledger:
    def __init__(self, store: Store):
        self.store = store

    def batch_by_sha(self, sha256: str) -> dict | None:
        frame = self.store.query_df(
            "SELECT * FROM load_batch WHERE source_sha256 = "
            f"{self.store.placeholder}",
            [sha256],
        )
        return None if frame.empty else frame.iloc[0].to_dict()

    def record_batch(self, record: BatchRecord) -> None:
        self.store.execute(
            "INSERT INTO load_batch (batch_id, dataset, source_name, source_sha256, "
            "received_at, business_min, business_max, rows_read, facts_written, "
            "quarantined, fact_schema_version, status) VALUES ("
            + ", ".join([self.store.placeholder] * 12)
            + ") ON CONFLICT (batch_id) DO NOTHING",
            [
                record.batch_id,
                record.dataset,
                record.source_name,
                record.source_sha256,
                record.received_at,
                record.business_min,
                record.business_max,
                record.rows_read,
                record.facts_written,
                record.quarantined,
                record.fact_schema_version,
                record.status,
            ],
        )

    def start_run(self, job: str, batch_id: str | None = None) -> str:
        run_id = f"run-{uuid.uuid4().hex[:20]}"
        self.store.execute(
            "INSERT INTO job_run (run_id, job, batch_id, started_at, status) VALUES ("
            + ", ".join([self.store.placeholder] * 5)
            + ")",
            [run_id, job, batch_id, _now(), "running"],
        )
        return run_id

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        rows_in: int | None = None,
        rows_out: int | None = None,
        error: str | None = None,
    ) -> None:
        self.store.execute(
            "UPDATE job_run SET finished_at = " + self.store.placeholder
            + ", status = " + self.store.placeholder
            + ", rows_in = " + self.store.placeholder
            + ", rows_out = " + self.store.placeholder
            + ", error = " + self.store.placeholder
            + " WHERE run_id = " + self.store.placeholder,
            [_now(), status, rows_in, rows_out, error, run_id],
        )

    def record_transform_stats(self, run_id: str, batch_id: str, stats: Iterable) -> None:
        rows = []
        for seq, stat in enumerate(stats):
            payload = stat.as_dict() if hasattr(stat, "as_dict") else stat
            rows.append(
                (
                    run_id,
                    batch_id,
                    seq,
                    payload["transform"],
                    payload["policy"],
                    payload["rows_in"],
                    payload["rows_out"],
                    payload["dropped"],
                    payload["flagged"],
                    json.dumps(payload.get("detail", {}), default=str),
                )
            )
        frame = pd.DataFrame(
            rows,
            columns=[
                "run_id",
                "batch_id",
                "seq",
                "transform",
                "policy",
                "rows_in",
                "rows_out",
                "dropped",
                "flagged",
                "detail",
            ],
        )
        self.store.insert_df(
            "transform_stat", frame, frame.columns, on_conflict="(run_id, seq) DO NOTHING"
        )
