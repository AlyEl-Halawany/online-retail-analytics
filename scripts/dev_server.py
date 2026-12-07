#!/usr/bin/env python
"""Run the API against a seeded DuckDB, with no Postgres and no extract.

    python scripts/dev_server.py --port 8099

This is the path a reviewer takes when they have cloned the repository and do not want to
install Postgres or download 90MB of workbook. It builds the same application the tests
build: a temporary DuckDB, the synthetic facts and read models from ``api/tests/fixtures``,
and the real routers, guard and audit sink on top. It is the real service. Only the data
is small, and the endpoint ``/ops/limits`` says which engine is serving.

It prints one line per role with a token, so the frontend can be pointed at it:

    VITE_API_BASE=http://127.0.0.1:8099 npm run dev --prefix web
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.app.main import create_app  # noqa: E402
from api.settings import Settings  # noqa: E402
from api.tests.fixtures import (  # noqa: E402
    ACCOUNTS,
    PASSWORD,
    seed_read_models,
    seed_users,
    write_facts,
)


def build(root: Path, stale: bool = False):
    # The same settings the API tests build, minus pytest: a file-backed DuckDB under a
    # temporary root, no Postgres, no embedded worker.
    config = Settings(
        data_dir=root / "data",
        warehouse_dir=root / "data" / "warehouse",
        export_dir=root / "exports",
        jwt_secret="dev-only-insecure-secret-change-me",
        jwt_ttl_seconds=3600,
        embedded_worker=False,
        worker_id="worker-dev",
    )
    paths = config.paths()
    write_facts(paths)
    app = create_app(config)
    db = app.state.app_state.db
    seed_users(db)
    seed_read_models(db, stale=stale)
    return app, paths


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--stale", action="store_true", help="seed a stale read model")
    parser.add_argument("--root", default=None, help="state directory (default: a temp dir)")
    args = parser.parse_args(argv)

    root = Path(args.root) if args.root else Path(tempfile.mkdtemp(prefix="cip-dev-"))
    root.mkdir(parents=True, exist_ok=True)
    app, paths = build(root, stale=args.stale)

    import uvicorn

    print(f"state      {root}")
    print(f"warehouse  {paths.warehouse}")
    print(f"engine     {app.state.app_state.settings.database_url or 'duckdb (file backed)'}")
    print("accounts   exchange these at POST /auth/token")
    for name, (email, role, segments) in ACCOUNTS.items():
        scope = f" segments={segments}" if segments else ""
        print(f"  {role:<18} {email:<26} {PASSWORD}{scope}")
    print(f"listening  http://{args.host}:{args.port}")
    # The application owns its own lifespan from here: opening the store with a test client
    # and then handing the same app to uvicorn leaves the connection closed underneath it.
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
