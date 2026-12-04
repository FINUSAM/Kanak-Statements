"""Database engine and session handling (SQLite for local use)."""
import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DEFAULT_DB = Path(__file__).resolve().parent.parent / "kanak.db"
DATABASE_URL = os.environ.get("KANAK_DB_URL", f"sqlite:///{DEFAULT_DB.as_posix()}")


class Base(DeclarativeBase):
    pass


# (table, column, SQL type, backfill SQL) added after the first release;
# create_all() won't add columns to tables that already exist.
ADDED_COLUMNS = [
    ("accounts", "file_password", "TEXT", None),
    ("payee_aliases", "kind", "VARCHAR(8) NOT NULL DEFAULT 'name'",
     "UPDATE payee_aliases SET kind = 'upi' WHERE key IN "
     "(SELECT DISTINCT UPPER(upi) FROM transactions WHERE upi IS NOT NULL)"),
    # aliases on payees linked to an account (people, defaults) were set up by the user
    ("payee_aliases", "manual", "BOOLEAN NOT NULL DEFAULT 0",
     "UPDATE payee_aliases SET manual = 1 WHERE payee_id IN (SELECT id FROM payees WHERE account_id IS NOT NULL)"),
    # when a line was assigned; existing lines take their transaction's import/entry time
    ("lines", "created_at", "DATETIME",
     "UPDATE lines SET created_at = (SELECT created_at FROM transactions WHERE transactions.id = lines.transaction_id)"),
    # an account's opening balance is a real entry against Equity › Opening balances (ledger.move_openings_to_entries)
    ("transactions", "opening_for", "INTEGER REFERENCES accounts(id)", None),
]


def add_missing_columns(eng) -> None:
    from sqlalchemy import inspect, text
    insp = inspect(eng)
    with eng.begin() as conn:
        for table, col, typ, backfill in ADDED_COLUMNS:
            if insp.has_table(table) and col not in {c["name"] for c in insp.get_columns(table)}:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {typ}"))
                if backfill:
                    conn.execute(text(backfill))


def make_engine(url: str = DATABASE_URL):
    eng = create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})
    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _fk_on(dbapi_conn, _):
            dbapi_conn.execute("PRAGMA foreign_keys=ON")
    return eng


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()
