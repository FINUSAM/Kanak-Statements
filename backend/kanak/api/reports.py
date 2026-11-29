from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import activity, payees as payees_mod
from .. import export, reports
from ..db import get_session
from ..models import Account, Payee
from ..seed import find_account_by_path

router = APIRouter(tags=["reports"])


@router.get("/dashboard")
def dashboard(month: str | None = None, s: Session = Depends(get_session)):
    return reports.dashboard(s, month)


@router.get("/people")
def people(s: Session = Depends(get_session)):
    rows = reports.people(s)
    aliases = {}
    for p in s.scalars(select(Payee).where(Payee.account_id.in_([r["id"] for r in rows]))):
        aliases.setdefault(p.account_id, []).extend({"id": a.id, "key": a.key, "payee_id": p.id} for a in p.aliases)
    for r in rows:
        r["aliases"] = aliases.get(r["id"], [])
    return rows


@router.get("/people/{acc_id}/history")
def history(acc_id: int, s: Session = Depends(get_session)):
    return reports.person_history(s, acc_id)


@router.get("/people/{acc_id}/export")
def export_ledger(acc_id: int, format: str = "xlsx", s: Session = Depends(get_session)):
    acc = s.get(Account, acc_id)
    if not acc or acc.kind != "person":
        raise HTTPException(404, "Person not found")
    if format not in ("xlsx", "csv"):
        raise HTTPException(400, "format must be xlsx or csv")
    data, name, media = export.person_ledger(s, acc, format)
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "-").replace('"', "")
    return Response(data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})



def _download(data: bytes, name: str, media: str) -> Response:
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "-").replace('"', "")
    return Response(data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})


@router.get("/accounts/{acc_id}/ledger")
def account_ledger(acc_id: int, date_from: date | None = None, date_to: date | None = None, s: Session = Depends(get_session)):
    """Opening balance, each entry with the balance after it, and the closing balance."""
    if not s.get(Account, acc_id):
        raise HTTPException(404, "Account not found")
    return reports.account_ledger(s, acc_id, date_from, date_to)


@router.get("/accounts/{acc_id}/ledger/export")
def export_account_ledger(acc_id: int, format: str = "xlsx", date_from: date | None = None, date_to: date | None = None,
                          s: Session = Depends(get_session)):
    acc = s.get(Account, acc_id)
    if not acc:
        raise HTTPException(404, "Account not found")
    if format not in ("xlsx", "csv"):
        raise HTTPException(400, "format must be xlsx or csv")
    return _download(*export.account_ledger(s, acc, format, date_from, date_to))

class PersonIn(BaseModel):
    name: str
    aliases: list[str] = []


@router.post("/people")
def add_person(body: PersonIn, s: Session = Depends(get_session)):
    group = find_account_by_path(s, "Assets/People")
    name = body.name.strip()
    if not group or not name:
        raise HTTPException(400, "Name is required")
    if s.scalars(select(Account).where(Account.parent_id == group.id, func.lower(Account.name) == name.lower())).first():
        raise HTTPException(400, f"{name} already exists")
    acc = Account(name=name, parent_id=group.id, root_type="asset", kind="person")
    s.add(acc)
    s.flush()
    payee = s.scalars(select(Payee).where(Payee.name == name)).first() or Payee(name=name)
    payee.account_id = acc.id
    s.add(payee)
    s.flush()
    for text in [name, *body.aliases]:
        if text.strip():
            payees_mod.add_alias(s, payee, text)
    s.commit()
    return {"id": acc.id, "payee_id": payee.id}


class PersonAlias(BaseModel):
    text: str


@router.post("/people/{acc_id}/aliases")
def person_alias(acc_id: int, body: PersonAlias, response: Response, s: Session = Depends(get_session)):
    """Bank lines with this name or UPI ID will go to this person automatically."""
    with activity.tracked(s, response, "Name/UPI added") as _t:
        acc = s.get(Account, acc_id)
        if not acc or acc.kind != "person":
            raise HTTPException(404, "Person not found")
        payee = s.scalars(select(Payee).where(Payee.account_id == acc.id)).first()
        if payee is None:
            payee = Payee(name=acc.name, account_id=acc.id)
            s.add(payee)
            s.flush()
        payees_mod.add_alias(s, payee, body.text)
        s.commit()
        return {"ok": True}
