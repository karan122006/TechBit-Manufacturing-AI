"""The hosted schema is built only by Alembic migrations; they must match the models exactly.

If this fails after a model change, add a migration:
    cd src/backend && alembic revision --autogenerate -m "what changed"
then read the generated file before committing it.
"""
from __future__ import annotations

import os
import uuid

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

import app.models  # noqa: F401
from app.database import run_alembic_upgrade
from app.models.base import Base


def _upgrade_fresh(tmp_path):
    """Run every migration on an empty database: SQLite, or PostgreSQL when TECHBIT_TEST_PG is set."""
    pg = os.environ.get("TECHBIT_TEST_PG")
    if pg:
        schema = "mig_" + uuid.uuid4().hex[:12]
        engine = create_engine(pg)  # conftest leaves non-SQLite URLs alone
        with engine.begin() as conn:
            conn.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        sep = "&" if "?" in pg else "?"
        url = f"{pg}{sep}options=-csearch_path%3D{schema}"
        run_alembic_upgrade(url)
        return create_engine(url)
    url = f"sqlite:///{tmp_path / 'migrated.db'}"
    run_alembic_upgrade(url)
    return create_engine(url)


def test_migrations_build_every_table(tmp_path):
    engine = _upgrade_fresh(tmp_path)
    tables = set(inspect(engine).get_table_names())
    missing = set(Base.metadata.tables) - tables
    assert not missing, f"tables the migrations never create: {sorted(missing)}"


def test_migrations_match_the_models(tmp_path):
    engine = _upgrade_fresh(tmp_path)
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": False})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"models changed without a migration: {diff}"
