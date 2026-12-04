"""Read models for the dashboard, account tree and people pages."""
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ledger
from .models import STATEMENT_KINDS, Account, ImportBatch, Line, Transaction
from .seed import system_account


def month_bounds(ym: str | None) -> tuple[date, date]:
    if ym:
        y, m = (int(x) for x in ym.split("-"))
        start = date(y, m, 1)
    else:
        start = date.today().replace(day=1)
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return start, end


def _shift_month(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def account_tree(s: Session, month: str | None = None, include_archived: bool = False) -> list[dict]:
    accounts = list(s.scalars(select(Account).order_by(Account.sort_order, Account.id)))
    bal = ledger.balances(s)
    start, end = month_bounds(month)
    act = ledger.balances(s, start=start, end=end, include_opening=False)
    opening = ledger.openings(s)
    last_import = {acc_id: (pf, pt) for acc_id, pf, pt in s.execute(
        select(ImportBatch.account_id, func.min(ImportBatch.period_from), func.max(ImportBatch.period_to))
        .where(ImportBatch.status == "committed").group_by(ImportBatch.account_id))}
    nodes = {a.id: {
        "id": a.id, "name": a.name, "parent_id": a.parent_id, "root_type": a.root_type, "kind": a.kind,
        "is_group": a.is_group, "system": a.system, "archived": a.archived, "last4": a.last4,
        "has_file_password": bool(a.file_password),
        "opening_balance": opening.get(a.id, (0, None))[0],
        "opening_date": opening[a.id][1].isoformat() if opening.get(a.id, (0, None))[1] else None,
        "balance": ledger.natural(a.root_type, bal.get(a.id, 0)),
        "activity": ledger.natural(a.root_type, act.get(a.id, 0)),
        "imported_to": last_import.get(a.id, (None, None))[1].isoformat() if last_import.get(a.id, (None, None))[1] else None,
        "children": [],
    } for a in accounts if include_archived or not a.archived}
    roots = []
    for n in nodes.values():
        if n["parent_id"] in nodes:
            nodes[n["parent_id"]]["children"].append(n)
        elif n["parent_id"] is None:
            roots.append(n)

    def roll(n):
        for c in n["children"]:
            roll(c)
        if n["is_group"]:
            n["balance"] = sum(c["balance"] for c in n["children"])
            n["activity"] = sum(c["activity"] for c in n["children"])
    for r in roots:
        roll(r)
    return roots


def _sum_by_root(s: Session, start: date, end: date) -> dict[str, int]:
    q = (select(Account.root_type, func.sum(Line.amount)).join(Line, Line.account_id == Account.id)
         .join(Transaction, Transaction.id == Line.transaction_id)
         .where(Transaction.date >= start, Transaction.date <= end).group_by(Account.root_type))
    return {rt: int(v or 0) for rt, v in s.execute(q)}


def dashboard(s: Session, month: str | None = None) -> dict:
    if not month:  # default to the latest month that has data, so a fresh import isn't hidden
        last = s.scalar(select(func.max(Transaction.date)))
        if last and last < date.today().replace(day=1):
            month = last.strftime("%Y-%m")
    start, end = month_bounds(month)
    uncat = system_account(s, "Uncategorized").id
    accounts = {a.id: a for a in s.scalars(select(Account))}
    bal = ledger.balances(s)

    def uncat_flow(a: date, b: date) -> tuple[int, int]:
        q = (select(Line.amount).join(Transaction, Transaction.id == Line.transaction_id)
             .where(Line.account_id == uncat, Transaction.date >= a, Transaction.date <= b))
        vals = list(s.scalars(q))
        return -sum(v for v in vals if v < 0), sum(v for v in vals if v > 0)  # (in, out)

    series = []
    for i in range(5, -1, -1):
        m0 = _shift_month(start, -i)
        m1 = _shift_month(m0, 1) - timedelta(days=1)
        by = _sum_by_root(s, m0, m1)
        u_in, u_out = uncat_flow(m0, m1)
        series.append({"month": m0.strftime("%Y-%m"), "label": m0.strftime("%b"),
                       "income": -by.get("income", 0), "expense": by.get("expense", 0),
                       "uncategorized_in": u_in, "uncategorized_out": u_out})
    cur = series[-1]

    # Spending by top-level expense group
    exp_root = next(a for a in accounts.values() if a.parent_id is None and a.root_type == "expense")
    top_of = {}
    for a in accounts.values():
        x = a
        while x.parent_id and x.parent_id != exp_root.id:
            x = accounts[x.parent_id]
        if a.root_type == "expense" and a.id != exp_root.id:
            top_of[a.id] = x.id
    act = ledger.balances(s, start=start, end=end, include_opening=False)
    by_group: dict[int, int] = {}
    for acc_id, amt in act.items():
        if acc_id in top_of:
            by_group[top_of[acc_id]] = by_group.get(top_of[acc_id], 0) + amt
    spending = sorted(({"account_id": k, "name": accounts[k].name, "amount": v} for k, v in by_group.items() if v), key=lambda x: -x["amount"])

    net_worth = sum(v for k, v in bal.items() if accounts[k].root_type in ("asset", "liability"))
    people = [(a, bal.get(a.id, 0)) for a in accounts.values() if a.kind == "person" and not a.archived]
    owed_to_you = sum(v for _, v in people if v > 0)
    you_owe = -sum(v for _, v in people if v < 0)
    to_review = s.scalar(select(func.count()).select_from(Transaction).where(Transaction.status.in_(("uncategorized", "transfer_pending"))))

    statement_accounts = [a for a in accounts.values() if a.kind in STATEMENT_KINDS + ("cash",) and not a.archived and not a.is_group]
    acc_rows = []
    for a in statement_accounts:
        last = s.scalars(select(ImportBatch).where(ImportBatch.account_id == a.id, ImportBatch.status == "committed")
                         .order_by(ImportBatch.period_to.desc())).first()
        acc_rows.append({"id": a.id, "name": a.name, "kind": a.kind, "last4": a.last4,
                         "group": accounts[a.parent_id].name if a.parent_id else "",
                         "balance": bal.get(a.id, 0),
                         "imported_to": last.period_to.isoformat() if last and last.period_to else None,
                         "card": card_status(s, a, last) if a.kind == "credit_card" else None})
    return {
        "month": start.strftime("%Y-%m"), "month_label": start.strftime("%B %Y"),
        "net_worth": net_worth, "income": cur["income"], "expense": cur["expense"],
        "uncategorized_in": cur["uncategorized_in"], "uncategorized_out": cur["uncategorized_out"],
        "owed_to_you": owed_to_you, "you_owe": you_owe, "people_net": owed_to_you - you_owe,
        "to_review": to_review, "series": series, "spending": spending, "accounts": acc_rows,
        "health": health(s, accounts, bal),
    }


def _today() -> date:
    return date.today()  # tests move the clock by replacing this


def _on_day(y: int, m: int, day: int) -> date:
    """That day of the month, or the month's last day when it's shorter (a 31st bill day in February)."""
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    last = (date(y, m, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return date(y, m, min(day, last.day))


def _add_month(d: date, n: int = 1, day: int | None = None) -> date:
    return _on_day(d.year, d.month + n, day or d.day)


BILL_READY_DAYS = 2  # banks usually send a card bill a day or two after it closes


def _due_date(b: ImportBatch) -> date | None:
    v = (((b.preview or {}).get("meta") or {}).get("due_date")
         or (((b.preview or {}).get("summary") or {}).get("due_date")))
    try:
        return date.fromisoformat(v) if v else None
    except (TypeError, ValueError):
        return None


def statements_to_import(s: Session, accounts: dict) -> list[dict]:
    """Which statements you can download now, from what's already imported.

    Cards bill on the same day each month, so the day comes from the statements you imported (the most
    common closing day of the last few; some banks end a statement on its last row's date, a few days
    early). The next bill closes on that day after the last one and is ready a couple of days later.
    Bank accounts and wallets have no bill: a fresh statement is suggested a month after the last one."""
    from .api import account_labels
    labels = account_labels(s)
    today = _today()
    batches = list(s.scalars(select(ImportBatch).where(ImportBatch.status == "committed", ImportBatch.period_to.is_not(None))
                             .order_by(ImportBatch.period_to)))
    by_acc: dict[int, list[ImportBatch]] = {}
    for b in batches:
        by_acc.setdefault(b.account_id, []).append(b)
    used = set(s.scalars(select(Line.account_id).distinct()))
    order = {"due": 0, "never": 1, "soon": 2, "ok": 3}
    out = []
    for a in accounts.values():
        if a.is_group or a.archived or a.kind not in STATEMENT_KINDS:
            continue
        bs = by_acc.get(a.id, [])
        item = {"account_id": a.id, "account": labels.get(a.id, a.name), "kind": a.kind, "last_to": None,
                "next_from": None, "next_to": None, "ready_on": None, "count": 0}
        if not bs:
            if a.id not in used:
                continue  # an account you never used: nothing to ask for
            out.append({**item, "status": "never"})
            continue
        last = bs[-1].period_to
        item["last_to"], item["next_from"] = last.isoformat(), (last + timedelta(days=1)).isoformat()
        if a.kind == "credit_card":
            # A statement never ends after its bill day, but some end on their last row's date, so the
            # latest closing day of the last few statements is the bill day.
            day = max(b.period_to.day for b in bs[-4:])
            due = _due_date(bs[-1])
            # the bill the last statement belongs to closed on that day before its due date (bills are due
            # two to four weeks after they close); without a due date, it's the first one after its last row
            close = _on_day(last.year, last.month - 1, day)
            if due:
                while close <= due - timedelta(days=30):
                    close = _add_month(close, day=day)
                close = _add_month(close, day=day)
            else:
                while close < last + timedelta(days=15):
                    close = _add_month(close, day=day)
            ready = close + timedelta(days=BILL_READY_DAYS)
            count = 0
            while _add_month(close, count, day) + timedelta(days=BILL_READY_DAYS) <= today:
                count += 1
            item.update(next_to=close.isoformat(), ready_on=ready.isoformat(), count=count, bill_day=day)
        else:
            ready = _add_month(last)
            item.update(ready_on=ready.isoformat(), count=1 if ready <= today else 0)
        item["status"] = "due" if ready <= today else "soon" if (ready - today).days <= 7 else "ok"
        out.append(item)
    return sorted(out, key=lambda i: (order[i["status"]], i["ready_on"] or "", i["account"]))


def card_status(s: Session, acc: Account, last: ImportBatch | None) -> dict | None:
    """What the latest card statement asked for and how much has been paid since it closed."""
    if last is None or not last.preview:
        return None
    sm, meta = last.preview.get("summary") or {}, last.preview.get("meta") or {}
    due = sm.get("due")
    if due is None and last.closing_balance is not None:
        due = max(0, -last.closing_balance)
    if due is None:
        return None
    paid = 0
    if last.period_to:
        q = (select(Line.amount).join(Transaction, Transaction.id == Line.transaction_id)
             .where(Line.account_id == acc.id, Line.amount > 0, Transaction.date > last.period_to))
        paid = sum(s.scalars(q))
    due_date = meta.get("due_date")
    left = max(0, due - paid)
    if left == 0:
        state = "paid"
    elif due_date and date.fromisoformat(due_date) < _today():
        state = "overdue"
    elif paid and paid >= (sm.get("min_due") or due):
        state = "min_paid"
    else:
        state = "due"
    return {"statement_to": last.period_to.isoformat() if last.period_to else None, "due": due,
            "min_due": sm.get("min_due"), "due_date": due_date, "paid": paid, "left": left, "state": state}


def health(s: Session, accounts: dict, bal: dict) -> list[dict]:
    from .api import account_labels
    from .money import fmt_inr
    labels = account_labels(s)
    items = []
    batches = list(s.scalars(select(ImportBatch).where(ImportBatch.status == "committed").order_by(ImportBatch.account_id, ImportBatch.period_from)))
    by_acc: dict[int, list[ImportBatch]] = {}
    for b in batches:
        by_acc.setdefault(b.account_id, []).append(b)
    for acc_id, bs in by_acc.items():
        name = labels[acc_id]
        covered_to, prev = None, None
        for b in bs:
            # dates can look apart (a statement's first row isn't the first day of its cycle), but if this
            # one opens exactly where the previous one closed, nothing is missing in between
            continuous = any(c["key"] == "continuity" and c["status"] == "pass" for c in (b.checks or [])) or (
                prev is not None and prev.closing_balance is not None and b.opening_balance is not None
                and prev.closing_balance == b.opening_balance)
            prev = b
            if covered_to and b.period_from and b.period_from > covered_to + timedelta(days=1) and not continuous:
                items.append({"level": "bad", "title": f"{name}: statements missing",
                              "detail": f"Nothing imported between {covered_to:%d %b %Y} and {b.period_from:%d %b %Y}."})
            if b.period_to:
                covered_to = max(covered_to, b.period_to) if covered_to else b.period_to
        failed = [c["label"] for b in bs for c in (b.checks or []) if c["status"] == "fail"]
        if failed:
            items.append({"level": "bad", "title": f"{name}: {len(failed)} failed check(s) in imports", "detail": ", ".join(sorted(set(failed)))})
        last = s.scalars(select(Transaction).where(Transaction.source_account_id == acc_id, Transaction.statement_balance.is_not(None))
                         .order_by(Transaction.date.desc(), Transaction.seq.desc(), Transaction.id.desc())).first()
        if last is not None:
            ledger_bal = bal.get(acc_id, 0)
            if ledger_bal != last.statement_balance:
                items.append({"level": "warn", "title": f"{name}: ledger and statement balance differ",
                              "detail": f"Statement says {last.statement_balance / 100:,.2f}, ledger says {ledger_bal / 100:,.2f}. "
                                        "Check the opening balance or a missing statement."})
            elif not failed:
                items.append({"level": "ok", "title": f"{name}: balances agree",
                              "detail": f"Ledger matches the last statement balance on {last.date:%d %b %Y}."})
        else:
            # No running balance (card statements): compare the ledger on the statement's closing day
            b = next((x for x in reversed(bs) if x.closing_balance is not None and x.period_to), None)
            if b is not None:
                # some cards list rows dated after the period (interest charged on the statement date)
                last_row = s.scalar(select(func.max(Transaction.date)).where(Transaction.batch_id == b.id))
                on = max(b.period_to, last_row) if last_row else b.period_to
                at = ledger.balances(s, end=on).get(acc_id, 0)
                if at != b.closing_balance:
                    items.append({"level": "warn", "title": f"{name}: ledger and statement differ",
                                  "detail": f"On {on:%d %b %Y} the statement says {b.closing_balance / 100:,.2f}, "
                                            f"the ledger says {at / 100:,.2f}. Check the opening balance, a missing statement, "
                                            "or a payment recorded on the wrong date."})
                elif not failed:
                    items.append({"level": "ok", "title": f"{name}: balances agree",
                                  "detail": f"Ledger matches the statement total on {on:%d %b %Y}."})
    items += _unchecked(s, accounts, bal, by_acc, labels)
    items += _reminders(s, accounts, by_acc, labels)
    pending = s.scalar(select(func.count()).select_from(Transaction).where(Transaction.status == "transfer_pending"))
    if pending:
        items.append({"level": "warn", "title": f"{pending} transfer(s) need an account",
                      "detail": "Rules spotted card payments or transfers; pick which account they went to."})
    # double entry: every entry's lines add up to zero, so all balances together do too
    off, uneven = ledger.books_off_by(s)
    if off or uneven:
        items.append({"level": "bad", "title": f"Books are off by {fmt_inr(off)}",
                      "detail": "Every entry should have two sides that add up to zero"
                                + (f"; these don't: #{', #'.join(map(str, uneven[:10]))}" if uneven else "") + "."})
    else:
        items.append({"level": "ok", "title": "Books balance",
                      "detail": "Every entry's two sides add up, so everything you have equals what you owe plus your equity."})
    order = {"bad": 0, "warn": 1, "ok": 2}
    return sorted(items, key=lambda i: order[i["level"]])


def people(s: Session) -> list[dict]:
    bal = ledger.balances(s)
    rows = []
    for a in s.scalars(select(Account).where(Account.kind == "person").order_by(Account.name)):
        n = s.scalar(select(func.count()).select_from(Line).where(Line.account_id == a.id))
        rows.append({"id": a.id, "name": a.name, "archived": a.archived, "balance": bal.get(a.id, 0), "entries": n})
    return rows


def person_history(s: Session, account_id: int) -> list[dict]:
    q = (select(Line, Transaction).join(Transaction, Transaction.id == Line.transaction_id)
         .where(Line.account_id == account_id).order_by(Transaction.date, Transaction.seq, Transaction.id))
    run = 0
    out = []
    from .api import account_labels
    accounts = account_labels(s)
    for line, t in s.execute(q):
        run += line.amount
        via = accounts.get(t.source_account_id) if t.source_account_id else "manual"
        out.append({"transaction_id": t.id, "date": t.date.isoformat(),
                    "description": line.memo or (t.payee.name if t.payee else t.description) or t.description,
                    "detail": t.description, "via": via, "total": t.source_amount if t.source_account_id else None,
                    "note": t.notes, "amount": line.amount, "balance": run})
    return out


SLACK_DAYS = 3  # a payment can leave the bank a day or two before the card statement shows it


def _reminders(s: Session, accounts: dict, by_acc: dict, labels: dict) -> list[dict]:
    """Statements you can download now, and card bills not paid off."""
    from .money import fmt_inr
    items = []
    for i in statements_to_import(s, accounts):
        if i["status"] != "due":
            continue  # "never" is already reported as "no statements imported"
        f = lambda k: f"{date.fromisoformat(i[k]):%d %b %Y}"  # noqa: E731
        if i["next_to"]:
            more = f" ({i['count']} bills are out by now)" if i["count"] > 1 else ""
            items.append({"level": "warn", "title": f"{i['account']}: new bill ready to import",
                          "detail": f"The bill for {f('next_from')} – {f('next_to')} should be out since {f('ready_on')}{more}. "
                                    "Download it and import it."})
        else:
            items.append({"level": "warn", "title": f"{i['account']}: time for a new statement",
                          "detail": f"Your latest statement ends {f('last_to')}. Download one from {f('next_from')} to today."})
    for acc_id, bs in by_acc.items():
        a = accounts.get(acc_id)
        if not a or a.kind != "credit_card" or a.archived:
            continue
        last = max((b for b in bs if b.period_to), key=lambda b: (b.period_to, b.id), default=None)
        c = card_status(s, a, last)
        if not c or c["state"] == "paid":
            continue
        by = f", due {date.fromisoformat(c['due_date']):%d %b %Y}" if c["due_date"] else ""
        if c["state"] == "min_paid":
            items.append({"level": "warn", "title": f"{labels[acc_id]}: only the minimum paid",
                          "detail": f"{fmt_inr(c['left'])} of the {fmt_inr(c['due'])} bill is still unpaid{by}. "
                                    "Interest is charged on what's left."})
        else:
            items.append({"level": "bad", "title": f"{labels[acc_id]}: bill {'overdue' if c['state'] == 'overdue' else 'not paid'}",
                          "detail": f"{fmt_inr(c['left'])} of the {fmt_inr(c['due'])} bill is still unpaid{by}."})
    return items


def _unchecked(s: Session, accounts: dict, bal: dict, by_acc: dict, labels: dict) -> list[dict]:
    """What the balance checks above can't see: money recorded in an account whose own statements
    aren't all there. "Balances agree" only covers the statements that were imported."""
    from .money import fmt_inr
    items = []
    # every line into an account that came from somewhere else (another account's statement, or a manual entry)
    q = (select(Line.account_id, Transaction.date, Line.amount)
         .join(Transaction, Transaction.id == Line.transaction_id)
         .where(Line.is_source.is_(False), Transaction.opening_for.is_(None)))
    others: dict[int, list] = {}
    for acc_id, d, amt in s.execute(q):
        others.setdefault(acc_id, []).append((d, amt))
    # where each bank account's statements begin: your records go back at least that far
    bank_from = {i: min((b.period_from for b in bs if b.period_from), default=None)
                 for i, bs in by_acc.items() if i in accounts and accounts[i].kind == "bank"}

    for a in accounts.values():
        if a.is_group or a.archived:
            continue
        rows = others.get(a.id, [])
        if a.kind in STATEMENT_KINDS and a.id not in by_acc and rows:
            ins, outs = sum(x for _, x in rows if x > 0), -sum(x for _, x in rows if x < 0)
            first, last = min(d for d, _ in rows), max(d for d, _ in rows)
            items.append({"level": "bad", "title": f"{labels[a.id]}: no statements imported",
                          "detail": f"{len(rows)} entries from your other accounts ({fmt_inr(ins)} in, {fmt_inr(outs)} out, "
                                    f"{first:%d %b %Y} – {last:%d %b %Y}), but none of its own statements. Its balance "
                                    f"({fmt_inr(bal.get(a.id, 0))}) can't be checked and its spending is missing."})
        elif a.id in by_acc and rows:
            starts = min((b.period_from for b in by_acc[a.id] if b.period_from), default=None)
            early = sorted(r for r in rows if starts and r[0] < starts - timedelta(days=SLACK_DAYS))
            if early:
                d, amt = early[0]
                more = f" and {len(early) - 1} more" if len(early) > 1 else ""
                items.append({"level": "warn", "title": f"{labels[a.id]}: entries before its first statement",
                              "detail": f"Its statements start on {starts:%d %b %Y}, but {d:%d %b %Y} {fmt_inr(amt)}{more} was recorded "
                                        "earlier from another account. An earlier statement is probably missing (or, for money from "
                                        "before your records begin, use Equity › Opening balances)."})
        if a.id in by_acc:
            # A first statement that opens with money already owed (or in the account), starting well after
            # your bank records begin: the statement before it is missing. Nothing else catches this when
            # that old balance is paid after the first statement starts.
            first = min((b for b in by_acc[a.id] if b.period_from), key=lambda b: (b.period_from, b.id), default=None)
            since = min((d for i, d in bank_from.items() if i != a.id and d), default=None)
            if (first and first.opening_balance and since and ledger.opening_of(s, a.id)[0] == first.opening_balance
                    and first.period_from > since + timedelta(days=SLACK_DAYS)):
                items.append({"level": "warn", "title": f"{labels[a.id]}: starts with a balance from earlier",
                              "detail": f"Its first statement ({first.period_from:%d %b %Y}) opens at "
                                        f"{fmt_inr(first.opening_balance)}, but your bank statements go back to "
                                        f"{since:%d %b %Y}. The statement before it is probably missing, so what made up "
                                        "that balance isn't recorded."})
        if a.kind == "cash" and bal.get(a.id, 0) < 0:
            items.append({"level": "warn", "title": f"{labels[a.id]} is below zero",
                          "detail": f"It shows {fmt_inr(bal[a.id])}: more cash recorded going out than coming in. Add the cash you "
                                    "had as its opening balance, or the cash withdrawals that are missing."})
    return items


def descendants(s: Session, account_id: int) -> set[int]:
    """The account and everything under it (a group's ledger covers all its accounts)."""
    kids: dict[int | None, list[int]] = {}
    for a_id, parent in s.execute(select(Account.id, Account.parent_id)):
        kids.setdefault(parent, []).append(a_id)
    out, todo = set(), [account_id]
    while todo:
        a = todo.pop()
        if a not in out:
            out.add(a)
            todo += kids.get(a, [])
    return out


def account_ledger(s: Session, account_id: int, date_from: date | None = None, date_to: date | None = None) -> dict:
    """Entries of one account (or a group: all accounts under it) between two dates, oldest first, with the
    balance before the first one, after each one and at the end.

    Shown the way the Accounts page shows it: for what you owe (liabilities), what you earned (income)
    and equity, a rise is positive, so a card's balance is what you owe and an income account counts up.
    One row per transaction; money moving between two accounts inside the group nets out and is left out.
    """
    from .api import account_labels
    acc = s.get(Account, account_id)
    if acc is None:
        raise ValueError("Account not found")
    ids = descendants(s, account_id)
    sign = -1 if acc.root_type in ("liability", "income", "equity") else 1
    labels = account_labels(s)
    # With no start date, the accounts' own opening balance entries make up the opening (not rows)
    folded = set()
    opening_bal = 0
    if not date_from:
        for t in s.scalars(select(Transaction).where(Transaction.opening_for.in_(ids))):
            if date_to is None or t.date <= date_to:
                folded.add(t.id)
                opening_bal += sum(l.amount for l in t.lines if l.account_id in ids)
    if date_from:
        opening_bal += s.scalar(select(func.coalesce(func.sum(Line.amount), 0)).join(Transaction, Transaction.id == Line.transaction_id)
                                .where(Line.account_id.in_(ids), Transaction.date < date_from)) or 0
    q = (select(Transaction).join(Line, Line.transaction_id == Transaction.id).where(Line.account_id.in_(ids))
         .order_by(Transaction.date, Transaction.seq, Transaction.id).distinct())
    if date_from:
        q = q.where(Transaction.date >= date_from)
    if date_to:
        q = q.where(Transaction.date <= date_to)
    run, rows, money_in, money_out = opening_bal, [], 0, 0
    for t in s.scalars(q):
        if t.id in folded:
            continue
        mine = [l for l in t.lines if l.account_id in ids]
        amount = sum(l.amount for l in mine)
        if amount == 0:
            continue
        run += amount
        others = [l for l in t.lines if l.account_id not in ids]
        against = ", ".join(dict.fromkeys(labels.get(l.account_id, "?") for l in others)) or "—"
        where = ", ".join(dict.fromkeys(labels.get(l.account_id, "?") for l in mine)) if len(ids) > 1 else None
        money_in += max(amount * sign, 0)
        money_out += min(amount * sign, 0)
        memo = next((l.memo for l in mine if l.memo), None)
        rows.append({"transaction_id": t.id, "date": t.date.isoformat(),
                     "description": memo or (t.payee.name if t.payee else t.description) or t.description,
                     "detail": t.description, "against": against, "account": where, "status": t.status,
                     "note": t.notes, "amount": amount * sign, "balance": run * sign})
    return {"account_id": acc.id, "name": acc.name, "path": labels.get(acc.id, acc.name), "root_type": acc.root_type,
            "kind": acc.kind, "is_group": acc.is_group, "flipped": sign < 0,
            "from": date_from.isoformat() if date_from else None, "to": date_to.isoformat() if date_to else None,
            "opening": opening_bal * sign, "closing": run * sign, "money_in": money_in, "money_out": money_out,
            "count": len(rows), "rows": rows}
