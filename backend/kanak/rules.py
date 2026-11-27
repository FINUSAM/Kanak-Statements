"""Rule evaluation. Rules run in priority order; the first match wins.

Condition: {"field": payee|description|raw|type_code|ref|upi|amount|direction|account_id,
            "op": equals|not_equals|contains|starts_with|ends_with|regex|in|gt|lt|between,
            "value": ...}
Action:    {"type": "category", "account_id": 12}
           {"type": "split", "lines": [{"account_id": 12, "percent": 50}, {"account_id": 30, "percent": 50}]}
           {"type": "transfer", "account_id": 7 | null}   # null = "a transfer, pick the account later"
"""
import re
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Rule, Transaction

TEXT_FIELDS = ("payee", "description", "raw", "type_code", "ref", "upi", "direction")
OPS = ("equals", "not_equals", "contains", "starts_with", "ends_with", "regex", "in", "gt", "lt", "between")


def context(t: Transaction, payee_name: str | None = None) -> dict:
    return {
        "payee": payee_name if payee_name is not None else (t.payee.name if t.payee else ""),
        "description": t.description or "",
        "raw": t.raw_description or "",
        "type_code": t.type_code or "",
        "ref": t.ref or "",
        "upi": t.upi or "",
        "amount": Decimal(abs(t.source_amount)) / 100,
        "direction": "in" if t.source_amount > 0 else "out",
        "account_id": t.source_account_id,
    }


def _num(v) -> Decimal:
    return Decimal(str(v).replace(",", "").strip())


def check(cond: dict, ctx: dict) -> bool:
    field, op, val = cond.get("field"), cond.get("op"), cond.get("value")
    if field not in ctx:
        return False
    actual = ctx[field]
    try:
        if field == "amount":
            if op == "equals":
                return actual == _num(val)
            if op == "gt":
                return actual > _num(val)
            if op == "lt":
                return actual < _num(val)
            if op == "between":
                lo, hi = (val if isinstance(val, list) else str(val).split(","))[:2]
                return _num(lo) <= actual <= _num(hi)
            return False
        if field == "account_id":
            ids = val if isinstance(val, list) else [val]
            hit = actual in [int(x) for x in ids if x not in (None, "")]
            return hit if op in ("equals", "in") else (not hit if op == "not_equals" else False)
        a = str(actual or "").lower()
        if op == "regex":
            return re.search(str(val), str(actual or ""), re.I) is not None
        if op == "in":
            items = val if isinstance(val, list) else str(val).split(",")
            return a in [str(x).strip().lower() for x in items]
        v = str(val or "").lower()
        return {
            "equals": a == v,
            "not_equals": a != v,
            "contains": v in a,
            "starts_with": a.startswith(v),
            "ends_with": a.endswith(v),
        }.get(op, False)
    except (re.error, ArithmeticError, ValueError, TypeError):
        return False


def matches(rule: Rule, ctx: dict) -> bool:
    conds = rule.conditions or []
    if not conds:
        return False
    results = (check(c, ctx) for c in conds)
    return all(results) if rule.match != "any" else any(results)


def active_rules(s: Session) -> list[Rule]:
    return list(s.scalars(select(Rule).where(Rule.enabled.is_(True)).order_by(Rule.priority, Rule.id)))


def first_match(rules: list[Rule], ctx: dict) -> Rule | None:
    for r in rules:
        if matches(r, ctx):
            return r
    return None


def counter_lines(action: dict, source_amount: int) -> list[tuple[int, int]] | None:
    """Turn a rule action into counter lines [(account_id, amount)] summing to -source_amount.

    Returns None when the action has no concrete destination (e.g. transfer with no account).
    """
    total = -source_amount
    typ = action.get("type")
    if typ in ("category", "transfer"):
        acc = action.get("account_id")
        return [(int(acc), total)] if acc else None
    if typ == "split":
        lines = [l for l in action.get("lines", []) if l.get("account_id")]
        if not lines:
            return None
        out, used = [], 0
        for i, l in enumerate(lines):
            if i == len(lines) - 1:
                amt = total - used
            elif l.get("amount") is not None:
                amt = int(round(float(l["amount"]) * 100)) * (1 if total >= 0 else -1)
            else:
                amt = int(round(total * float(l.get("percent", 0)) / 100))
            used += amt
            out.append((int(l["account_id"]), amt))
        return out
    return None
