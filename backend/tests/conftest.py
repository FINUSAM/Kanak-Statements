import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """A fresh app with its own empty SQLite database per test."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from cryptography.fernet import Fernet

    from kanak import db, main, vault

    monkeypatch.setenv("KANAK_SECRET_KEY", Fernet.generate_key().decode())  # never touch a real key file
    monkeypatch.setattr(vault, "_fernet", None)

    eng = db.make_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(db, "engine", eng)
    monkeypatch.setattr(db, "SessionLocal", Session)
    monkeypatch.setattr(main, "engine", eng)
    monkeypatch.setattr(main, "SessionLocal", Session)

    def _session():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[db.get_session] = _session
    with TestClient(main.app) as c:
        yield c
    main.app.dependency_overrides.clear()
    eng.dispose()


def acct_id(client, path: str) -> int:
    for a in client.get("/api/accounts/flat").json():
        if a["path"] == path:
            return a["id"]
    raise KeyError(path)


def new_account(client, parent_path: str, name: str, kind: str = "bank", **kw) -> int:
    r = client.post("/api/accounts", json={"name": name, "parent_id": acct_id(client, parent_path), "kind": kind, **kw})
    assert r.status_code == 200, r.text
    return r.json()["id"]


os.environ.setdefault("KANAK_TESTING", "1")
