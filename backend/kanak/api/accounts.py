from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .. import reports
from ..db import get_session
from ..models import ACCOUNT_KINDS, Account, ImportBatch, Line, Payee, Transaction
from . import account_paths

router = APIRouter(tags=["accounts"])


class AccountIn(BaseModel):
    name: str
    parent_id: int
    is_group: bool = False
    kind: str | None = None
    last4: str | None = None
    opening_balance: int = 0
    opening_date: date | None = None


class AccountPatch(BaseModel):
    name: str | None = None
    parent_id: int | None = None
    last4: str | None = None
    opening_balance: int | None = None
    opening_date: date | None = None
    archived: bool | None = None
    kind: str | None = None
    forget_file_password: bool = False


@router.get("/accounts")
def tree(month: str | None = None, include_archived: bool = False, s: Session = Depends(get_session)):
    return reports.account_tree(s, month, include_archived)


@router.get("/accounts/flat")
def flat(s: Session = Depends(get_session)):
    paths = account_paths(s)
    # When something was last assigned to each account (not the transaction's date: categorizing an
    # old statement today makes those accounts recent), so pickers can put recently used ones first
    last_used = dict(s.execute(select(Line.account_id, func.max(Line.created_at)).group_by(Line.account_id)).all())
    out = []
    for a in s.scalars(select(Account).order_by(Account.root_type, Account.sort_order, Account.id)):
        used = last_used.get(a.id)
        out.append({"id": a.id, "name": a.name, "path": paths[a.id], "parent_id": a.parent_id, "root_type": a.root_type,
                    "kind": a.kind, "is_group": a.is_group, "system": a.system, "archived": a.archived, "last4": a.last4,
                    "has_file_password": bool(a.file_password), "last_used": used.isoformat() if used else None})
    order = {"asset": 0, "liability": 1, "income": 2, "expense": 3, "equity": 4}
    out.sort(key=lambda x: (order[x["root_type"]], x["path"].lower()))
    return out


def _check_parent(s: Session, parent_id: int) -> Account:
    parent = s.get(Account, parent_id)
    if not parent:
        raise HTTPException(404, "Parent group not found")
    if not parent.is_group:
        raise HTTPException(400, "Accounts can only be created inside a group")
    return parent


@router.post("/accounts")
def create(body: AccountIn, s: Session = Depends(get_session)):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "Name is required")
    parent = _check_parent(s, body.parent_id)
    if s.scalars(select(Account).where(Account.parent_id == parent.id, func.lower(Account.name) == name.lower())).first():
        raise HTTPException(400, f"“{name}” already exists in {parent.name}")
    kind = "group" if body.is_group else (body.kind or ("category" if parent.root_type in ("income", "expense", "equity") else "category"))
    if kind not in ACCOUNT_KINDS or kind == "system":
        raise HTTPException(400, f"Unknown account kind {kind}")
    if kind == "person" and parent.root_type != "asset":
        raise HTTPException(400, "People belong under Assets")
    acc = Account(name=name, parent_id=parent.id, root_type=parent.root_type, kind=kind, is_group=body.is_group,
                  last4=(body.last4 or None), opening_balance=body.opening_balance, opening_date=body.opening_date,
                  sort_order=(s.scalar(select(func.max(Account.sort_order)).where(Account.parent_id == parent.id)) or 0) + 1)
    s.add(acc)
    s.commit()
    return {"id": acc.id}


@router.patch("/accounts/{acc_id}")
def update_account(acc_id: int, body: AccountPatch, s: Session = Depends(get_session)):
    acc = s.get(Account, acc_id)
    if not acc:
        raise HTTPException(404, "Account not found")
    if acc.system and acc.parent_id is None and (body.name or body.parent_id or body.archived):
        raise HTTPException(400, "The five top-level types are fixed")
    if acc.system and (body.archived or body.parent_id):
        raise HTTPException(400, "System accounts cannot be moved or archived")
    if body.name is not None and body.name.strip():
        acc.name = body.name.strip()
    if body.parent_id is not None and body.parent_id != acc.parent_id:
        parent = _check_parent(s, body.parent_id)
        if parent.root_type != acc.root_type:
            raise HTTPException(400, "An account can only move within its own top-level type")
        x = parent
        while x is not None:
            if x.id == acc.id:
                raise HTTPException(400, "A group cannot be moved inside itself")
            x = x.parent
        acc.parent_id = parent.id
    if body.last4 is not None:
        acc.last4 = body.last4 or None
    if body.opening_balance is not None:
        acc.opening_balance = body.opening_balance
    if body.opening_date is not None:
        acc.opening_date = body.opening_date
    if body.kind is not None and not acc.is_group and not acc.system:
        acc.kind = body.kind
    if body.archived is not None:
        acc.archived = body.archived
    if body.forget_file_password:
        acc.file_password = None
    s.commit()
    return {"ok": True}


@router.delete("/accounts/{acc_id}")
def delete_account(acc_id: int, s: Session = Depends(get_session)):
    acc = s.get(Account, acc_id)
    if not acc:
        raise HTTPException(404, "Account not found")
    if acc.system:
        raise HTTPException(400, "System accounts cannot be deleted")
    if s.scalars(select(Account.id).where(Account.parent_id == acc.id).limit(1)).first():
        raise HTTPException(409, "This group is not empty")
    used = s.scalars(select(Line.id).where(Line.account_id == acc.id).limit(1)).first() or \
        s.scalars(select(Transaction.id).where(Transaction.source_account_id == acc.id).limit(1)).first()
    if used:
        raise HTTPException(409, "This account has transactions; archive it instead")
    s.execute(update(ImportBatch).where(ImportBatch.account_id == acc.id).values(account_id=None))
    s.execute(update(Payee).where(Payee.account_id == acc.id).values(account_id=None))
    s.delete(acc)
    s.commit()
    return {"ok": True}
