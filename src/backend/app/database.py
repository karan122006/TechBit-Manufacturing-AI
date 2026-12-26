"""Database connection and session management using SQLAlchemy + SQLite."""
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.models.base import Base

# SQLite (local installs) needs check_same_thread=False for FastAPI's worker threads.
# PostgreSQL (hosted) checks pooled connections before use so a database restart is survived.
engine: Engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False} if settings.is_sqlite else {},
    pool_pre_ping=not settings.is_sqlite,
    echo=settings.app_debug,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Session:
    """Dependency that yields a database session and closes it after use."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    """Bring the schema up to date.

    Production: Alembic migrations (``alembic upgrade head``), the only way the hosted schema changes.
    Local installs and tests: create missing tables, then add missing columns (never drops data).
    """
    if settings.is_production:
        run_alembic_upgrade()
        return
    Base.metadata.create_all(bind=engine)
    run_safe_migrations()


def run_alembic_upgrade(url: str | None = None) -> None:
    """Apply every Alembic migration up to the newest one."""
    from alembic import command
    from alembic.config import Config

    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", (url or settings.database_url).replace("%", "%%"))
    command.upgrade(cfg, "head")


def _fix_sqlite_audit_pk_if_needed() -> None:
    """Upgrade legacy audit_log.id BIGINT PRIMARY KEY to INTEGER PRIMARY KEY (SQLite rowid alias).

    Preserves every existing row verbatim (id, hash, prev_hash, timestamps) and recreates indexes.
    SQLite only auto-generates rowid PKs when the declared type is exactly INTEGER, not BIGINT.
    """
    if engine.url.get_backend_name() != "sqlite":
        return
    db_file = engine.url.database
    if not db_file or db_file == ":memory:":
        return
    fpath = Path(db_file).resolve()
    if not fpath.exists():
        return

    import sqlite3
    from sqlalchemy.schema import CreateIndex, CreateTable

    from app.models.audit import AuditLog

    sconn = sqlite3.connect(str(fpath), timeout=30)
    try:
        info = sconn.execute("PRAGMA table_info(audit_log)").fetchall()
        if not info:
            return
        id_row = next((r for r in info if r[1] == "id"), None)
        if id_row is None or str(id_row[2]).upper() == "INTEGER":
            return

        table = AuditLog.__table__
        create_ddl = str(CreateTable(table).compile(engine)).replace(
            "CREATE TABLE audit_log", "CREATE TABLE audit_log_new", 1
        )
        existing_cols = {r[1] for r in info}
        common = [c.name for c in table.columns if c.name in existing_cols]
        col_list = ", ".join(f'"{c}"' for c in common)
        idx_ddl = [
            str(CreateIndex(ix).compile(engine)).replace("CREATE INDEX", "CREATE INDEX IF NOT EXISTS", 1)
            for ix in table.indexes
        ]

        sconn.isolation_level = None
        sconn.execute("PRAGMA foreign_keys=OFF")
        sconn.execute("BEGIN IMMEDIATE")
        try:
            sconn.execute(create_ddl)
            sconn.execute(f"INSERT INTO audit_log_new ({col_list}) SELECT {col_list} FROM audit_log")
            sconn.execute("DROP TABLE audit_log")
            sconn.execute("ALTER TABLE audit_log_new RENAME TO audit_log")
            for ddl in idx_ddl:
                sconn.execute(ddl)
            sconn.execute("COMMIT")
        except Exception:
            sconn.execute("ROLLBACK")
            raise
        finally:
            sconn.execute("PRAGMA foreign_keys=ON")
    finally:
        sconn.close()


def run_safe_migrations() -> None:
    """Non-destructive, additive schema migrations for local databases (any engine).

    Inspects every ORM table in Base.metadata and adds any missing columns via
    ALTER TABLE ... ADD COLUMN. Never drops, renames, or rewrites existing data.
    """
    from decimal import Decimal

    from sqlalchemy import text

    # Import all models so Base.metadata is fully populated even if caller only imported a subset
    import app.models  # noqa: F401

    _fix_sqlite_audit_pk_if_needed()

    from sqlalchemy import inspect

    with engine.begin() as conn:
        inspector = inspect(conn)
        existing_tables = set(inspector.get_table_names())
        for table_name, table in Base.metadata.tables.items():
            if table_name not in existing_tables:
                continue  # newly added table — already handled by create_all
            existing_cols = {c["name"] for c in inspector.get_columns(table_name)}
            if not existing_cols:
                continue
            for col in table.columns:
                if col.name in existing_cols or col.primary_key:
                    continue
                col_type = col.type.compile(engine.dialect)
                sql = f'ALTER TABLE "{table_name}" ADD COLUMN "{col.name}" {col_type}'

                # SQLite ALTER TABLE ADD COLUMN only permits literal constant defaults (never functions
                # like now() or CURRENT_TIMESTAMP) and never NOT NULL without a non-null literal default.
                # So add as nullable with a literal default if available, then backfill via UPDATE.
                default_sql = None
                if col.default is not None and getattr(col.default, "is_scalar", False):
                    val = col.default.arg
                    if isinstance(val, bool):
                        default_sql = "1" if val else "0"
                    elif isinstance(val, (int, float, Decimal)):
                        default_sql = str(val)
                    elif isinstance(val, str):
                        default_sql = "'" + val.replace("'", "''") + "'"
                elif col.server_default is not None:
                    arg = getattr(col.server_default, "arg", None)
                    if arg is not None:
                        s = str(arg).strip()
                        if "(" not in s and s.upper() not in ("CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME"):
                            if (s.startswith("'") and s.endswith("'")) or s.lstrip("-").replace(".", "", 1).isdigit():
                                default_sql = s

                if default_sql is not None:
                    sql += f" DEFAULT {default_sql}"
                conn.execute(text(sql))

                if not col.nullable:
                    if default_sql is not None:
                        backfill_val = default_sql
                    else:
                        tname = type(col.type).__name__.upper()
                        if "DATETIME" in tname or "TIMESTAMP" in tname:
                            backfill_val = "CURRENT_TIMESTAMP"
                        elif tname == "DATE":
                            backfill_val = "CURRENT_DATE"
                        else:
                            backfill_val = None
                    if backfill_val is not None:
                        conn.execute(text(f'UPDATE "{table_name}" SET "{col.name}" = {backfill_val} WHERE "{col.name}" IS NULL'))
