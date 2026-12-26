"""Shared test setup.

Set TECHBIT_TEST_PG to a PostgreSQL URL (for example
postgresql+psycopg://techbit@localhost:5432/techbit_test) to run the whole suite against
PostgreSQL instead of SQLite. Every SQLite engine a test creates is swapped for a PostgreSQL engine
on a schema of its own; two engines on the same SQLite file share one schema, so tests that reopen a
file database still see their data. Without the variable nothing changes.
"""
from __future__ import annotations

import os
import uuid

import sqlalchemy
from sqlalchemy.pool import NullPool

_PG_URL = os.environ.get("TECHBIT_TEST_PG")

if _PG_URL:
    _real_create_engine = sqlalchemy.create_engine
    _schemas: dict[str, str] = {}

    def _create_engine(url, *args, **kwargs):
        text = str(url)
        if not text.startswith("sqlite"):
            return _real_create_engine(url, *args, **kwargs)
        in_memory = text in ("sqlite://", "sqlite:///:memory:")
        key = None if in_memory else text
        schema = _schemas.get(key) if key else None
        fresh = schema is None
        if fresh:
            schema = "t_" + uuid.uuid4().hex[:16]
            if key:
                _schemas[key] = schema
        engine = _real_create_engine(
            _PG_URL,
            connect_args={"options": f"-csearch_path={schema}"},
            echo=kwargs.get("echo", False),
            poolclass=NullPool,
        )
        if fresh:
            with engine.begin() as conn:
                conn.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
        return engine

    sqlalchemy.create_engine = _create_engine


import pytest as _pytest


@_pytest.fixture(autouse=True)
def _fresh_login_throttle():
    """Every test starts with no failed sign-ins recorded for its (shared) test client address."""
    from app.services.account_tokens import login_throttle

    login_throttle.clear()
    yield
    login_throttle.clear()


# Tests about SQLite files themselves (local-install backup, the legacy SQLite column migration,
# reading sqlite_master). They have no PostgreSQL meaning; hosted backups are the database's job.
_SQLITE_ONLY = {
    "tests/test_stage2_fix4_recheck.py::test_recheck_script_backs_up_before_writing",
    "tests/test_stage2_task6_housekeeping.py::test_logout_persists_jti_and_rejects_logged_out_token",
    "tests/test_step1_clean.py::test_legacy_bigint_audit_log_and_missing_columns_migrated_safely",
}


def pytest_collection_modifyitems(config, items):
    if not _PG_URL:
        return
    import pytest

    skip = pytest.mark.skip(reason="SQLite-file behaviour; not applicable on PostgreSQL")
    for item in items:
        if item.nodeid in _SQLITE_ONLY:
            item.add_marker(skip)
