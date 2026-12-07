"""Fixture discovery. Everything lives in :mod:`api.tests.fixtures`."""

import pytest

from api.tests.fixtures import *  # noqa: F401,F403


def pytest_configure(config):
    # Registered here rather than in a root config file: this branch may not
    # touch the shared pytest configuration.
    config.addinivalue_line(
        "markers",
        "postgres: runs against a real Postgres server; needs ORA_TEST_DATABASE_URL",
    )
