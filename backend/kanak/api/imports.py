import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import activity, importer, vault
from ..db import get_session
from ..formats.engine import norm
from ..models import Account, Activity, ImportBatch, StatementFormat, utcnow
from ..money import guess_date_format, parse_date
from ..readers import ReadError, WrongPassword

router = APIRouter(tags=["imports"])

MAX_BYTES = 15 * 1024 * 1024


class PreviewIn(BaseModel):
    account_id: int
    format_id: int


def _batch(s: Session, bid: int) -> ImportBatch:
    b = s.get(ImportBatch, bid)
    if not b:
        raise HTTPException(404, "Import not found")
    return b


def _summary(b: ImportBatch, accounts: dict) -> dict:
    return {"id": b.id, "status": b.status, "filename": b.filename, "file_kind": b.file_kind,
            "account_id": b.account_id, "account": accounts.get(b.account_id), "format_id": b.format_id,
            "period_from": b.period_from.isoformat() if b.period_from else None,
            "period_to": b.period_to.isoformat() if b.period_to else None,
            "rows_found": b.rows_found, "rows_new": b.rows_new, "rows_duplicate": b.rows_duplicate,
            "checks": b.checks or [], "created_at": b.created_at.isoformat(),
            "committed_at": b.committed_at.isoformat() if b.committed_at else None}


class SavedPasswordWrong(ReadError):
    code = "saved_password_wrong"


@router.post("/imports")
async def upload(file: UploadFile = File(...), password: str | None = Form(None), account_id: int | None = Form(None),
                 remember: bool = Form(False), s: Session = Depends(get_session)):
    """Read an uploaded statement. For a password-protected file, a password typed now wins;
    otherwise the password saved on the chosen account (if any) is tried."""
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File is larger than 15 MB")
    name = file.filename or "statement"
    acc = s.get(Account, account_id) if account_id else None
    saved = vault.decrypt(acc.file_password) if acc and acc.file_password and not password else None
    used_saved = False
    if saved:
        try:
            batch, encrypted = importer.inspect(s, name, data, saved)
            used_saved = encrypted
        except WrongPassword:
            raise SavedPasswordWrong(f"The password saved for {acc.name} didn't open this file. "
                                     "If the bank changed it, enter the new one.") from None
    else:
        batch, encrypted = importer.inspect(s, name, data, password or None)
        if encrypted and password and acc and remember and not acc.is_group:
            acc.file_password = vault.encrypt(password)
            s.commit()
    prev = importer.previous_import(s, batch)
    return {"batch_id": batch.id, "file_kind": batch.file_kind, "filename": batch.filename,
            "password_protected": encrypted, "used_saved_password": used_saved,
            "password_saved": bool(acc and acc.file_password),
            "detections": importer.detections(s, batch), "grid": importer.grid_preview(batch),
            "already_imported": {"batch_id": prev.id, "date": prev.committed_at.isoformat()} if prev else None}


@router.get("/imports")
def list_imports(s: Session = Depends(get_session)):
    accounts = {a.id: a.name for a in s.scalars(select(Account))}
    rows = s.scalars(select(ImportBatch).where(ImportBatch.status.in_(("committed", "undone"))).order_by(ImportBatch.id.desc()))
    return [_summary(b, accounts) for b in rows]


@router.get("/imports/{bid}")
def get_import(bid: int, s: Session = Depends(get_session)):
    b = _batch(s, bid)
    accounts = {a.id: a.name for a in s.scalars(select(Account))}
    return {**_summary(b, accounts), "preview": b.preview}


@router.get("/imports/{bid}/grid")
def grid(bid: int, s: Session = Depends(get_session)):
    return importer.grid_preview(_batch(s, bid))


@router.post("/imports/{bid}/preview")
def preview(bid: int, body: PreviewIn, s: Session = Depends(get_session)):
    b = _batch(s, bid)
    if b.status in ("committed", "undone"):
        raise HTTPException(400, "This import is already finished")
    acc = s.get(Account, body.account_id)
    fmt = s.get(StatementFormat, body.format_id)
    if not acc or acc.is_group:
        raise HTTPException(400, "Pick a bank or card account")
    if not fmt:
        raise HTTPException(400, "Pick a format")
    try:
        return importer.build_preview(s, b, acc, fmt)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/imports/{bid}/commit")
def commit(bid: int, response: Response, s: Session = Depends(get_session)):
    batch = _batch(s, bid)
    res = importer.commit(s, batch)
    acc = s.get(Account, batch.account_id)
    period = (f"{batch.period_from:%d %b %Y} – {batch.period_to:%d %b %Y}" if batch.period_from and batch.period_to else "")
    act = activity.log_import(s, batch, f"Imported {res['imported']} rows into {acc.name if acc else 'an account'}",
                              [d for d in (batch.filename, period, f"{res['duplicates_skipped']} already there, skipped"
                                           if res.get("duplicates_skipped") else "") if d])
    response.headers.update(activity.header(act))
    return res


@router.post("/imports/{bid}/undo")
def undo(bid: int, s: Session = Depends(get_session)):
    batch = _batch(s, bid)
    res = importer.undo(s, batch)
    # the import's own history entry can't be undone any more; record the undo itself
    for act in s.scalars(select(Activity).where(Activity.kind == "import", Activity.undone_at.is_(None))):
        if (act.data or {}).get("batch_id") == batch.id:
            act.undone_at = utcnow()
    acc = s.get(Account, batch.account_id)
    activity.log_import(s, batch, f"Import undone: {acc.name if acc else 'account'}", [batch.filename], undoable=False)
    return res


@router.delete("/imports/{bid}")
def discard(bid: int, s: Session = Depends(get_session)):
    b = _batch(s, bid)
    if b.status in ("committed",):
        raise HTTPException(400, "Undo a committed import instead")
    s.delete(b)
    s.commit()
    return {"ok": True}


FIELD_PATTERNS = [
    ("date", r"^(txn |transaction |tran )?date$|^date"),
    ("description", r"narration|details|description|particulars|remarks"),
    ("ref", r"ref|chq|cheque|utr"),
    ("debit", r"debit|withdrawal|^dr$|paid out"),
    ("credit", r"credit|deposit|^cr$|paid in"),
    ("balance", r"balance"),
    ("drcr", r"^(dr ?/ ?cr|cr ?/ ?dr|type)$"),
    ("amount", r"amount"),
]


@router.get("/imports/{bid}/suggest")
def suggest(bid: int, s: Session = Depends(get_session)):
    """Best guesses for the mapping wizard: header row, column roles, date format, amount style."""
    b = _batch(s, bid)
    best = None
    for si, g in enumerate(b.grid or []):
        rows = g["rows"]
        for ri, row in enumerate(rows[:80]):
            texts = [c for c in row if isinstance(c, str) and c.strip() and not parse_date(c)]
            if len(texts) < 3:
                continue
            below = rows[ri + 1: ri + 6]
            date_cols = [ci for ci in range(len(row)) if sum(1 for r in below if ci < len(r) and parse_date(r[ci])) >= 2]
            score = len(texts) + (10 if date_cols else 0)
            if best is None or score > best[0]:
                best = (score, si, ri)
    if not best:
        return {"sheet": 0, "header_row": None, "columns": {}, "date_format": None, "amount_style": "debit_credit"}
    _, si, ri = best
    rows = b.grid[si]["rows"]
    header = ["" if c is None else str(c).strip() for c in rows[ri]]
    cols: dict[str, str] = {}
    for key, pat in FIELD_PATTERNS:
        for h in header:
            if h and h not in cols.values() and re.search(pat, norm(h)):
                if key == "date" and "value" in norm(h) and any("date" in norm(x) and "value" not in norm(x) for x in header):
                    continue
                cols[key] = h
                break
    style = "debit_credit" if ("debit" in cols or "credit" in cols) else ("amount_drcr_column" if "drcr" in cols else "signed")
    date_fmt = None
    if "date" in cols:
        ci = header.index(cols["date"])
        date_fmt = guess_date_format([r[ci] for r in rows[ri + 1: ri + 40] if ci < len(r)])
    return {"sheet": si, "header_row": ri + 1, "header": [h for h in header if h], "columns": cols,
            "date_format": date_fmt, "amount_style": style}
