"""Import pipeline: inspect -> preview (checks + duplicates) -> commit -> (undo)."""
import hashlib
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ledger, payees
from . import rules as rules_mod
from .formats import engine
from .models import Account, ImportBatch, PayeeAlias, StatementFormat, Transaction, utcnow
from .money import fmt_inr
from .readers import Sheet, read_file

GRID_PREVIEW_ROWS = 60


class ImportError_(ValueError):
    pass


# ---------- helpers ----------

def _sheets(batch: ImportBatch) -> list[Sheet]:
    return [Sheet(g["name"], g["rows"], g.get("xs")) for g in batch.grid or []]


def _fingerprints(account_id: int, rows: list[dict], keys: list[str]) -> list[str]:
    seen: dict[str, int] = {}
    out = []
    for r in rows:
        use = keys
        if "ref" in keys and not r.get("ref"):
            use = ["date", "amount", "balance", "description"]
        base = "|".join([str(account_id)] + [f"{k}={r.get(k) if r.get(k) is not None else ''}" for k in use])
        n = seen.get(base, 0)
        seen[base] = n + 1
        out.append(hashlib.sha1(f"{base}#{n}".encode()).hexdigest())
    return out


def _check(key, label, status, detail):
    return {"key": key, "label": label, "status": status, "detail": detail}


def _payee_preview(s: Session, desc: str, templates, cache: dict) -> tuple[str, int | None]:
    """Extracted payee name (and its default account) without creating anything."""
    ex = payees.extract(desc, templates)
    for k in (payees.alias_key(ex.upi), payees.alias_key(ex.payee)):
        if not k:
            continue
        if k not in cache:
            al = s.scalars(select(PayeeAlias).where(PayeeAlias.key == k)).first()
            cache[k] = (al.payee.name, al.payee.account_id) if al else None
        if cache[k]:
            return cache[k]
    return ex.payee, None


# ---------- step 1: inspect ----------

def inspect(s: Session, filename: str, data: bytes, password: str | None) -> tuple[ImportBatch, bool]:
    """Read the file into a draft batch. Returns (batch, was_password_protected)."""
    rr = read_file(data, password)
    sha = hashlib.sha256(data).hexdigest()
    batch = ImportBatch(
        filename=filename, file_kind=rr.kind, file_sha256=sha, file_bytes=data,
        grid=[{"name": sh.name, "rows": sh.rows, **({"xs": sh.xs} if sh.xs else {})} for sh in rr.sheets], status="draft",
    )
    s.add(batch)
    s.commit()
    return batch, rr.encrypted


def detections(s: Session, batch: ImportBatch) -> list[dict]:
    sheets = _sheets(batch)
    out = []
    for f in s.scalars(select(StatementFormat)):
        score, reasons = engine.detect(sheets, f.spec)
        if score > 0:
            out.append({"format_id": f.id, "name": f.name, "version": f.version, "builtin": f.builtin,
                        "score": score, "reasons": reasons})
    out.sort(key=lambda d: (-d["score"], -d["version"]))
    return out


def grid_preview(batch: ImportBatch) -> list[dict]:
    out = []
    for g in batch.grid or []:
        rows = g["rows"]
        n_head = GRID_PREVIEW_ROWS if not g.get("xs") else 250  # a PDF's table header may be on page 2
        head = rows[:n_head]
        tail_start = max(n_head, len(rows) - 12)
        tail = rows[tail_start:]
        to_str = lambda r: ["" if c is None else str(c) for c in r]  # noqa: E731
        out.append({
            "name": g["name"], "total_rows": len(rows),
            "head": [{"row": i + 1, "cells": to_str(r)} for i, r in enumerate(head)],
            "tail": [{"row": tail_start + i + 1, "cells": to_str(r)} for i, r in enumerate(tail)],
            "max_cols": max((len(r) for r in rows), default=0),
        })
    return out


def previous_import(s: Session, batch: ImportBatch) -> ImportBatch | None:
    return s.scalars(select(ImportBatch).where(
        ImportBatch.file_sha256 == batch.file_sha256, ImportBatch.status == "committed",
        ImportBatch.id != batch.id)).first()


# ---------- step 2: preview ----------

def build_preview(s: Session, batch: ImportBatch, account: Account, fmt: StatementFormat) -> dict:
    res = engine.parse(_sheets(batch), fmt.spec)
    keys = fmt.spec.get("dedupe") or ["date", "amount", "balance"]
    fps = _fingerprints(account.id, res.rows, keys)
    existing = set(s.scalars(select(Transaction.fingerprint).where(Transaction.source_account_id == account.id)))
    for r, fp in zip(res.rows, fps):
        r["fingerprint"] = fp
        r["duplicate"] = fp in existing
    new_rows = [r for r in res.rows if not r["duplicate"]]
    opening, closing = statement_balances(res)

    checks = _checks(s, res, account, new_rows, opening)
    prev = previous_import(s, batch)
    if prev:
        checks.insert(0, _check("same_file", "Same file", "warn",
                                f"This exact file was already imported on {prev.committed_at:%d %b %Y} (import #{prev.id}). Its rows will show as duplicates."))

    # In-memory categorisation preview (nothing is created yet)
    templates = payees.templates(s)
    active = rules_mod.active_rules(s)
    accounts = {a.id: a for a in s.scalars(select(Account))}
    cache: dict = {}
    auto = 0
    for r in res.rows:
        name, default_acc = _payee_preview(s, r["description"], templates, cache)
        r["payee"] = name
        if r["duplicate"]:
            continue
        t = Transaction(source_amount=r["amount"], description=r["description"], raw_description=r["raw_description"],
                        type_code=r["type_code"], ref=r["ref"], source_account_id=account.id)
        ctx = rules_mod.context(t, payee_name=name)
        rule = rules_mod.first_match(active, ctx)
        r["category"], r["category_source"] = None, None
        if rule:
            acc_id = rule.action.get("account_id")
            if rule.action.get("type") == "split":
                r["category"] = "Split: " + ", ".join(accounts[l["account_id"]].name for l in rule.action.get("lines", []) if l.get("account_id") in accounts)
            elif acc_id in accounts:
                r["category"] = accounts[acc_id].name
            elif rule.action.get("type") == "transfer":
                r["category"] = "Transfer (pick account)"
            r["category_source"] = f"rule: {rule.name}"
        elif default_acc in accounts:
            r["category"], r["category_source"] = accounts[default_acc].name, "payee"
        if r["category"]:
            auto += 1

    period_from = res.meta.get("period_from") or (res.rows[0]["date"] if res.rows else None)
    period_to = res.meta.get("period_to") or (res.rows[-1]["date"] if res.rows else None)
    preview = {
        "account_id": account.id, "format_id": fmt.id, "format_name": fmt.name,
        "sheet": res.sheet_name, "header_row": res.header_row, "reversed": res.reversed,
        "meta": {k: v for k, v in res.meta.items() if k not in ("account_number",)},
        "summary": res.summary, "warnings": res.warnings,
        "rows_found": len(res.rows), "rows_new": len(new_rows), "rows_duplicate": len(res.rows) - len(new_rows),
        "auto_categorized": auto, "period_from": period_from, "period_to": period_to,
        "opening_balance": opening, "closing_balance": closing,
        "checks": checks, "rows": res.rows, "skipped": res.skipped[:200], "skipped_count": len(res.skipped),
    }
    batch.account_id, batch.format_id = account.id, fmt.id
    batch.preview, batch.checks, batch.status = preview, checks, "preview"
    batch.rows_found, batch.rows_new, batch.rows_duplicate = preview["rows_found"], preview["rows_new"], preview["rows_duplicate"]
    s.commit()
    return preview


def statement_balances(res) -> tuple[int | None, int | None]:
    """Opening and closing balance of the statement: from the running balance column, or, for files
    without one (most card statements), from the summary: closing = what is owed; opening = closing − rows."""
    rows = res.rows
    if rows and rows[0]["balance"] is not None:
        return rows[0]["balance"] - rows[0]["amount"], rows[-1]["balance"]
    if rows and rows[-1]["balance"] is not None:
        return None, rows[-1]["balance"]
    sm, net = res.summary or {}, sum(r["amount"] for r in rows)
    opening, closing = sm.get("opening"), sm.get("closing")
    if closing is None and opening is not None:
        closing = opening + net
    if opening is None and closing is not None:
        opening = closing - net
    return opening, closing


def _statement_continuity(s: Session, res, account: Account, new_rows: list[dict], opening: int | None) -> dict:
    """For files without a running balance. Finds the committed statements just before and just after
    this one by period (so an older month can be imported later), then:
    - when the statement prints where it starts (an opening or previous balance), checks that it opens
      where the one before closed and closes where the one after opens;
    - when each statement bills only its own cycle (no balance carried over, like slice), checks that
      the periods join up with no days missing."""
    batches = [b for b in s.scalars(select(ImportBatch).where(
        ImportBatch.account_id == account.id, ImportBatch.status == "committed"))
        if b.period_from is not None and b.period_to is not None]
    if not batches:
        return _check("continuity", "Continuity", "skip", "First import for this account")
    if not new_rows:
        return _check("continuity", "Continuity", "pass", "Nothing new in this file; everything was already imported")
    meta, rows = res.meta or {}, res.rows
    p_from = meta.get("period_from") or (rows[0]["date"] if rows else None)
    p_to = meta.get("period_to") or (rows[-1]["date"] if rows else None)
    if not p_from or not p_to:
        return _check("continuity", "Continuity", "skip", "This file has no dates to compare")
    start, end = date.fromisoformat(p_from), date.fromisoformat(p_to)
    before = max((b for b in batches if b.period_to < start), key=lambda b: (b.period_to, b.id), default=None)
    after = min((b for b in batches if b.period_from > end), key=lambda b: (b.period_from, b.id), default=None)
    if before is None and after is None:
        return _check("continuity", "Continuity", "skip", "No earlier or later statement for this account to compare with")

    _, closing = statement_balances(res)
    day = lambda d: f"{d:%d %b %Y}"  # noqa: E731
    good, bad = [], []
    if "opening" in (res.summary or {}) and opening is not None:
        if before is not None and before.closing_balance is not None:
            if opening == before.closing_balance:
                good.append(f"It opens at {fmt_inr(opening)}, where your statement ending {day(before.period_to)} closed.")
            else:
                bad.append(f"Your statement ending {day(before.period_to)} closed at {fmt_inr(before.closing_balance)}, but this one "
                           f"opens at {fmt_inr(opening)}. A statement in between may be missing.")
        if after is not None and after.opening_balance is not None and closing is not None:
            if closing == after.opening_balance:
                good.append(f"It closes at {fmt_inr(closing)}, where your statement from {day(after.period_from)} opens.")
            else:
                bad.append(f"This one closes at {fmt_inr(closing)}, but your statement from {day(after.period_from)} opens at "
                           f"{fmt_inr(after.opening_balance)}. A statement in between may be missing.")
    elif meta.get("period_from"):
        # Each statement bills only its own period, so the periods must join up
        if before is not None:
            if (start - before.period_to).days <= 1:
                good.append(f"It follows on from your statement ending {day(before.period_to)}.")
            else:
                bad.append(f"Nothing is imported for {day(before.period_to + timedelta(days=1))} – {day(start - timedelta(days=1))}, "
                           "between your last statement and this one. A statement may be missing.")
        if after is not None:
            if (after.period_from - end).days <= 1:
                good.append(f"It leads into your statement from {day(after.period_from)}.")
            else:
                bad.append(f"Nothing is imported for {day(end + timedelta(days=1))} – {day(after.period_from - timedelta(days=1))}, "
                           "between this statement and your next one. A statement may be missing.")
    if not good and not bad:
        return _check("continuity", "Continuity", "skip", "This file has no balance or statement period to compare")
    return _check("continuity", "Continuity", "fail" if bad else "pass", " ".join(bad or good))


def _checks(s: Session, res, account: Account, new_rows: list[dict], opening: int | None = None) -> list[dict]:
    checks = []
    rows = res.rows
    # 1. Row-by-row running balance
    with_bal = [r for r in rows if r["balance"] is not None]
    if len(with_bal) == len(rows) and rows:
        bad = [rows[i]["row"] for i in range(1, len(rows)) if rows[i - 1]["balance"] + rows[i]["amount"] != rows[i]["balance"]]
        checks.append(_check("row_balance", "Row-by-row balance",
                             "pass" if not bad else "fail",
                             f"All {len(rows)} rows: previous balance + credit − debit = balance in that row" if not bad
                             else f"{len(bad)} row(s) don't follow from the previous balance, first at file row {bad[0]}"))
    else:
        checks.append(_check("row_balance", "Row-by-row balance", "skip", "This file has no running balance column"))

    # 2. Statement summary
    sm = res.summary
    if sm and rows:
        credits = sum(r["amount"] for r in rows if r["amount"] > 0)
        debits = -sum(r["amount"] for r in rows if r["amount"] < 0)
        problems = []
        if "credits" in sm and sm["credits"] != credits:
            problems.append(f"credits {fmt_inr(credits)} vs {fmt_inr(sm['credits'])} in summary")
        if "debits" in sm and sm["debits"] != debits:
            problems.append(f"debits {fmt_inr(debits)} vs {fmt_inr(sm['debits'])} in summary")
        if "credit_count" in sm and sm["credit_count"] != sum(1 for r in rows if r["amount"] > 0):
            problems.append("credit count differs")
        if "debit_count" in sm and sm["debit_count"] != sum(1 for r in rows if r["amount"] < 0):
            problems.append("debit count differs")
        if {"opening", "closing"} <= sm.keys() and sm["opening"] + credits - debits != sm["closing"]:
            problems.append("opening + credits − debits ≠ closing")
        if problems:
            detail = "; ".join(problems)
        elif {"opening", "closing"} <= sm.keys():
            detail = (f"Opening {fmt_inr(sm['opening'])} + credits {fmt_inr(credits)} − debits {fmt_inr(debits)} = "
                      f"{fmt_inr(sm['opening'] + credits - debits)}, matches the closing balance in the file")
        else:
            parts = [f"{name} {fmt_inr(v)}" for name, key, v in (("debits", "debits", debits), ("credits", "credits", credits)) if key in sm]
            detail = f"Rows add up to the statement's totals: {', '.join(parts) or 'no totals given'}"
            if "due" in sm:
                detail += f". Total due {fmt_inr(sm['due'])}"
        if not ({"debits", "credits", "credit_count", "debit_count"} & sm.keys() or {"opening", "closing"} <= sm.keys()):
            checks.append(_check("summary", "Statement total", "skip", "The summary has no totals to compare the rows with"))
        else:
            checks.append(_check("summary", "Statement total", "pass" if not problems else "fail", detail))
    else:
        checks.append(_check("summary", "Statement total", "skip", "This file has no summary block to compare against"))

    # 3. Continuity with what is already imported
    last = s.scalars(select(Transaction).where(
        Transaction.source_account_id == account.id, Transaction.statement_balance.is_not(None))
        .order_by(Transaction.date.desc(), Transaction.seq.desc(), Transaction.id.desc())).first()
    if last is None:
        # No running balance (card statements): compare with the statements around this one
        checks.append(_statement_continuity(s, res, account, new_rows, opening))
    elif not new_rows:
        checks.append(_check("continuity", "Continuity", "pass", "Nothing new in this file; everything was already imported"))
    else:
        first_new = new_rows[0]
        last_date = last.date.isoformat()
        if first_new["balance"] is None:
            checks.append(_check("continuity", "Continuity", "skip", "No balance column to compare"))
        elif first_new["date"] < last_date:
            checks.append(_check("continuity", "Continuity", "warn",
                                 f"New rows start on {first_new['date']}, before your last import ended ({last_date}). "
                                 "They may fill a gap; check them in the preview."))
        else:
            before = first_new["balance"] - first_new["amount"]
            gap_days = (date.fromisoformat(first_new["date"]) - last.date).days
            ok = before == last.statement_balance
            checks.append(_check("continuity", "Continuity", "pass" if ok else "fail",
                                 f"Your last import ended {last.date:%d %b %Y} at {fmt_inr(last.statement_balance)}; this file continues from the same balance."
                                 if ok else
                                 f"Your last import ended {last.date:%d %b %Y} at {fmt_inr(last.statement_balance)}, but this file's new rows start from "
                                 f"{fmt_inr(before)} ({gap_days} days later). Some transactions in between may be missing."))

    # 4. Account number
    file_last4 = res.meta.get("account_last4")
    if file_last4 and account.last4:
        ok = file_last4 == account.last4[-4:]
        checks.append(_check("account", "Account number", "pass" if ok else "fail",
                             f"Account number in the file ends in {file_last4}" + ("" if ok else f", but this account ends in {account.last4}")))
    elif file_last4:
        checks.append(_check("account", "Account number", "warn",
                              f"File is for an account ending {file_last4}; this account has no last 4 digits yet (they'll be saved on import)."))
    return checks


# ---------- opening balance ----------

def _refresh_opening(s: Session, account: Account, also_from: tuple = ()) -> bool:
    """The account starts where its earliest imported statement starts.

    Statements can be imported in any order, so when an older one comes in after a newer one, the
    opening balance moves back to the older statement's opening (and to zero when the last import is
    undone). An opening you typed yourself is never touched: we only replace one that came from a
    statement. Returns True if it changed."""
    batches = list(s.scalars(select(ImportBatch).where(
        ImportBatch.account_id == account.id, ImportBatch.status == "committed", ImportBatch.period_from.is_not(None))
        .order_by(ImportBatch.period_from, ImportBatch.id)))
    from_statements = {b.opening_balance for b in batches if b.opening_balance is not None} | set(also_from) | {0}
    current = ledger.opening_of(s, account.id)
    if current[0] not in from_statements:
        return False
    if not batches:
        new, when = 0, None
    elif batches[0].opening_balance is None:
        return False
    else:
        new, when = batches[0].opening_balance, batches[0].period_from - timedelta(days=1)
    if current == (new, when) or (current[0] == new == 0):
        return False
    ledger.set_opening(s, account, new, when)
    return True


# ---------- step 3: commit ----------

def commit(s: Session, batch: ImportBatch) -> dict:
    if batch.status != "preview" or not batch.account_id or not batch.format_id:
        raise ImportError_("Preview the import before committing it")
    account = s.get(Account, batch.account_id)
    fmt = s.get(StatementFormat, batch.format_id)
    preview = build_preview(s, batch, account, fmt)  # recompute: data may have changed since
    new_rows = [r for r in preview["rows"] if not r["duplicate"]]

    notes = []
    if not account.last4 and preview["meta"].get("account_last4"):
        account.last4 = preview["meta"]["account_last4"]
    account.default_format_id = fmt.id

    templates = payees.templates(s)
    active = rules_mod.active_rules(s)
    cache: dict = {}
    counts = {"rule": 0, "payee": 0, "pending": 0, "none": 0, "skipped": 0}
    for r in new_rows:
        ex = payees.extract(r["description"], templates)
        payee = payees.resolve(s, ex, cache)
        t = Transaction(
            date=date.fromisoformat(r["date"]), seq=r["seq"], source_account_id=account.id, source_amount=r["amount"],
            statement_balance=r["balance"], batch_id=batch.id, fingerprint=r["fingerprint"],
            raw_description=r["raw_description"], description=r["description"], type_code=r["type_code"],
            ref=r["ref"] or ex.ref, upi=ex.upi, payee=payee,
        )
        s.add(t)
        s.flush()
        counts[ledger.auto_categorize(s, t, active)] += 1

    batch.status = "committed"
    batch.committed_at = utcnow()
    batch.period_from = date.fromisoformat(preview["period_from"]) if preview["period_from"] else None
    batch.period_to = date.fromisoformat(preview["period_to"]) if preview["period_to"] else None
    batch.opening_balance, batch.closing_balance = preview["opening_balance"], preview["closing_balance"]
    s.flush()
    if _refresh_opening(s, account):
        notes.append(f"Opening balance set to {fmt_inr(ledger.opening_of(s, account.id)[0])} from the earliest statement")
    s.commit()
    return {
        "batch_id": batch.id, "imported": len(new_rows), "duplicates_skipped": preview["rows_duplicate"],
        "by_rule": counts["rule"], "by_payee": counts["payee"], "transfer_pending": counts["pending"],
        "uncategorized": counts["none"], "notes": notes,
    }


# ---------- undo ----------

def undo(s: Session, batch: ImportBatch) -> dict:
    if batch.status != "committed":
        raise ImportError_("Only a committed import can be undone")
    txns = list(s.scalars(select(Transaction).where(Transaction.batch_id == batch.id)))
    ids = {t.id for t in txns}
    restored = 0
    active = rules_mod.active_rules(s)
    for child in s.scalars(select(Transaction).where(Transaction.linked_to_id.in_(ids))):
        if child.id in ids:
            continue
        child.linked_to_id = None
        child.status = "uncategorized"
        child.categorized_by = None
        ledger.set_uncategorized(s, child)
        ledger.auto_categorize(s, child, active)
        restored += 1
    for t in txns:
        t.linked_to_id = None
    s.flush()
    for t in txns:
        s.delete(t)
    s.flush()
    batch.status = "undone"
    s.flush()
    # The opening balance follows the earliest statement still imported (zero when none is left)
    acc = s.get(Account, batch.account_id) if batch.account_id else None
    if acc:
        _refresh_opening(s, acc, also_from=(batch.opening_balance,) if batch.opening_balance is not None else ())
    s.commit()
    return {"removed": len(txns), "restored_linked": restored}
