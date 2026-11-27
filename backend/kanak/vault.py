"""Encrypts saved statement passwords (Fernet: AES-128-CBC + HMAC-SHA256).

The key comes from KANAK_SECRET_KEY, or else a key file created on first use
(KANAK_KEY_FILE, default: next to the SQLite database, e.g. /data/kanak.key).
The database alone is not enough to read the passwords; keep the key file safe
and include it in backups, or saved passwords will simply need re-entering.
"""
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import db

_fernet: Fernet | None = None


def _key_file() -> Path:
    if os.environ.get("KANAK_KEY_FILE"):
        return Path(os.environ["KANAK_KEY_FILE"])
    url = db.DATABASE_URL
    if url.startswith("sqlite:///"):
        return Path(url.removeprefix("sqlite:///")).with_name("kanak.key")
    return Path(__file__).resolve().parent.parent / "kanak.key"


def _get() -> Fernet:
    global _fernet
    if _fernet is None:
        key = os.environ.get("KANAK_SECRET_KEY", "").encode()
        if not key:
            path = _key_file()
            if path.exists():
                key = path.read_bytes().strip()
            else:
                key = Fernet.generate_key()
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(key)
                try:
                    path.chmod(0o600)
                except OSError:
                    pass
        _fernet = Fernet(key)
    return _fernet


def encrypt(text: str) -> str:
    return _get().encrypt(text.encode()).decode()


def decrypt(token: str) -> str | None:
    """None if the key changed or the value is damaged; the user is then asked again."""
    try:
        return _get().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None
