import re

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, selectinload

from .. import activity, payees as payees_mod
from .. import rules as rules_mod
from ..db import get_session
from ..models import Payee, PayeeAlias, PayeeTemplate, Rule, Transaction
from . import account_paths, short_path

router = APIRouter(tags=["rules"])


class RuleIn(BaseModel):
    name: str
    match: str = "all"
    conditions: list[dict]
    action: dict
    enabled: bool = True
    priority: int | None = None


def _rule_out(r: Rule, paths: dict) -> dict:
    a = r.action or {}
    if a.get("type") == "split":
        targets = [f"{l.get('percent', '?')}% {short_path(paths.get(l.get('account_id'), '?'))}" for l in a.get("lines", [])]
    elif a.get("account_id"):
        targets = [short_path(paths.get(a["account_id"], "?"))]
    else:
        targets = ["(pick account)"] if a.get("type") == "transfer" else []
    return {"id": r.id, "name": r.name, "priority": r.priority, "enabled": r.enabled, "match": r.match,
            "conditions": r.conditions, "action": a, "targets": targets, "hit_count": r.hit_count}


def _validate(body: RuleIn):
    if body.match not in ("all", "any"):
        raise HTTPException(400, "match must be 'all' or 'any'")
    if not body.conditions:
        raise HTTPException(400, "Add at least one condition")
    for c in body.conditions:
        if c.get("op") not in rules_mod.OPS:
            raise HTTPException(400, f"Unknown operator {c.get('op')}")
        if c.get("op") == "regex":
            try:
                re.compile(str(c.get("value")))
            except re.error as e:
                raise HTTPException(400, f"Bad pattern: {e}") from e
    t = body.action.get("type")
    if t not in ("category", "split", "transfer"):
        raise HTTPException(400, "Action must be category, split or transfer")
    if t == "category" and not body.action.get("account_id"):
        raise HTTPException(400, "Pick an account for this rule")
    if t == "split":
        lines = body.action.get("lines") or []
        if len(lines) < 2:
            raise HTTPException(400, "A split needs at least two lines")
        if abs(sum(float(l.get("percent", 0)) for l in lines) - 100) > 0.01:
            raise HTTPException(400, "Split percentages must add up to 100")


@router.get("/rules")
def list_rules(s: Session = Depends(get_session)):
    paths = account_paths(s)
    return [_rule_out(r, paths) for r in s.scalars(select(Rule).order_by(Rule.priority, Rule.id))]


@router.post("/rules")
def create_rule(body: RuleIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Rule added") as _t:
        _validate(body)
        prio = body.priority if body.priority is not None else (s.scalar(select(func.max(Rule.priority))) or 0) + 10
        r = Rule(name=body.name.strip() or "Rule", match=body.match, conditions=body.conditions, action=body.action,
                 enabled=body.enabled, priority=prio)
        s.add(r)
        s.commit()
        return _rule_out(r, account_paths(s))


@router.put("/rules/{rid}")
def update_rule(rid: int, body: RuleIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Rule edited") as _t:
        r = s.get(Rule, rid)
        if not r:
            raise HTTPException(404, "Rule not found")
        _validate(body)
        r.name, r.match, r.conditions, r.action, r.enabled = body.name.strip() or r.name, body.match, body.conditions, body.action, body.enabled
        if body.priority is not None:
            r.priority = body.priority
        s.commit()
        return _rule_out(r, account_paths(s))


@router.delete("/rules/{rid}")
def delete_rule(rid: int, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Rule deleted") as _t:
        r = s.get(Rule, rid)
        if not r:
            raise HTTPException(404, "Rule not found")
        s.execute(update(Transaction).where(Transaction.rule_id == rid).values(rule_id=None))
        s.delete(r)
        s.commit()
        return {"ok": True}


class OrderIn(BaseModel):
    ids: list[int]


@router.post("/rules/reorder")
def reorder(body: OrderIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Rules reordered") as _t:
        for i, rid in enumerate(body.ids):
            r = s.get(Rule, rid)
            if r:
                r.priority = (i + 1) * 10
        s.commit()
        return {"ok": True}


class TestIn(BaseModel):
    match: str = "all"
    conditions: list[dict]


@router.post("/rules/test")
def test_rule(body: TestIn, s: Session = Depends(get_session)):
    probe = Rule(name="test", match=body.match, conditions=body.conditions, action={})
    hits = []
    q = select(Transaction).options(selectinload(Transaction.payee)).where(
        Transaction.source_account_id.is_not(None), Transaction.status != "linked").order_by(Transaction.date.desc())
    total = 0
    for t in s.scalars(q):
        if rules_mod.matches(probe, rules_mod.context(t)):
            total += 1
            if len(hits) < 25:
                hits.append({"id": t.id, "date": t.date.isoformat(), "payee": t.payee.name if t.payee else None,
                             "description": t.description, "amount": t.source_amount,
                             "manual": t.categorized_by == "manual"})
    return {"count": total, "items": hits}


# ----- payees & aliases -----

class PayeePatch(BaseModel):
    name: str | None = None
    account_id: int | None = None
    clear_account: bool = False


class AliasIn(BaseModel):
    text: str


class MergeIn(BaseModel):
    from_id: int
    into_id: int


def _payee_rows(s: Session, query) -> list[dict]:
    counts = dict(s.execute(select(Transaction.payee_id, func.count()).group_by(Transaction.payee_id)).all())
    upis = dict(s.execute(select(Transaction.payee_id, func.count(func.distinct(func.upper(Transaction.upi))))
                          .where(Transaction.upi.is_not(None)).group_by(Transaction.payee_id)).all())
    paths = account_paths(s)
    return [{"id": p.id, "name": p.name, "account_id": p.account_id,
             "account": short_path(paths[p.account_id]) if p.account_id else None,
             "aliases": [{"id": a.id, "key": a.key, "kind": a.kind, "manual": a.manual} for a in p.aliases],
             "count": counts.get(p.id, 0), "upi_count": upis.get(p.id, 0)}
            for p in s.scalars(query)]


@router.get("/payees")
def list_payees(q: str | None = None, s: Session = Depends(get_session)):
    query = select(Payee).options(selectinload(Payee.aliases)).order_by(Payee.name)
    if q:
        query = query.where(Payee.name.ilike(f"%{q}%"))
    return _payee_rows(s, query)


@router.get("/payees/{pid}")
def get_payee(pid: int, s: Session = Depends(get_session)):
    rows = _payee_rows(s, select(Payee).options(selectinload(Payee.aliases)).where(Payee.id == pid))
    if not rows:
        raise HTTPException(404, "Payee not found")
    return rows[0]


@router.post("/payees/{pid}/split")
def split_payee(pid: int, response: Response, s: Session = Depends(get_session)):
    """One payee per UPI ID, for different people the bank showed under the same short name."""
    with activity.tracked(s, response, "Payee split by UPI ID") as _t:
        p = s.get(Payee, pid)
        if not p:
            raise HTTPException(404, "Payee not found")
        created = payees_mod.split_by_upi(s, p)
        s.commit()
        return {"kept": p.name, "created": [{"id": n.id, "name": n.name} for n in created]}


@router.patch("/payees/{pid}")
def patch_payee(pid: int, body: PayeePatch, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Payee updated") as _t:
        p = s.get(Payee, pid)
        if not p:
            raise HTTPException(404, "Payee not found")
        if body.name and body.name.strip() and body.name.strip() != p.name:
            new = body.name.strip()
            if s.scalars(select(Payee.id).where(Payee.name == new, Payee.id != p.id)).first():
                raise HTTPException(400, f"Another payee is already called “{new}”. Merge them instead.")
            payees_mod.rename_in_rules(s, p.name, new)
            p.name = new
        if body.clear_account:
            p.account_id = None
        elif body.account_id:
            p.account_id = body.account_id
        s.commit()
        return {"ok": True}


@router.post("/payees/{pid}/aliases")
def add_alias(pid: int, body: AliasIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Name/UPI added") as _t:
        p = s.get(Payee, pid)
        if not p or not body.text.strip():
            raise HTTPException(400, "Payee and alias text are required")
        payees_mod.add_alias(s, p, body.text)
        s.commit()
        return {"ok": True}


@router.delete("/aliases/{aid}")
def delete_alias(aid: int, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Name/UPI removed") as _t:
        a = s.get(PayeeAlias, aid)
        if a:
            s.delete(a)
            s.commit()
        return {"ok": True}


@router.post("/payees/merge")
def merge(body: MergeIn, response: Response, s: Session = Depends(get_session)):
    with activity.tracked(s, response, "Payees merged") as _t:
        src, dst = s.get(Payee, body.from_id), s.get(Payee, body.into_id)
        if not src or not dst or src.id == dst.id:
            raise HTTPException(400, "Pick two different payees")
        s.execute(update(Transaction).where(Transaction.payee_id == src.id).values(payee_id=dst.id))
        s.execute(update(PayeeAlias).where(PayeeAlias.payee_id == src.id).values(payee_id=dst.id))
        if not dst.account_id and src.account_id:
            dst.account_id = src.account_id
        s.flush()
        s.delete(src)
        s.flush()
        from .. import ledger
        for t in s.scalars(select(Transaction).where(Transaction.payee_id == dst.id)):
            ledger.auto_categorize(s, t)  # the merged payee's rules / default account now apply
        s.commit()
        return {"ok": True}


# ----- payee templates -----

class TemplateIn(BaseModel):
    name: str
    pattern: str
    payee_override: str | None = None
    example: str | None = None


class TemplateTest(BaseModel):
    pattern: str
    text: str


@router.get("/templates")
def list_templates(s: Session = Depends(get_session)):
    return [{"id": t.id, "name": t.name, "pattern": t.pattern, "payee_override": t.payee_override,
             "example": t.example, "builtin": t.builtin, "priority": t.priority,
             "example_payee": payees_mod.extract(t.example, [t]).payee if t.example else None}
            for t in payees_mod.templates(s)]


@router.post("/templates")
def create_template(body: TemplateIn, s: Session = Depends(get_session)):
    try:
        re.compile(body.pattern)
    except re.error as e:
        raise HTTPException(400, f"Bad pattern: {e}") from e
    if "(?P<payee>" not in body.pattern and not body.payee_override:
        raise HTTPException(400, "The pattern needs a (?P<payee>...) group, or a fixed payee name")
    # Custom templates run before built-ins
    t = PayeeTemplate(name=body.name, pattern=body.pattern, payee_override=body.payee_override or None,
                      example=body.example, priority=(s.scalar(select(func.min(PayeeTemplate.priority))) or 10) - 1)
    s.add(t)
    s.commit()
    return {"id": t.id}


@router.delete("/templates/{tid}")
def delete_template(tid: int, s: Session = Depends(get_session)):
    t = s.get(PayeeTemplate, tid)
    if not t:
        raise HTTPException(404, "Template not found")
    if t.builtin:
        raise HTTPException(400, "Built-in templates can't be deleted")
    s.delete(t)
    s.commit()
    return {"ok": True}


@router.post("/templates/test")
def test_template(body: TemplateTest):
    try:
        m = re.search(body.pattern, body.text, re.I)
    except re.error as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "matched": bool(m), "groups": m.groupdict() if m else {}}
