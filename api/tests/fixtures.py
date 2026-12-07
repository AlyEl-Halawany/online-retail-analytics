"""Fixtures: a real DuckDB state store, real Parquet facts, real HTTP calls.

Nothing is mocked at the storage boundary. The tests run the same code the
deployment runs, against a temporary warehouse and a file-backed state store, so
the DuckDB path is exercised end to end. The Postgres-gated tests in
``test_postgres.py`` run the same fixtures against a real server when
``ORA_TEST_DATABASE_URL`` is set.

The facts are synthetic and small on purpose: eight customers, three months, a
few dozen lines. That is enough for the feature layer to produce a snapshot and
for a rescore to be a real rescore, and it keeps the suite fast enough to run on
every change.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from api.app.main import create_app
from api.db.store import Db, connect
from api.repositories import users as users_repo
from api.settings import Settings
from auth.passwords import hash_password
from auth.roles import Role
from cip.config import Paths
from cip.warehouse.parquet import FACT_ARROW_SCHEMA

AS_OF = date(2011, 12, 9)
PASSWORD = "correct-horse-battery"
SEGMENT_VERSION = "rfm:fs1"

CUSTOMERS = [f"cid_{10001 + i}" for i in range(8)]
CHAMPIONS = CUSTOMERS[:3]
AT_RISK = CUSTOMERS[3:6]
HIBERNATING = CUSTOMERS[6:]

ACCOUNTS = {
    "admin": ("admin@example.com", Role.ADMIN, None),
    "analyst": ("analyst@example.com", Role.ANALYST, None),
    "exec": ("exec@example.com", Role.EXECUTIVE, None),
    "manager": ("manager@example.com", Role.MARKETING_MANAGER, "champions"),
    "manager_none": ("manager_none@example.com", Role.MARKETING_MANAGER, None),
}


def run(db: Db, sql: str, params=None) -> None:
    """Execute fixture SQL written with ``?`` placeholders on either engine.

    The fixtures are read as data, not as production queries, so they are
    written once in the DuckDB spelling and translated here. Writing them twice
    would let the two paths drift, which is the thing these fixtures exist to
    catch.
    """
    db.execute(sql if db.placeholder == "?" else sql.replace("?", db.placeholder), params)


# ---------------------------------------------------------------------------
# Warehouse
# ---------------------------------------------------------------------------


def make_paths(root: Path) -> Paths:
    return Paths(root=root, landing=root / "landing", warehouse=root / "warehouse")


def write_facts(paths: Paths, *, months: tuple[str, ...] = ("2011-10", "2011-11", "2011-12")) -> int:
    """Write a small, realistic fact table partitioned by business month."""
    schema = FACT_ARROW_SCHEMA.append(pa.field("business_month", pa.string()))
    rows = []
    line = 0
    for index, customer in enumerate(CUSTOMERS):
        key = customer.removeprefix("cid_")
        for month_index, month in enumerate(months):
            # Not every customer buys every month: recency and frequency have to
            # differ between customers or every segment is the same segment.
            if (index + month_index) % 3 == 0:
                continue
            invoice = f"{50000 + index * 10 + month_index}"
            for line_index in range(2):
                line += 1
                day = 3 + line_index * 4 + month_index
                business_date = date(int(month[:4]), int(month[5:7]), min(day, 28))
                quantity = 1 + (index % 3)
                price = Decimal("9.5000") + Decimal(index)
                rows.append(
                    {
                        "fact_id": f"fact-{line:05d}",
                        "fact_key": f"{invoice}#{line_index + 1}",
                        "fact_role": "original",
                        "supersedes_fact_id": None,
                        "fact_kind": "sale",
                        "source_file_sha256": "0" * 64,
                        "source_sheet": "Year 2010-2011",
                        "source_row_no": line + 1,
                        "source_line_no": line_index + 1,
                        "load_batch_id": "batch-test",
                        "recorded_at": datetime(2011, 12, 10, 9, 0, tzinfo=timezone.utc),
                        "business_ts": datetime(
                            business_date.year, business_date.month, business_date.day, 10, 0
                        ),
                        "business_date": business_date,
                        "business_month": month,
                        "invoice_no": invoice,
                        "stock_code": f"85{line_index:03d}",
                        "description": f"item {line_index}",
                        "quantity": quantity,
                        "unit_price": price,
                        "line_revenue": price * quantity,
                        "customer_key": key,
                        "country": "United Kingdom",
                        "line_type": "product",
                        "is_product": True,
                        "is_price_valid": True,
                        "occurrences": 1,
                    }
                )
    # Anonymous demand: the explicit unknown bucket the 360 has to be honest about.
    rows.append(
        {
            **rows[0],
            "fact_id": "fact-anon-1",
            "fact_key": "ANON#1",
            "invoice_no": "A90001",
            "customer_key": None,
            "line_revenue": Decimal("42.0000"),
            "business_date": date(2011, 12, 1),
            "business_ts": datetime(2011, 12, 1, 11, 0),
        }
    )
    table = pa.Table.from_pylist(rows, schema=schema)
    for month in sorted({row["business_month"] for row in rows}):
        subset = table.filter(pa.compute.equal(table["business_month"], month))
        directory = paths.facts / f"business_month={month}"
        directory.mkdir(parents=True, exist_ok=True)
        pq.write_table(subset.drop_columns(["business_month"]), directory / "part-batch-test.parquet")
    return len(rows)


# ---------------------------------------------------------------------------
# State store contents
# ---------------------------------------------------------------------------


def seed_users(db: Db, *, now: datetime | None = None) -> dict[str, str]:
    now = now or datetime.now(timezone.utc)
    password_hash = hash_password(PASSWORD)
    ids = {}
    for user_id, (email, role, segments) in ACCOUNTS.items():
        users_repo.create_user(
            db,
            user_id=f"user-{user_id}",
            email=email,
            display_name=user_id.replace("_", " ").title(),
            role=role,
            password_hash=password_hash,
            allowed_segments=None if segments is None else [segments],
            now=now,
        )
        ids[user_id] = f"user-{user_id}"
    return ids


def seed_read_models(db: Db, *, now: datetime | None = None, stale: bool = False) -> None:
    """Profiles, scores, membership, aggregates and freshness for the fixture base."""
    now = now or datetime.now(timezone.utc)
    refreshed = now - timedelta(hours=40 if stale else 2)

    for index, customer in enumerate(CUSTOMERS):
        run(
            db,
            "INSERT INTO customer_identity (customer_id, source_system, source_customer_key, "
            "country, status, created_at) VALUES (?,?,?,?,?,?)",
            [customer, "online_retail_ii", customer.removeprefix("cid_"), "United Kingdom", "active", now],
        )
        segment = (
            "champions" if customer in CHAMPIONS else "at_risk" if customer in AT_RISK else "hibernating"
        )
        monetary = Decimal("1000.0000") + Decimal(index * 250)
        run(
            db,
            "INSERT INTO customer_profile (customer_id, as_of, country, first_order_date, "
            "last_order_date, recency_days, frequency_orders, monetary_net, units, "
            "distinct_products, active_months, avg_order_value, return_rate, "
            "feature_set_version, run_id, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                customer,
                AS_OF,
                "United Kingdom",
                date(2011, 10, 3),
                date(2011, 12, 5),
                4 + index,
                3 + index % 4,
                monetary,
                10,
                4,
                3,
                monetary / Decimal(3 + index % 4),
                0.0,
                "fs1",
                "job-seed",
                refreshed,
            ],
        )
        run(
            db,
            "INSERT INTO customer_score (customer_id, metric, as_of, model_version, value, "
            "percentile, unit, source, feature_set_version, run_id, computed_at) VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?)",
            [
                customer,
                "rfm_score",
                AS_OF,
                "rfm-rules-1",
                555 - index,
                0.9 - index / 20,
                "score_111_555",
                "rule",
                "fs1",
                "job-seed",
                refreshed,
            ],
        )
        run(
            db,
            "INSERT INTO customer_score (customer_id, metric, as_of, model_version, value, "
            "percentile, unit, source, feature_set_version, run_id, computed_at) VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?)",
            [
                customer,
                "monetary_net",
                AS_OF,
                "rfm-rules-1",
                float(monetary),
                0.8 - index / 20,
                "GBP",
                "rule",
                "fs1",
                "job-seed",
                refreshed,
            ],
        )
        run(
            db,
            "INSERT INTO segment_membership (customer_id, segment, segment_version, as_of, "
            "entered_at, is_current, run_id) VALUES (?,?,?,?,?,?,?)",
            [customer, segment, SEGMENT_VERSION, AS_OF, AS_OF - timedelta(days=30), True, "job-seed"],
        )

    run(
        db,
        "INSERT INTO customer_identity (customer_id, source_system, source_customer_key, "
        "country, status, created_at) VALUES (?,?,?,?,?,?)",
        ["cid_unattributed", "online_retail_ii", "UNATTRIBUTED", None, "unattributed", now],
    )
    run(
        db,
        "INSERT INTO segment_definition (segment_version, name, rules_hash, as_of, created_at) "
        "VALUES (?,?,?,?,?)",
        [SEGMENT_VERSION, "rfm-fs1", "hash-seed", AS_OF, now],
    )
    for segment, members, revenue in (
        ("champions", len(CHAMPIONS), Decimal("4200.0000")),
        ("at_risk", len(AT_RISK), Decimal("1800.0000")),
        ("hibernating", len(HIBERNATING), Decimal("300.0000")),
    ):
        run(
            db,
            "INSERT INTO segment_daily (as_of, segment_version, segment, customers, revenue_net, "
            "avg_order_value, run_id, computed_at) VALUES (?,?,?,?,?,?,?,?)",
            [
                AS_OF,
                SEGMENT_VERSION,
                segment,
                members,
                revenue,
                revenue / members,
                "job-seed",
                refreshed,
            ],
        )
    for cohort_month, period, customers in (
        ("2011-10-01", 0, 8),
        ("2011-10-01", 1, 6),
        ("2011-11-01", 0, 5),
    ):
        run(
            db,
            "INSERT INTO cohort_cell (as_of, cohort_month, period, customers, run_id, computed_at) "
            "VALUES (?,?,?,?,?,?)",
            [AS_OF, cohort_month, period, customers, "job-seed", refreshed],
        )
    for index in range(3):
        run(
            db,
            "INSERT INTO customer_recent_activity (customer_id, seq, fact_id, invoice_no, "
            "business_date, fact_kind, stock_code, description, quantity, line_revenue, run_id, "
            "computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                CUSTOMERS[0],
                index + 1,
                f"fact-{index}",
                f"5000{index}",
                date(2011, 12, 5 - index),
                "sale",
                "85000",
                "item",
                2,
                Decimal("19.0000"),
                "job-seed",
                refreshed,
            ],
        )
    # Two earlier runs, so the executive view has something to compare against and
    # a forecast has more than two points. Only segment_daily: membership and
    # profiles belong to the current run, and adding history there would change
    # what every other test reads.
    for days_back, factor in ((14, Decimal("0.82")), (7, Decimal("0.91"))):
        earlier = AS_OF - timedelta(days=days_back)
        for segment, members, revenue in (
            ("champions", len(CHAMPIONS), Decimal("4200.0000")),
            ("at_risk", len(AT_RISK), Decimal("1800.0000")),
            ("hibernating", len(HIBERNATING), Decimal("300.0000")),
        ):
            scaled = (revenue * factor).quantize(Decimal("0.0001"))
            run(
                db,
                "INSERT INTO segment_daily (as_of, segment_version, segment, customers, "
                "revenue_net, avg_order_value, run_id, computed_at) VALUES (?,?,?,?,?,?,?,?)",
                [
                    earlier,
                    SEGMENT_VERSION,
                    segment,
                    members,
                    scaled,
                    scaled / members,
                    f"job-seed-{days_back}",
                    refreshed,
                ],
            )
    # The forecast the executive page reads: one published run and its horizons,
    # with the real backtest numbers from the 2011-12-09 artifact. Seeded as rows
    # because that is the only thing the request path is allowed to read.
    run(
        db,
        "INSERT INTO forecast_run (as_of, target_month_end, model, model_version, "
        "feature_set_version, training_start, training_end, training_months, interval_method, "
        "backtest_method, backtest_origins, backtest_mae, backtest_mape, backtest_bias, caveat, "
        "rejected, run_id, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            AS_OF,
            "2012-02-01",
            "seasonal_naive",
            "forecast-surface-v1",
            "fs1",
            "2009-12-01",
            "2011-11-01",
            24,
            "empirical 80% band from the winner's own backtest errors at that horizon, "
            "truncated at zero",
            "rolling origin, expanding window, horizons 1-3",
            33,
            Decimal("69594.8600"),
            Decimal("0.100595"),
            Decimal("-17933.6600"),
            "Twenty-four complete months, two Decembers and a nine-day final month support a "
            "seasonal-naive projection with a wide empirical band.",
            '[{"model": "trend_seasonal", "mae": 75255.08, "verdict": "rejected"}, '
            '{"model": "seasonal_naive_drift", "mae": 78836.32, "verdict": "rejected"}, '
            '{"model": "sarimax", "mape": 98.71, "verdict": "rejected"}]',
            "job-seed-forecast",
            refreshed,
        ],
    )
    for horizon, month, point, low, high in (
        (1, "2011-12-01", "758024.3700", "639719.4400", "826193.0600"),
        (2, "2012-01-01", "578836.9400", "454152.2100", "651694.5200"),
        (3, "2012-02-01", "499447.9000", "370252.1300", "580436.6400"),
    ):
        run(
            db,
            "INSERT INTO forecast_point (as_of, horizon, target_month, point, low_80, high_80) "
            "VALUES (?,?,?,?,?,?)",
            [AS_OF, horizon, month, Decimal(point), Decimal(low), Decimal(high)],
        )
    # The CLV read model: one published run and two scored customers, so the
    # 360 has a model number for some customers and an explicit unknown for the
    # rest. Real holdout numbers from the 2011-12-09 artifact.
    run(
        db,
        "INSERT INTO clv_run (as_of, model, model_version, feature_set_version, features_at, "
        "horizon_days, customers_scored, customers_excluded, holdout_window, holdout_customers, "
        "backtest_mae, backtest_rmse, backtest_spearman, backtest_capture, backtest_bias_share, "
        "baseline_model, baseline_mae, evaluation, caveat, run_id, computed_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            AS_OF,
            "bgnbd_gamma_gamma",
            "clv-bgnbd-gg-v1",
            "fs1",
            "2011-09-10",
            90,
            5256,
            24,
            "(2011-09-10, 2011-12-09]",
            5256,
            Decimal("383.1500"),
            Decimal("2021.0100"),
            Decimal("0.566345"),
            Decimal("0.600173"),
            Decimal("-0.359389"),
            "trailing_90d",
            Decimal("410.6400"),
            '{"bgnbd_gamma_gamma": {"mae": 383.15, "spearman": 0.566345}, '
            '"trailing_90d": {"mae": 410.64, "spearman": 0.476339}, '
            '"seasonal_naive": {"mae": 458.91, "spearman": 0.408267}, '
            '"zero": {"mae": 522.7, "spearman": null}}',
            "Ranks customers well and under-states level: use it to order customers, not to "
            "size a budget.",
            "job-seed-clv",
            refreshed,
        ],
    )
    for index, (value, alive) in enumerate(
        ((Decimal("1200.5000"), Decimal("0.830000")), (Decimal("300.2500"), Decimal("0.410000")))
    ):
        run(
            db,
            "INSERT INTO clv_customer (as_of, customer_id, expected_90d_value, p_alive) "
            "VALUES (?,?,?,?)",
            [AS_OF, CUSTOMERS[index], value, alive],
        )
    for dataset, sla in (
        ("customer_profile", 36.0),
        ("customer_score", 36.0),
        ("segment_daily", 36.0),
        ("customer_recent_activity", 36.0),
        ("cohort_cell", 192.0),
    ):
        run(
            db,
            "INSERT INTO data_freshness (dataset, as_of, refreshed_at, run_id, model_version, "
            "feature_set_version, sla_hours, row_count, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            [dataset, AS_OF, refreshed, "job-seed", "rfm-rules-1", "fs1", sla, len(CUSTOMERS), refreshed],
        )


# ---------------------------------------------------------------------------
# Pytest fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        warehouse_dir=tmp_path / "data" / "warehouse",
        export_dir=tmp_path / "exports",
        jwt_secret="test-secret-not-a-deployment-secret",
        jwt_ttl_seconds=3600,
        embedded_worker=False,
        worker_id="worker-test",
    )


@pytest.fixture()
def warehouse(settings: Settings) -> Paths:
    paths = settings.paths()
    write_facts(paths)
    return paths


@pytest.fixture()
def app(settings: Settings, warehouse: Paths):
    application = create_app(settings)
    db = application.state.app_state.db
    seed_users(db)
    seed_read_models(db)
    yield application
    db.close()


@pytest.fixture()
def db(app) -> Db:
    return app.state.app_state.db


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def tokens(client) -> dict[str, str]:
    """A bearer header per fixture account, obtained the way a client would."""
    out = {}
    for name, (email, _role, _segments) in ACCOUNTS.items():
        response = client.post("/auth/token", json={"email": email, "password": PASSWORD})
        assert response.status_code == 200, response.text
        out[name] = {"Authorization": f"Bearer {response.json()['access_token']}"}
    return out


@pytest.fixture()
def runner(app):
    from worker.runner import Runner

    state = app.state.app_state
    return Runner(state.db, state.settings, worker_id="worker-test")
