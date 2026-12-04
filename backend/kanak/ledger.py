"""Writing transaction lines and reading balances."""
from datetime import date, timedelta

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
              rule_id: int | None = None, status: str | None = None, memos: list[str | None] | None = None,
              opening: bool = False) -> None:
    """Replace a transaction's lines: its statement line (if any) plus the given counter lines."""
    if t.opening_for and not opening:
        raise LedgerError("This is an account's opening balance; change it in that account's settings on the Accounts page")
    if not counters:
        raise LedgerError("At least one line is needed")
    accounts = {a.id: a for a in s.scalars(select(Account).where(Account.id.in_([c[0] for c in counters])))}
    for acc_id, _ in counters:
        acc = accounts.get(acc_id)
        if acc is None:
            raise LedgerError(f"Account {acc_id} does not exist")
        if acc.is_group:
            raise LedgerError(f"“{acc.name}” is a group; pick an account inside it")
        if acc.archived and not opening:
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
    if not opening:
        keep_openings_first(s, t)
    t.categorized_by = by
    t.rule_id = rule_id
    uncat = uncategorized_id(s)
    if status:
        t.status = status
    elif any(a == uncat for a, _ in counters):  # even part of it left to sort out: it belongs in Review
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
    """Every account's balance from its lines. Opening balances are entries like any other (the account
    against Equity › Opening balances), so all balances together always add up to zero.
    `include_opening=False` leaves them out: what moved in a period, not where an account started."""
    q = select(Line.account_id, func.sum(Line.amount)).join(Transaction, Line.transaction_id == Transaction.id)
    if start:
        q = q.where(Transaction.date >= start)
    if end:
        q = q.where(Transaction.date <= end)
    if not include_opening:
        q = q.where(Transaction.opening_for.is_(None))
    return {acc_id: int(total or 0) for acc_id, total in s.execute(q.group_by(Line.account_id))}


# ---------- opening balances ----------
# An account's opening balance (what it held, or owed, before your records of it begin) is one entry:
# the account on one side, Equity › Opening balances on the other. It is the only record of the amount.

OPENING_ROOTS = ("asset", "liability")
# An opening balance given without a date means "before everything": it sits the day before the account's
# first entry and moves back when an older one is added (keep_openings_first).
DATED, UNDATED = "opening balance", "opening balance, no date given"


def opening_entry(s: Session, account_id: int) -> Transaction | None:
    return s.scalars(select(Transaction).where(Transaction.opening_for == account_id)).first()


def openings(s: Session) -> dict[int, tuple[int, date | None]]:
    """{account id: (opening balance, as of)} for every account that has one; no date when none was given."""
    q = (select(Transaction.opening_for, Transaction.date, Transaction.raw_description, Line.amount)
         .join(Line, Line.transaction_id == Transaction.id)
         .where(Transaction.opening_for.is_not(None), Line.account_id == Transaction.opening_for))
    return {acc_id: (amount, None if raw == UNDATED else when) for acc_id, when, raw, amount in s.execute(q)}


def keep_openings_first(s: Session, t: Transaction) -> None:
    """An undated opening balance stays before the first entry of its account."""
    ids = {l.account_id for l in t.lines}
    if not ids:
        return
    for o in s.scalars(select(Transaction).where(Transaction.opening_for.in_(ids), Transaction.raw_description == UNDATED,
                                                 Transaction.date >= t.date, Transaction.id != t.id)):
        o.date = t.date - timedelta(days=1)


def opening_of(s: Session, account_id: int) -> tuple[int, date | None]:
    """(opening balance, as of): no date when none was given."""
    t = opening_entry(s, account_id)
    if t is None:
        return 0, None
    return sum(l.amount for l in t.lines if l.account_id == account_id), (None if t.raw_description == UNDATED else t.date)


def set_opening(s: Session, acc: Account, amount: int, when: date | None) -> Transaction | None:
    """Give `acc` an opening balance of `amount` as of `when` (zero removes it). Without a date it stays
    before everything: the day before the account's first entry (today while it has none)."""
    t = opening_entry(s, acc.id)
    if not amount:
        if t is not None:
            s.delete(t)
            s.flush()
        return None
    if acc.root_type not in OPENING_ROOTS or acc.is_group:
        raise LedgerError("Only accounts you hold or owe money in (assets and liabilities) have an opening balance")
    if t is None:
        t = Transaction(date=when or date.today(), description="Opening balance", opening_for=acc.id, seq=-1)
        s.add(t)
        s.flush()
    if when is None:
        first = s.scalar(select(func.min(Transaction.date)).join(Line, Line.transaction_id == Transaction.id)
                         .where(Line.account_id == acc.id, Transaction.id != t.id))
        t.date = first - timedelta(days=1) if first else date.today()
    else:
        t.date = when
    t.raw_description = UNDATED if when is None else DATED
    set_lines(s, t, [(acc.id, amount), (system_account(s, "Opening balances").id, -amount)], by="manual",
              status="categorized", opening=True)
    return t


def move_openings_to_entries(s: Session) -> int:
    """Start-up: opening balances kept in the old one-sided account field become entries. Returns how many."""
    moved = 0
    for acc in s.scalars(select(Account).where(Account.opening_balance != 0)):
        if opening_entry(s, acc.id) is None:
            set_opening(s, acc, acc.opening_balance, acc.opening_date)
            moved += 1
        acc.opening_balance, acc.opening_date = 0, None
    s.commit()
    return moved


def books_off_by(s: Session) -> tuple[int, list[int]]:
    """How far the books are from balancing: the total of every line (zero when they balance) and the
    entries whose own lines don't add to zero."""
    total = s.scalar(select(func.coalesce(func.sum(Line.amount), 0))) or 0
    bad = list(s.scalars(select(Line.transaction_id).group_by(Line.transaction_id).having(func.sum(Line.amount) != 0)))
    return int(total), bad


def natural(root_type: str, raw: int) -> int:
    """Flip signs so income shows positive when earned (credit-normal)."""
    return -raw if root_type in ("income", "equity") else raw
