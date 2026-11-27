"""Activity log with undo.

Every action that changes your data (categorizing, splitting, confirming or dismissing a transfer,
rules, payees, notes, manual entries) runs inside `tracked(...)`. It snapshots the tables those
actions can touch before and after, and stores only what changed: each changed row's state before
and after. That gives a readable history ("Bp2 petrol pump −₹200.00: Uncategorized → Fuel") and an
exact undo: put the "before" state back.

Undo is refused when something changed those rows afterwards (their current state is no longer the
"after" state), so undoing an old action can't silently wipe out newer work. Undo the newer one first.

Imports are logged too; undoing one runs the normal import undo.
"""
import json
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime
from urllib.parse import quote

from sqlalchemy import Date, DateTime, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import Activity, ImportBatch, Line, Payee, PayeeAlias, Rule, Transaction, TransferRejection, utcnow
from .money import fmt_inr

# Tables an action can change, in the order rows are re-inserted on undo (parents first)
TRACKED = [("payees", Payee), ("aliases", PayeeAlias), ("rules", Rule), ("txns", Transaction), ("rejections", TransferRejection)]
SKIP = {"rules": {"hit_count"}, "txns": {"created_at"}}  # counters that change on their own
MAX_DETAILS = 60


class UndoError(Exception):
    pass


def _plain(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v


def snapshot(s: Session) -> dict:
    s.flush()
    out: dict[str, dict[int, dict]] = {}
    for name, model in TRACKED:
        cols = [c for c in model.__table__.columns if c.name not in SKIP.get(name, set())]
        out[name] = {r.id: {c.name: _plain(r._mapping[c.name]) for c in cols} for r in s.execute(select(*cols))}
    lines = defaultdict(list)
    for tid, acc, amt, memo, src in s.execute(select(Line.transaction_id, Line.account_id, Line.amount, Line.memo, Line.is_source)
                                             .order_by(Line.id)):
        lines[tid].append([acc, amt, memo, bool(src)])
    for tid, row in out["txns"].items():
        row["lines"] = lines.get(tid, [])
    return out


def diff(before: dict, after: dict) -> dict:
    """{table: [[id, before_row_or_None, after_row_or_None], ...]} for rows that differ."""
    out = {}
    for name, _ in TRACKED:
        b, a = before[name], after[name]
        changed = [[i, b.get(i), a.get(i)] for i in sorted(set(b) | set(a)) if b.get(i) != a.get(i)]
        if changed:
            out[name] = changed
    return out


# ---------- describing a change in words ----------

def _names(s: Session) -> tuple[dict, dict]:
    from .api import account_paths, short_path
    paths = {i: short_path(p) for i, p in account_paths(s).items()}
    payees = dict(s.execute(select(Payee.id, Payee.name)).all())
    return paths, payees


def _txn_label(t: dict, payees: dict) -> str:
    who = payees.get(t.get("payee_id")) or t.get("description") or "entry"
    amt = t.get("source_amount") if t.get("source_account_id") else sum(l[1] for l in t.get("lines", []) if l[1] > 0)
    when = date.fromisoformat(t["date"]).strftime("%d %b") if t.get("date") else ""
    return f"{when} · {who} · {fmt_inr(amt)}"


def _txn_where(t: dict, paths: dict) -> str:
    if t.get("status") == "linked":
        return "joined into a transfer"
    counters = [l for l in t.get("lines", []) if not l[3]]
    if not counters:
        return "nothing"
    if len(counters) == 1:
        return paths.get(counters[0][0], "?")
    return " + ".join(f"{paths.get(a, '?')} {fmt_inr(abs(amt))}" for a, amt, _, _ in counters)


def describe(changes: dict, paths: dict, payees: dict, extra_payees: dict | None = None) -> list[str]:
    names = {**(extra_payees or {}), **payees}
    out = []
    for _, b, a in changes.get("txns", []):
        if b is None:
            out.append(f"Added {_txn_label(a, names)} → {_txn_where(a, paths)}")
        elif a is None:
            out.append(f"Deleted {_txn_label(b, names)} ({_txn_where(b, paths)})")
        else:
            parts = []
            wb, wa = _txn_where(b, paths), _txn_where(a, paths)
            if wb != wa:
                parts.append(f"{wb} → {wa}")
            if (b.get("notes") or "") != (a.get("notes") or ""):
                parts.append(f"note “{a['notes']}”" if a.get("notes") else "note removed")
            if b.get("payee_id") != a.get("payee_id"):
                parts.append(f"payee {names.get(b.get('payee_id'), '—')} → {names.get(a.get('payee_id'), '—')}")
            if not parts and (b.get("date"), b.get("description")) != (a.get("date"), a.get("description")):
                parts.append("date or description edited")
            if parts:
                out.append(f"{_txn_label(a, names)}: {'; '.join(parts)}")
    for _, b, a in changes.get("rules", []):
        if b is None:
            out.append(f"Rule added: {a['name']}")
        elif a is None:
            out.append(f"Rule removed: {b['name']}")
        elif {k: v for k, v in b.items() if k != "priority"} != {k: v for k, v in a.items() if k != "priority"}:
            out.append(f"Rule changed: {a['name']}")
    if any(b and a and b.get("priority") != a.get("priority") for _, b, a in changes.get("rules", [])) and not any(
            "Rule" in d for d in out):
        out.append("Rule order changed")
    for _, b, a in changes.get("payees", []):
        if b is None:
            out.append(f"Payee added: {a['name']}")
        elif a is None:
            out.append(f"Payee removed: {b['name']}")
        else:
            if b["name"] != a["name"]:
                out.append(f"Payee renamed: {b['name']} → {a['name']}")
            if b.get("account_id") != a.get("account_id"):
                out.append(f"{a['name']} now goes to {paths.get(a.get('account_id'), 'no default account')}")
    for _, b, a in changes.get("aliases", []):
        row = a or b
        who = names.get(row.get("payee_id"), "a payee")
        if b is None:
            out.append(f"Name/UPI added to {who}: {a['key'].lower()}")
        elif a is None:
            out.append(f"Name/UPI removed from {who}: {b['key'].lower()}")
    for _, b, a in changes.get("rejections", []):
        out.append("Transfer suggestion dismissed" if b is None else "Transfer suggestion shown again")
    if len(out) > MAX_DETAILS:
        out = out[:MAX_DETAILS] + [f"…and {len(out) - MAX_DETAILS} more"]
    return out


# ---------- recording ----------

class Tracker:
    def __init__(self, s: Session, title: str, kind: str):
        self.s, self.title, self.kind = s, title, kind
        self.before = snapshot(s)
        self.activity: Activity | None = None

    def finish(self) -> Activity | None:
        s = self.s
        changes = diff(self.before, snapshot(s))
        if not changes:
            s.commit()
            return None
        paths, payees = _names(s)
        gone = {i: b["name"] for i, b, a in changes.get("payees", []) if b and not a}
        details = describe(changes, paths, payees, gone)
        act = Activity(kind=self.kind, title=self.title, details=details or ["Changed"], data={"changes": changes})
        s.add(act)
        s.commit()
        self.activity = act
        return act


def header(act: Activity | None) -> dict:
    """Response header the app turns into an "Undo" pop-up."""
    if act is None:
        return {}
    n = len(act.details)
    first = act.details[0] + (f" (+{n - 1} more)" if n > 1 else "") if n else ""
    return {"X-Activity": quote(json.dumps({"id": act.id, "title": act.title, "detail": first}, ensure_ascii=False))}


@contextmanager
def tracked(s: Session, response, title: str, kind: str = "edit"):
    """with tracked(s, response, "Categorized") as t: ...change things... (t.title can be changed inside)."""
    t = Tracker(s, title, kind)
    yield t
    act = t.finish()
    if response is not None:
        response.headers.update(header(act))


def log_import(s: Session, batch: ImportBatch, title: str, details: list[str], undoable: bool = True) -> Activity:
    act = Activity(kind="import" if undoable else "import_undo", title=title, details=details,
                   data={"batch_id": batch.id} if undoable else {})
    s.add(act)
    s.commit()
    return act


# ---------- undo ----------

def _typed(model, row: dict) -> dict:
    out = {}
    for c in model.__table__.columns:
        if c.name not in row:
            continue
        v = row[c.name]
        if v is not None and isinstance(c.type, DateTime):
            v = datetime.fromisoformat(v)
        elif v is not None and isinstance(c.type, Date):
            v = date.fromisoformat(v)
        out[c.name] = v
    return out


def undo(s: Session, act: Activity) -> None:
    try:
        _undo(s, act)
    except IntegrityError:
        s.rollback()
        raise UndoError("Newer data depends on this change, so it can't be undone on its own.") from None


def _undo(s: Session, act: Activity) -> None:
    if act.undone_at is not None:
        raise UndoError("This was already undone")
    if act.kind == "import":
        from . import importer
        batch = s.get(ImportBatch, (act.data or {}).get("batch_id"))
        if batch is None or batch.status != "committed":
            raise UndoError("That import is no longer there to undo")
        importer.undo(s, batch)
        act.undone_at = utcnow()
        s.commit()
        return
    changes = (act.data or {}).get("changes")
    if not changes:
        raise UndoError("This can't be undone")

    # Only undo if nothing touched these rows since
    now = snapshot(s)
    paths, payees = _names(s)
    for name, _ in TRACKED:
        for i, b, a in changes.get(name, []):
            if now[name].get(i) != a:
                what = (_txn_label(a or b, payees) if name == "txns" else (a or b or {}).get("name") or name[:-1])
                raise UndoError(f"{what} was changed after this. Undo the later change first (see Activity).")

    models = dict(TRACKED)
    # 1. put back rows this action deleted, and restore rows it changed (parents first)
    links = []
    for name, model in TRACKED:
        for i, b, a in changes.get(name, []):
            if b is None:
                continue
            row = _typed(model, b)
            if name == "txns":
                links.append((i, row.pop("linked_to_id", None)))
                row["linked_to_id"] = None
            obj = s.get(model, i)
            if obj is None:
                obj = model(**row)
                s.add(obj)
            else:
                for k, v in row.items():
                    setattr(obj, k, v)
            s.flush()
            if name == "txns":
                obj.lines.clear()
                s.flush()
                for acc, amt, memo, src in b["lines"]:
                    obj.lines.append(Line(account_id=acc, amount=amt, memo=memo, is_source=src))
    s.flush()
    for i, linked in links:
        s.get(Transaction, i).linked_to_id = linked
    # 2. remove rows this action created (children first)
    for name, model in reversed(TRACKED):
        for i, b, a in changes.get(name, []):
            if b is None and (obj := s.get(models[name], i)) is not None:
                if name == "rules":
                    for t in s.scalars(select(Transaction).where(Transaction.rule_id == i)):
                        t.rule_id = None
                s.delete(obj)
                s.flush()
    act.undone_at = utcnow()
    s.commit()


def _utc(dt: datetime | None) -> str | None:
    return None if dt is None else dt.replace(tzinfo=None).isoformat(timespec="seconds") + "Z"


def out(act: Activity) -> dict:
    return {"id": act.id, "created_at": _utc(act.created_at), "kind": act.kind, "title": act.title,
            "details": act.details or [], "undone_at": _utc(act.undone_at),
            "undoable": act.undone_at is None and act.kind != "import_undo"}
