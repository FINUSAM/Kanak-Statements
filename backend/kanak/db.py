"""Database engine and session handling (SQLite for local use)."""
import os
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

DEFAULT_DB = Path(__file__).resolve().parent.parent / "kanak.db"
DATABASE_URL = os.environ.get("KANAK_DB_URL", f"sqlite:///{DEFAULT_DB.as_posix()}")


class Base(DeclarativeBase):
    pass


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
