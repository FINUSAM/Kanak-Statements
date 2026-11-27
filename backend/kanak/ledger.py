"""Writing transaction lines and reading balances."""
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import rules as rules_mod
from .models import STATEMENT_KINDS, Account, Line, Rule, Transaction
from .seed import system_account


class LedgerError(ValueError):
    pass


def uncategorized_id(s: Session) -> int:
    return system_account(s, "Uncategorized").id


def is_transfer_target(acc: Account) -> bool:
    return acc.root_type in ("asset", "liability") and acc.kind in STATEMENT_KINDS + ("cash",)


def set_lines(s: Session, t: Transaction, counters: list[tuple[int, int]], *, by: str | None,
              rule_id: int | None = None, status: str | None = None, memos: list[str | None] | None = None) -> None:
    """Replace a transaction's lines: its statement line (if any) plus the given counter lines."""
    if not counters:
        raise LedgerError("At least one line is needed")
    accounts = {a.id: a for a in s.scalars(select(Account).where(Account.id.in_([c[0] for c in counters])))}
    for acc_id, _ in counters:
        acc = accounts.get(acc_id)
        if acc is None:
            raise LedgerError(f"Account {acc_id} does not exist")
        if acc.is_group:
            raise LedgerError(f"“{acc.name}” is a group; pick an account inside it")
        if acc.archived:
            raise LedgerError(f"“{acc.name}” is archived")
        if t.source_account_id and acc_id == t.source_account_id:
            raise LedgerError("A line cannot point back to the statement's own account")
    total = sum(a for _, a in counters) + (t.source_amount if t.source_account_id else 0)
    if total != 0:
        raise LedgerError(f"Lines are off by {total / 100:.2f}; they must add up to the transaction amount")
    t.lines.clear()
    s.flush()
    if t.source_account_id:
        t.lines.append(Line(account_id=t.source_account_id, amount=t.source_amount, is_source=True))
    for i, (acc_id, amt) in enumerate(counters):
        t.lines.append(Line(account_id=acc_id, amount=amt, memo=(memos[i] if memos and i < len(memos) else None)))
    t.categorized_by = by
    t.rule_id = rule_id
    uncat = uncategorized_id(s)
    if status:
        t.status = status
    elif all(a == uncat for a, _ in counters):
        t.status = "uncategorized"
    elif len(counters) == 1 and is_transfer_target(accounts[counters[0][0]]):
        t.status = "transfer"
    else:
        t.status = "categorized"


def set_uncategorized(s: Session, t: Transaction, status: str = "uncategorized") -> None:
    set_lines(s, t, [(uncategorized_id(s), -t.source_amount)], by=None, status=status)


def auto_categorize(s: Session, t: Transaction, active: list[Rule] | None = None) -> str:
    """Apply rules, then the payee's default account. Never touches manual or linked ones.

    Returns how it was categorized: 'rule' | 'payee' | 'pending' | 'none' | 'skipped'.
    """
    if t.categorized_by == "manual" or t.status == "linked" or not t.source_account_id:
        return "skipped"
    active = active if active is not None else rules_mod.active_rules(s)
    rule = rules_mod.first_match(active, rules_mod.context(t))
    if rule:
        counters = rules_mod.counter_lines(rule.action, t.source_amount)
        counters = [c for c in counters or [] if c[0] != t.source_account_id] or None
        rule.hit_count = (rule.hit_count or 0) + 1
        if counters:
            set_lines(s, t, counters, by="rule", rule_id=rule.id)
            return "rule"
        if rule.action.get("type") == "transfer":
            set_uncategorized(s, t, status="transfer_pending")
            t.categorized_by, t.rule_id = "rule", rule.id
            return "pending"
    if t.payee and t.payee.account_id and t.payee.account_id != t.source_account_id:
        set_lines(s, t, [(t.payee.account_id, -t.source_amount)], by="payee")
        return "payee"
    set_uncategorized(s, t)
    return "none"


def balances(s: Session, *, start: date | None = None, end: date | None = None,
             include_opening: bool = True) -> dict[int, int]:
    q = select(Line.account_id, func.sum(Line.amount)).join(Transaction, Line.transaction_id == Transaction.id)
    if start:
        q = q.where(Transaction.date >= start)
    if end:
        q = q.where(Transaction.date <= end)
    out = {acc_id: int(total or 0) for acc_id, total in s.execute(q.group_by(Line.account_id))}
    if include_opening and start is None:
        for acc in s.scalars(select(Account).where(Account.opening_balance != 0)):
            if end is None or acc.opening_date is None or acc.opening_date <= end:
                out[acc.id] = out.get(acc.id, 0) + acc.opening_balance
    return out


def natural(root_type: str, raw: int) -> int:
    """Flip signs so income shows positive when earned (credit-normal)."""
    return -raw if root_type in ("income", "equity") else raw
