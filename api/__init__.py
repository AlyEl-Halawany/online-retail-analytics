"""The application tier: HTTP API, authorization, the guarded analytical lane,
the durable job system and the audit log.

Layout, and why it is split this way:

``api.settings``
    Every deployment knob, resolved once from the environment.
``api.db``
    The state store handle, the app-tier DDL, and nothing else. Postgres in
    deployment, DuckDB when there is no server (the foundation's split).
``api.repositories``
    Every SQL statement the tier runs against the state store, grouped by the
    thing it reads. Routes call these; they do not hold SQL.
``api.guard``
    The one place that decides whether a request may spend analytical capacity:
    per-role concurrency, a wall-clock deadline, a row cap and a kill switch.
``api.app``
    FastAPI wiring, the typed response contract, and the routes.
``auth``
    Roles, the single authorization decision point, scoping and tokens. It
    imports nothing from ``api``, so the policy can be tested on its own.
``worker``
    The job runner: claim, execute, retry, dead-letter, and the ledger the
    on-call engineer reads.

The dependency direction is one-way: ``worker`` and ``api.app`` may import
``api.db``, ``api.repositories``, ``api.guard``, ``api.contract`` and ``auth``;
``auth`` imports none of them.
"""
