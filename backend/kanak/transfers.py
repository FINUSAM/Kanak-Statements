"""Find money that moved between your own accounts, so it isn't counted as income/spending."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ledger
from .models import Account, ImportBatch, Line, Transaction, TransferRejection

WINDOW_DAYS = 3
OPEN = ("uncategorized", "transfer_pending")
_UPI = re.compile(r"(?<![A-Za-z])UPI(?![A-Za-z])")


def _words(acc: Account) -> list[str]:
    ws = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", acc.name) if w.lower() not in ("savings", "account", "bank", "card", "credit")]
    if acc.last4:
        ws.append(acc.last4)
    return ws


def _says(text: str, word: str) -> bool:
    """The word on its own, so a bank code like "SBIN" doesn't count as the account "SBI"."""
    return re.search(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", text) is not None


def _payee_history(s: Session, payee_ids: set) -> tuple[dict, dict]:
    """For each payee: how many of its rows you confirmed as transfers, and where its other rows usually go."""
    from collections import Counter
    if not payee_ids:
        return {}, {}
    moved = Counter(s.scalars(select(Transaction.payee_id).where(Transaction.payee_id.in_(payee_ids),
                                                                 Transaction.status.in_(("transfer", "linked")))))
    usual: dict[int, Counter] = {}
    q = (select(Transaction.payee_id, Line.account_id).join(Line, Line.transaction_id == Transaction.id)
         .where(Transaction.payee_id.in_(payee_ids), Transaction.status == "categorized", Line.is_source.is_(False)))
    for pid, acc in s.execute(q):
        usual.setdefault(pid, Counter())[acc] += 1
    return moved, usual


def _level(good: list, bad: list) -> str:
    if good and not bad:
        return "likely"
    if bad and not good:
        return "unlikely"
    return "check"


def _summ(t: Transaction, labels: dict) -> dict:
    return {"id": t.id, "date": t.date.isoformat(), "account_id": t.source_account_id,
            "account": labels.get(t.source_account_id),
            "payee": t.payee.name if t.payee else None, "description": t.description,
            "amount": t.source_amount, "status": t.status}


def _card_dues(s: Session, accounts: dict) -> dict[int, set[int]]:
    """Card account -> the total due of each of its statements (paying exactly that is a strong hint)."""
    cards = [a.id for a in accounts.values() if a.kind == "credit_card"]
    out: dict[int, set[int]] = {}
    if not cards:
        return out
    for b in s.scalars(select(ImportBatch).where(ImportBatch.account_id.in_(cards), ImportBatch.status == "committed")):
        due = ((b.preview or {}).get("summary") or {}).get("due")
        if due:
            out.setdefault(b.account_id, set()).add(due)
    return out


def suggestions(s: Session) -> list[dict]:
    from .api import account_labels
    accounts = {a.id: a for a in s.scalars(select(Account))}
    labels = account_labels(s)
    rejected = {(r.a_id, r.b_id) for r in s.scalars(select(TransferRejection))}
    open_txns = list(s.scalars(select(Transaction).where(Transaction.status.in_(OPEN), Transaction.source_account_id.is_not(None))
                               .order_by(Transaction.date)))
    out, used = [], set()
    card_dues = _card_dues(s, accounts)
    moved, usual = _payee_history(s, {t.payee_id for t in open_txns if t.payee_id})
    names = {a.id: labels.get(a.id, a.name) for a in accounts.values()}

    # A) two open statement rows that mirror each other
    by_amount: dict[int, list[Transaction]] = {}
    for t in open_txns:
        by_amount.setdefault(t.source_amount, []).append(t)
    pairs = []
    for a in open_txns:
        if a.source_amount >= 0:
            continue
        for b in by_amount.get(-a.source_amount, []):
            if b.source_account_id == a.source_account_id or (a.id, b.id) in rejected or (b.id, a.id) in rejected:
                continue
            days = abs((a.date - b.date).days)
            if days > WINDOW_DAYS:
                continue
            score, reasons = 50, [f"Same amount, {('same day' if days == 0 else f'{days} day(s) apart')}"]
            good, bad = [], []  # evidence for and against: what makes a pair "likely" or "unlikely"
            if days == 0:
                score += 20
            for x, y in ((a, b), (b, a)):
                text = f"{x.description} {x.payee.name if x.payee else ''}".lower()
                hits = [w for w in _words(accounts[y.source_account_id]) if _says(text, w)]
                if hits:
                    good.append(f"“{hits[0]}” appears in the {labels[x.source_account_id]} description")
                    break
            for x in (a, b):  # money going INTO a card that equals one of its bills
                if x.source_amount > 0 and abs(x.source_amount) in card_dues.get(x.source_account_id, ()):
                    good.append(f"Pays the full amount due on {labels[x.source_account_id]}")
                    break
            if "transfer_pending" in (a.status, b.status):
                good.append("A rule marked this as a transfer")
            for x in (a, b):
                if x.payee_id and moved.get(x.payee_id):
                    good.append(f"You confirmed {x.payee.name} as a transfer before")
                    break
            pa, pb = (a.payee.name if a.payee else None), (b.payee.name if b.payee else None)
            if pa and pb and pa.lower() == pb.lower():
                good.append(f"{pa} on both sides")
            elif (pa and pb and not (moved.get(a.payee_id) or moved.get(b.payee_id))
                  and all(_UPI.search(x.description or "") for x in (a, b))):  # UPI rows name the other person
                bad.append(f"Different people: {pa} ↔ {pb}")
            for x in (a, b):
                h = usual.get(x.payee_id) if x.payee_id and not moved.get(x.payee_id) else None
                if h and sum(h.values()) >= 2:
                    acc, _n = h.most_common(1)[0]
                    bad.append(f"{x.payee.name} usually goes to {names.get(acc, '?')}")
                    break
            score += 20 * len(good) - 20 * len(bad)
            pairs.append((score, days, a, b, reasons + good, bad, _level(good, bad)))
    order = {"likely": 0, "check": 1, "unlikely": 2}
    pairs.sort(key=lambda p: (order[p[6]], -p[0], p[1]))
    for score, _, a, b, reasons, bad, level in pairs:
        if a.id in used or b.id in used:
            continue
        used |= {a.id, b.id}
        out.append({"kind": "pair", "level": level, "score": max(0, min(score, 100)), "reasons": reasons, "against": bad,
                    "a": _summ(a, labels), "b": _summ(b, labels)})

    # B) an open row whose other side was already recorded from the other statement. That side may be a
    # plain transfer or a split (e.g. a card payment where part of the bill was paid with a CRED reward).
    for b in open_txns:
        if b.id in used:
            continue
        q = (select(Transaction).join(Line, Line.transaction_id == Transaction.id)
             .where(Line.account_id == b.source_account_id, Line.is_source.is_(False), Line.amount == b.source_amount,
                    Transaction.status.not_in(OPEN + ("linked",)), Transaction.id != b.id))
        for a in s.scalars(q):
            if abs((a.date - b.date).days) > WINDOW_DAYS or (a.id, b.id) in rejected:
                continue
            if s.scalars(select(Transaction.id).where(Transaction.linked_to_id == a.id)).first():
                continue
            used.add(b.id)
            out.append({"kind": "already_recorded", "level": "likely", "score": 90,
                        "reasons": [f"Already recorded as a transfer from {labels[a.source_account_id]}"], "against": [],
                        "a": _summ(a, labels), "b": _summ(b, labels)})
            break
    order = {"likely": 0, "check": 1, "unlikely": 2}
    out.sort(key=lambda x: (order[x["level"]], -x["score"]))
    return out


def confirm(s: Session, a_id: int, b_id: int) -> Transaction:
    a, b = s.get(Transaction, a_id), s.get(Transaction, b_id)
    if not a or not b or a.id == b.id:
        raise ledger.LedgerError("Transactions not found")
    if b.status == "linked" or a.status == "linked":
        raise ledger.LedgerError("One of these is already linked")
    already = any(l.account_id == b.source_account_id and not l.is_source and l.amount == b.source_amount for l in a.lines)
    if not already:
        if a.source_amount != -b.source_amount or a.source_account_id == b.source_account_id:
            raise ledger.LedgerError("These two don't mirror each other")
        # Keep the money-out side; it now moves money straight into b's account.
        keep, drop = (a, b) if a.source_amount < 0 else (b, a)
        ledger.set_lines(s, keep, [(drop.source_account_id, -keep.source_amount)], by="manual", status="transfer")
    else:
        keep, drop = a, b
        if keep.status in OPEN:  # a split stays a split
            keep.status = "transfer"
    drop.lines.clear()
    drop.status, drop.linked_to_id, drop.categorized_by, drop.rule_id = "linked", keep.id, "manual", None
    s.commit()
    return keep


def reject(s: Session, a_id: int, b_id: int) -> None:
    if not s.scalars(select(TransferRejection).where(TransferRejection.a_id == a_id, TransferRejection.b_id == b_id)).first():
        s.add(TransferRejection(a_id=a_id, b_id=b_id))
    s.commit()


def unlink(s: Session, t: Transaction) -> None:
    """Undo a confirmed link: the dropped side becomes an open statement row again."""
    if t.status != "linked":
        raise ledger.LedgerError("This transaction is not linked")
    keep = s.get(Transaction, t.linked_to_id) if t.linked_to_id else None
    if keep and any(l.account_id == t.source_account_id and not l.is_source for l in keep.lines):
        # The kept side was carrying this money into t's account; give that back to t.
        if keep.source_account_id:
            ledger.set_uncategorized(s, keep)
        else:
            raise ledger.LedgerError("Edit the manual entry instead of unlinking")
    t.linked_to_id = None
    t.categorized_by = None
    ledger.set_uncategorized(s, t)
    s.commit()
