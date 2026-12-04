from collections import Counter
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, selectinload

from .. import activity, ledger, transfers
from .. import rules as rules_mod
from ..db import get_session
from ..models import STATEMENT_KINDS, Account, Line, Payee, Rule, Transaction
from ..seed import system_account
from . import LineIn, account_labels, account_paths, parse_month, short_path

router = APIRouter(tags=["transactions"])


def txn_out(t: Transaction, paths: dict, rule_names: dict) -> dict:
    counters = [l for l in t.lines if not l.is_source]
    manual_total = sum(l.amount for l in t.lines if l.amount > 0) if not t.source_account_id else None
    return {
        "id": t.id, "date": t.date.isoformat(), "account_id": t.source_account_id,
        "account": short_path(paths[t.source_account_id]) if t.source_account_id else None,
        "payee_id": t.payee_id, "payee": t.payee.name if t.payee else None,
        "description": t.description, "raw_description": t.raw_description, "type_code": t.type_code,
        "ref": t.ref, "upi": t.upi,
        "amount": t.source_amount if t.source_account_id else manual_total,
        "is_manual": t.source_account_id is None,
        "statement_balance": t.statement_balance,
        "status": t.status, "categorized_by": t.categorized_by,
        "rule": rule_names.get(t.rule_id) if t.rule_id else None,
        "linked_to_id": t.linked_to_id, "batch_id": t.batch_id, "notes": t.notes, "opening_for": t.opening_for,
        "lines": [{"id": l.id, "account_id": l.account_id, "account": short_path(paths[l.account_id]),
                   "amount": l.amount, "memo": l.memo, "is_source": l.is_source} for l in t.lines],
        "counter_count": len(counters),
    }


def _rule_names(s: Session) -> dict:
    return {r.id: r.name for r in s.scalars(select(Rule))}


def _ids(v: str | None) -> list[int]:
    return [int(x) for x in (v or "").split(",") if x.strip().isdigit()]


def _with_children(s: Session, ids: list[int]) -> set[int]:
    """A group stands for every account under it: picking "Bank accounts" filters to all banks."""
    kids: dict[int, list[int]] = {}
    for a_id, parent in s.execute(select(Account.id, Account.parent_id)):
        kids.setdefault(parent, []).append(a_id)
    out, todo = set(), list(ids)
    while todo:
        a = todo.pop()
        if a not in out:
            out.add(a)
            todo += kids.get(a, [])
    return out


def _paise(v: float | None) -> int | None:
    return None if v is None else int(round(abs(v) * 100))


@router.get("/transactions")
def list_txns(account_id: int | None = None, accounts: str | None = None, exclude_accounts: str | None = None,
              month: str | None = None,
              date_from: date | None = None, date_to: date | None = None, status: str | None = None,
              q: str | None = None, payee_id: int | None = None, category_id: int | None = None,
              categories: str | None = None, direction: str | None = None,
              min_amount: float | None = None, max_amount: float | None = None,
              batch_id: int | None = None, limit: int = 100, offset: int = 0, ids_only: bool = False,
              sort: str = "date", order: str | None = None,
              s: Session = Depends(get_session)):
    """`accounts` (comma-separated ids, groups include everything under them) shows entries touching any of
    them, seen from their side. `direction` and the amount limits use that same amount: what went into or
    out of the chosen accounts, or with none chosen, the statement amount (manual entries: the money
    account's side). `exclude_accounts` hides every entry that touches any of those (and what is under them).
    `ids_only` returns just the ids of every match (no paging), to select them all at once.
    `sort` is date, account, payee, category or amount; `order` is asc or desc (dates and amounts start
    newest / largest first, names A to Z). Each column sorts on what the list shows in it."""
    query = select(Transaction).options(selectinload(Transaction.lines), selectinload(Transaction.payee))
    if batch_id:
        query = query.where(Transaction.batch_id == batch_id)
    chosen = _with_children(s, _ids(accounts) + ([account_id] if account_id else []))
    if chosen:
        # the amount from the chosen accounts' side; a transfer between two of them nets to zero
        amt = (select(func.sum(Line.amount)).where(Line.transaction_id == Transaction.id, Line.account_id.in_(chosen))
               .correlate(Transaction).scalar_subquery())
        query = query.where(Transaction.id.in_(select(Line.transaction_id).where(Line.account_id.in_(chosen))))
    else:
        own = (select(func.sum(Line.amount)).join(Account, Account.id == Line.account_id)
               .where(Line.transaction_id == Transaction.id, Account.kind.in_(STATEMENT_KINDS + ("cash",)))
               .correlate(Transaction).scalar_subquery())
        amt = case((Transaction.source_account_id.is_not(None), Transaction.source_amount), else_=own)
    # an opening balance isn't something that happened: listed only when you look at Opening balances itself
    if system_account(s, "Opening balances").id not in chosen:
        query = query.where(Transaction.opening_for.is_(None))
    left_out = _with_children(s, _ids(exclude_accounts))
    if left_out:
        query = query.where(Transaction.id.not_in(select(Line.transaction_id).where(Line.account_id.in_(left_out))))
    cats = _with_children(s, _ids(categories) + ([category_id] if category_id else []))
    if cats:
        query = query.where(Transaction.id.in_(select(Line.transaction_id).where(Line.account_id.in_(cats), Line.is_source.is_(False))))
    rng = parse_month(month)
    if rng:
        query = query.where(Transaction.date >= rng[0], Transaction.date <= rng[1])
    if date_from:
        query = query.where(Transaction.date >= date_from)
    if date_to:
        query = query.where(Transaction.date <= date_to)
    if direction == "in":
        query = query.where(amt > 0)
    elif direction == "out":
        query = query.where(amt < 0)
    lo, hi = _paise(min_amount), _paise(max_amount)
    if lo is not None:
        query = query.where(func.abs(amt) >= lo)
    if hi is not None:
        query = query.where(func.abs(amt) <= hi)
    if status == "review":
        query = query.where(Transaction.status.in_(("uncategorized", "transfer_pending")))
    elif status == "split":
        sub = (select(Line.transaction_id).where(Line.is_source.is_(False)).group_by(Line.transaction_id)
               .having(func.count() > 1))
        query = query.where(Transaction.id.in_(sub))
    elif status:
        query = query.where(Transaction.status == status)
    else:
        query = query.where(Transaction.status != "linked")
    if payee_id:
        query = query.where(Transaction.payee_id == payee_id)
    if q:
        like = f"%{q.strip()}%"
        payee_ids = select(Payee.id).where(Payee.name.ilike(like))
        cond = [Transaction.description.ilike(like), Transaction.raw_description.ilike(like), Transaction.payee_id.in_(payee_ids),
                Transaction.notes.ilike(like)]
        # an amount matches either way round (₹1,000 finds −₹1,000), and any line of the entry, so manual
        # entries (which have no statement amount) and a share of a split are found too
        digits = "".join(ch for ch in q if ch not in ",₹ +-−")
        try:
            paise = int(round(float(digits) * 100))
            cond.append(func.abs(Transaction.source_amount) == paise)
            cond.append(Transaction.id.in_(select(Line.transaction_id).where(func.abs(Line.amount) == paise)))
        except ValueError:
            pass
        query = query.where(or_(*cond))
    sums = query.with_only_columns(amt.label("amt")).order_by(None).subquery()
    total, money_in, money_out = s.execute(select(
        func.count(), func.coalesce(func.sum(case((sums.c.amt > 0, sums.c.amt))), 0),
        func.coalesce(func.sum(case((sums.c.amt < 0, sums.c.amt))), 0))).one()
    if ids_only:
        return {"total": total, "ids": list(s.scalars(query.with_only_columns(Transaction.id).order_by(None)))}
    rows = s.scalars(query.order_by(*_sort_keys(s, sort, order, amt, chosen))
                     .limit(min(limit, 500)).offset(offset))
    paths, names = account_paths(s), _rule_names(s)
    items = []
    for t in rows:
        out = txn_out(t, paths, names)
        if chosen and t.source_account_id not in chosen:
            out["seen_from"] = _seen_from(t, chosen, paths)
        items.append(out)
    return {"total": total, "money_in": money_in, "money_out": money_out, "items": items}


SORTS = ("date", "account", "payee", "category", "amount")
MONEY_KINDS = STATEMENT_KINDS + ("cash",)


def _sort_keys(s: Session, sort: str, order: str | None, amt, chosen: set[int]) -> list:
    """ORDER BY for the list. Every sort ends on date, newest first, so rows that tie stay in a steady order
    and "Load more" pages never repeat or skip a row."""
    if sort not in SORTS:
        raise HTTPException(422, f"sort must be one of: {', '.join(SORTS)}")
    if order not in (None, "asc", "desc"):
        raise HTTPException(422, "order must be asc or desc")
    newest = [Transaction.date.desc(), Transaction.seq.desc(), Transaction.id.desc()]
    if sort == "date":
        return newest if order != "asc" else [Transaction.date.asc(), Transaction.seq.asc(), Transaction.id.asc()]

    # accounts sort by the path the list shows ("Food › Eating out"), A to Z: each account's place in that order
    labels = account_labels(s)
    rank = {a: i for i, a in enumerate(sorted(labels, key=lambda a: labels[a].lower()))}

    def first_name(*where):  # the first, A to Z, among an entry's lines that match `where`
        return (select(func.min(case(rank, value=Line.account_id))).join(Account, Account.id == Line.account_id)
                .where(Line.transaction_id == Transaction.id, *where).correlate(Transaction).scalar_subquery())

    if sort == "amount":
        key = amt
    elif sort == "payee":
        payee = select(Payee.name).where(Payee.id == Transaction.payee_id).correlate(Transaction).scalar_subquery()
        key = func.lower(func.coalesce(payee, Transaction.description))
    elif sort == "account":
        # the account the row shows: one of the chosen accounts, else the statement's, else (manual) the money side
        if chosen:
            key = first_name(Line.account_id.in_(chosen))
        else:
            key = func.coalesce(case(rank, value=Transaction.source_account_id), first_name(Account.kind.in_(MONEY_KINDS)))
    else:  # category: the other side of the entry (a split sorts by its first category)
        if chosen:
            key = first_name(Line.account_id.not_in(chosen))
        else:
            key = first_name(Line.is_source.is_(False),
                             or_(Transaction.source_account_id.is_not(None), Account.kind.not_in(MONEY_KINDS)))
    desc = order == "desc" if order else sort == "amount"
    return [(key.desc() if desc else key.asc()).nulls_last(), *newest]


def _seen_from(t: Transaction, chosen: set[int], paths: dict) -> dict:
    """The same entry from the filtered accounts' side: a card payment from SBI, listed under the card,
    is money in for the card (+₹1,000), not SBI's −₹1,000."""
    mine = [l for l in t.lines if l.account_id in chosen]
    return {"account_id": mine[0].account_id, "account_ids": sorted({l.account_id for l in mine}),
            "account": short_path(paths[mine[0].account_id]),
            "amount": sum(l.amount for l in mine),
            "from": short_path(paths[t.source_account_id]) if t.source_account_id else None}


@router.get("/transactions/{tid}")
def get_txn(tid: int, s: Session = Depends(get_session)):
    t = s.get(Transaction, tid)
    if not t:
        raise HTTPException(404, "Transaction not found")
    return txn_out(t, account_paths(s), _rule_names(s))


class NoteIn(BaseModel):
    notes: str | None = None


@router.patch("/transactions/{tid}")
def set_note(tid: int, body: NoteIn, response: Response, s: Session = Depends(get_session)):
    """Your own note on any entry, e.g. why it went to this account. Blank removes it."""
    with activity.tracked(s, response, "Note changed") as _t:
        t = s.get(Transaction, tid)
        if not t:
            raise HTTPException(404, "Transaction not found")
        had = t.notes
        t.notes = (body.notes or "").strip() or None
        _t.title = "Note removed" if not t.notes else "Note added" if not had else "Note changed"
        s.commit()
        return txn_out(t, account_paths(s), _rule_names(s))


class LinesIn(BaseModel):
    lines: list[LineIn]
    create_rule: bool = False


def _rule_from(s: Session, t: Transaction, counters: list[tuple[int, int]]) -> Rule | None:
    if not t.payee or not t.source_account_id:
        return None
    total = sum(a for _, a in counters) or 1
    if len(counters) == 1:
        action = {"type": "category", "account_id": counters[0][0]}
    else:
        action = {"type": "split", "lines": [{"account_id": a, "percent": round(100 * amt / total, 4)} for a, amt in counters]}
    r = Rule(name=f"{t.payee.name}", priority=(s.scalar(select(func.max(Rule.priority))) or 0) + 10, match="all",
             conditions=[{"field": "payee", "op": "equals", "value": t.payee.name}], action=action)
    s.add(r)
    return r


@router.put("/transactions/{tid}/lines")
def set_lines(tid: int, body: LinesIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Categorized") as _t:
        t = s.get(Transaction, tid)
        if not t:
            raise HTTPException(404, "Transaction not found")
        if t.status == "linked":
            raise HTTPException(400, "This row is linked to a transfer; unlink it first")
        counters = [(l.account_id, l.amount) for l in body.lines if l.amount != 0]
        ledger.set_lines(s, t, counters, by="manual", memos=[l.memo for l in body.lines if l.amount != 0])
        if body.create_rule:
            _rule_from(s, t, counters)
        _t.title = ("Split" if len(counters) > 1 else "Categorized") + (" + rule added" if body.create_rule else "")
        s.commit()
        return txn_out(t, account_paths(s), _rule_names(s))


@router.post("/transactions/{tid}/reset")
def reset(tid: int, response: Response, s: Session = Depends(get_session)):
    """Forget the manual category and let rules decide again."""
    with activity.tracked(s, response, "Back to rules") as _t:
        t = s.get(Transaction, tid)
        if not t or not t.source_account_id:
            raise HTTPException(404, "Statement transaction not found")
        t.categorized_by = None
        ledger.auto_categorize(s, t)
        s.commit()
        return txn_out(t, account_paths(s), _rule_names(s))


class ManualIn(BaseModel):
    date: date
    description: str
    lines: list[LineIn]
    notes: str | None = None


@router.post("/transactions")
def create_manual(body: ManualIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Manual entry added") as _t:
        if len(body.lines) < 2:
            raise HTTPException(400, "A manual entry needs at least two lines (where it came from, and what it was for)")
        t = Transaction(date=body.date, description=body.description.strip(), raw_description="manual entry",
                        status="categorized", categorized_by="manual", notes=(body.notes or "").strip() or None)
        s.add(t)
        s.flush()
        ledger.set_lines(s, t, [(l.account_id, l.amount) for l in body.lines], by="manual",
                         memos=[l.memo for l in body.lines])
        s.commit()
        return txn_out(t, account_paths(s), _rule_names(s))


@router.put("/transactions/{tid}")
def update_manual(tid: int, body: ManualIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Manual entry edited") as _t:
        t = s.get(Transaction, tid)
        if not t or t.source_account_id:
            raise HTTPException(400, "Only manual entries can be edited this way")
        t.date, t.description = body.date, body.description.strip()
        if "notes" in body.model_fields_set:  # editing the entry without a note keeps the one it has
            t.notes = (body.notes or "").strip() or None
        ledger.set_lines(s, t, [(l.account_id, l.amount) for l in body.lines], by="manual",
                         memos=[l.memo for l in body.lines])
        s.commit()
        return txn_out(t, account_paths(s), _rule_names(s))


@router.delete("/transactions/{tid}")
def delete_manual(tid: int, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Manual entry deleted") as _t:
        t = s.get(Transaction, tid)
        if not t:
            raise HTTPException(404, "Transaction not found")
        if t.source_account_id:
            raise HTTPException(400, "Statement rows can't be deleted one by one; undo the import instead")
        if t.opening_for:
            raise HTTPException(400, "This is an account's opening balance; set it to zero in that account's settings instead")
        s.delete(t)
        s.commit()
        return {"ok": True}


class BulkIn(BaseModel):
    ids: list[int]
    account_id: int
    remember: bool = False


class IdsIn(BaseModel):
    ids: list[int]


def _counters(t: Transaction) -> list[Line]:
    return [l for l in t.lines if not l.is_source]


def _only_the_rest(t: Transaction, uncat: int) -> bool:
    """Picking a category for this changes only its Uncategorized part: a manual entry, or a split where some
    of it is already sorted out. The rest of it stays as it is."""
    counters = _counters(t)
    return any(l.account_id == uncat for l in counters) and (
        not t.source_account_id or any(l.account_id != uncat for l in counters))


def _left_alone(t: Transaction, uncat: int, account_id: int | None = None) -> bool:
    """A matched transfer, a manual entry with nothing left to sort out, or "move it to its own account"."""
    if t.status == "linked" or (account_id is not None and t.source_account_id == account_id):
        return True
    if not t.source_account_id:
        counters = _counters(t)
        return not any(l.account_id == uncat for l in counters) or (
            account_id is not None and any(l.account_id == account_id for l in counters))  # not onto its own side
    return False


@router.post("/transactions/categorize/preview")
def bulk_categorize_preview(body: IdsIn, s: Session = Depends(get_session)):
    """What categorizing these at once would do, before doing it: how many change, how many are left as they
    are (manual entries and matched transfers), and how many are splits that would become one category."""
    uncat = ledger.uncategorized_id(s)
    rows = list(s.scalars(select(Transaction).options(selectinload(Transaction.lines)).where(Transaction.id.in_(body.ids))))
    alone = [t for t in rows if _left_alone(t, uncat)]
    splits = [t for t in rows if t not in alone and not _only_the_rest(t, uncat) and len(_counters(t)) > 1]
    return {"count": len(rows), "left_alone": len(alone), "splits": len(splits)}


@router.post("/transactions/categorize")
def bulk_categorize(body: BulkIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Categorized") as _t:
        done, skipped, payees_seen = 0, 0, set()
        uncat = ledger.uncategorized_id(s)
        for t in s.scalars(select(Transaction).where(Transaction.id.in_(body.ids))):
            if _left_alone(t, uncat, body.account_id):
                skipped += 1
                continue
            if _only_the_rest(t, uncat):
                # only what's in Uncategorized moves; the lines already sorted out keep their accounts and memos
                kept = [l for l in _counters(t) if l.account_id != uncat]
                rest = sum(l.amount for l in _counters(t) if l.account_id == uncat)
                lines = [(l.account_id, l.amount) for l in kept]
                memos = [l.memo for l in kept]
                same = next((i for i, (a, _) in enumerate(lines) if a == body.account_id), None)
                if same is None:
                    lines.append((body.account_id, rest))
                    memos.append(None)
                else:  # already one of its categories: that line takes the rest too
                    lines[same] = (body.account_id, lines[same][1] + rest)
                ledger.set_lines(s, t, lines, by="manual", memos=memos)
                done += 1
                continue
            ledger.set_lines(s, t, [(body.account_id, -t.source_amount)], by="manual")
            done += 1
            if body.remember and t.payee_id and t.payee_id not in payees_seen:
                payees_seen.add(t.payee_id)
                _rule_from(s, t, [(body.account_id, -t.source_amount)])
        if body.remember:
            _t.title = "Categorized + rule added"
        s.commit()
        return {"updated": done, "skipped": skipped, "rules_created": len(payees_seen)}


@router.get("/review/groups")
def review_groups(s: Session = Depends(get_session)):
    """Uncategorized rows grouped by payee, biggest groups first, with a suggestion from history."""
    rows = list(s.scalars(select(Transaction).options(selectinload(Transaction.payee), selectinload(Transaction.lines))
                          .where(Transaction.status.in_(("uncategorized", "transfer_pending")))))
    uncat = system_account(s, "Uncategorized").id
    groups: dict = {}
    for t in rows:
        key = t.payee_id or f"t{t.id}"
        g = groups.setdefault(key, {"payee_id": t.payee_id, "payee": t.payee.name if t.payee else t.description[:40],
                                    "ids": [], "total": 0, "count": 0, "transfer_pending": False, "examples": []})
        g["ids"].append(t.id)
        # only the part still to sort out, as money in or out (the whole row, unless part of it is categorized
        # already or it is a manual entry with no statement side)
        g["total"] -= sum(l.amount for l in t.lines if l.account_id == uncat)
        g["count"] += 1
        g["transfer_pending"] |= t.status == "transfer_pending"
        if len(g["examples"]) < 2:
            g["examples"].append(t.description)
    paths = account_paths(s)
    payee_ids = [g["payee_id"] for g in groups.values() if g["payee_id"]]
    history: dict[int, Counter] = {}
    if payee_ids:
        q = (select(Transaction.payee_id, Line.account_id).join(Line, Line.transaction_id == Transaction.id)
             .where(Transaction.payee_id.in_(payee_ids), Line.is_source.is_(False), Line.account_id != uncat,
                    Transaction.status.in_(("categorized", "transfer"))))
        for pid, acc in s.execute(q):
            history.setdefault(pid, Counter())[acc] += 1
    out = []
    for g in groups.values():
        h = history.get(g["payee_id"])
        if h:
            acc, n = h.most_common(1)[0]
            g["suggestion"] = {"account_id": acc, "account": short_path(paths[acc]), "times": n, "of": sum(h.values())}
        else:
            g["suggestion"] = None
        out.append(g)
    out.sort(key=lambda g: (-g["count"], -abs(g["total"])))
    return out


@router.post("/transactions/{tid}/unlink")
def unlink(tid: int, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Transfer unlinked") as _t:
        t = s.get(Transaction, tid)
        if not t:
            raise HTTPException(404, "Transaction not found")
        transfers.unlink(s, t)
        return {"ok": True}


@router.post("/rules/apply")
def reapply_rules(response: Response, s: Session = Depends(get_session)):
    """Re-run rules over everything that wasn't categorized by hand."""
    with activity.tracked(s, response, "Rules re-applied") as _t:
        active = rules_mod.active_rules(s)
        for r in active:
            r.hit_count = 0
        counts: Counter = Counter()
        q = select(Transaction).where(Transaction.source_account_id.is_not(None), Transaction.status != "linked",
                                      or_(Transaction.categorized_by.is_(None), Transaction.categorized_by != "manual"))
        for t in s.scalars(q):
            counts[ledger.auto_categorize(s, t, active)] += 1
        s.commit()
        return dict(counts)


# ----- transfers -----

class PairIn(BaseModel):
    a_id: int
    b_id: int


@router.get("/transfers/suggestions")
def transfer_suggestions(s: Session = Depends(get_session)):
    return transfers.suggestions(s)


@router.post("/transfers/confirm")
def transfer_confirm(body: PairIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Transfer confirmed") as _t:
        keep = transfers.confirm(s, body.a_id, body.b_id)
        return {"kept_id": keep.id}


@router.post("/transfers/reject")
def transfer_reject(body: PairIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Not a transfer") as _t:
        transfers.reject(s, body.a_id, body.b_id)
        return {"ok": True}

