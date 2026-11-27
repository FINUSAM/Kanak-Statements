import copy
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_session
from ..formats import engine, validate_spec
from ..importer import _sheets
from ..models import Account, ImportBatch, StatementFormat

router = APIRouter(tags=["formats"])


class FormatIn(BaseModel):
    name: str
    spec: dict


class FormatTest(BaseModel):
    batch_id: int
    spec: dict


def _out(f: StatementFormat, used_by: list[str] | None = None) -> dict:
    return {"id": f.id, "key": f.key, "version": f.version, "name": f.name, "builtin": f.builtin,
            "bank": f.spec.get("bank"), "account_kind": f.spec.get("account_kind"), "notes": f.spec.get("notes"),
            "spec": f.spec, "used_by": used_by or []}


@router.get("/formats")
def list_formats(s: Session = Depends(get_session)):
    used: dict[int, list[str]] = {}
    for a in s.scalars(select(Account).where(Account.default_format_id.is_not(None))):
        used.setdefault(a.default_format_id, []).append(a.name)
    rows = list(s.scalars(select(StatementFormat).order_by(StatementFormat.builtin.desc(), StatementFormat.name, StatementFormat.version.desc())))
    return [_out(f, used.get(f.id)) for f in rows]


@router.get("/formats/{fid}")
def get_format(fid: int, s: Session = Depends(get_session)):
    f = s.get(StatementFormat, fid)
    if not f:
        raise HTTPException(404, "Format not found")
    return _out(f)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:60] or "custom"


def _save_custom(s: Session, name: str, spec: dict) -> StatementFormat:
    errs = validate_spec(spec)
    if errs:
        raise HTTPException(400, "; ".join(errs))
    key = "custom_" + _slug(name)
    version = 1
    while s.scalars(select(StatementFormat).where(StatementFormat.key == key, StatementFormat.version == version)).first():
        version += 1
    spec = {**spec, "key": key, "version": version, "name": name}
    f = StatementFormat(key=key, version=version, name=name, builtin=False, spec=spec)
    s.add(f)
    s.commit()
    return f


@router.post("/formats")
def create_format(body: FormatIn, s: Session = Depends(get_session)):
    return _out(_save_custom(s, body.name.strip() or "My format", body.spec))


@router.post("/formats/{fid}/duplicate")
def duplicate(fid: int, s: Session = Depends(get_session)):
    f = s.get(StatementFormat, fid)
    if not f:
        raise HTTPException(404, "Format not found")
    return _out(_save_custom(s, f"{f.name} (my copy)", copy.deepcopy(f.spec)))


@router.put("/formats/{fid}")
def update_format(fid: int, body: FormatIn, s: Session = Depends(get_session)):
    f = s.get(StatementFormat, fid)
    if not f:
        raise HTTPException(404, "Format not found")
    if f.builtin:
        raise HTTPException(400, "Built-in formats can't be edited. Duplicate it and edit the copy.")
    errs = validate_spec(body.spec)
    if errs:
        raise HTTPException(400, "; ".join(errs))
    f.name = body.name.strip() or f.name
    f.spec = {**body.spec, "key": f.key, "version": f.version, "name": f.name}
    s.commit()
    return _out(f)


@router.delete("/formats/{fid}")
def delete_format(fid: int, s: Session = Depends(get_session)):
    f = s.get(StatementFormat, fid)
    if not f:
        raise HTTPException(404, "Format not found")
    if f.builtin:
        raise HTTPException(400, "Built-in formats can't be deleted")
    if s.scalars(select(ImportBatch.id).where(ImportBatch.format_id == f.id, ImportBatch.status == "committed").limit(1)).first():
        raise HTTPException(409, "This format was used for imports, so it is kept for history")
    for a in s.scalars(select(Account).where(Account.default_format_id == f.id)):
        a.default_format_id = None
    for b in s.scalars(select(ImportBatch).where(ImportBatch.format_id == f.id)):
        b.format_id = None
    s.delete(f)
    s.commit()
    return {"ok": True}


@router.post("/formats/test")
def test_format(body: FormatTest, s: Session = Depends(get_session)):
    """Live preview for the mapping wizard: parse the uploaded file with an unsaved spec."""
    batch = s.get(ImportBatch, body.batch_id)
    if not batch:
        raise HTTPException(404, "Upload not found")
    errs = validate_spec(body.spec)
    if errs:
        return {"ok": False, "errors": errs}
    try:
        res = engine.parse(_sheets(batch), body.spec)
    except Exception as e:  # show any parsing problem to the user rather than a 500
        return {"ok": False, "errors": [str(e)]}
    return {"ok": True, "errors": [], "header_row": res.header_row, "rows_found": len(res.rows),
            "rows": res.rows[:25], "skipped_count": len(res.skipped), "skipped": res.skipped[:15],
            "meta": {k: v for k, v in res.meta.items() if k != "account_number"}, "summary": res.summary,
            "warnings": res.warnings, "reversed": res.reversed}
