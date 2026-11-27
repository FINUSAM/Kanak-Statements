"""Pull a clean payee out of a narration, then resolve it through aliases."""
import re
from dataclasses import dataclass
from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Payee, PayeeAlias, PayeeTemplate


@dataclass
class Extracted:
    payee: str
    upi: str | None = None
    ref: str | None = None
    template_id: int | None = None


def alias_key(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().upper()


def pretty_name(raw: str) -> str:
    s = re.sub(r"\s+", " ", raw).strip(" -/*.")
    s = re.sub(r"\.\.\.$", "", s).strip()
    if s.isupper() or s.islower():
        s = " ".join(w if any(ch.isdigit() for ch in w) else w.capitalize() for w in s.split(" "))
    return s[:120] or "Unknown"


@lru_cache(maxsize=512)
def _compile(p: str) -> re.Pattern:
    return re.compile(p, re.I)


def extract(description: str, templates: list[PayeeTemplate]) -> Extracted:
    for t in templates:
        try:
            m = _compile(t.pattern).search(description)
        except re.error:
            continue
        if not m:
            continue
        g = m.groupdict()
        name = t.payee_override or g.get("payee") or ""
        if not name.strip():
            continue
        upi = (g.get("upi") or "").strip() or None
        return Extracted(pretty_name(name), upi.lower() if upi else None, (g.get("ref") or None), t.id)
    # Fallback: drop long numbers and punctuation noise
    s = re.sub(r"\d{6,}", " ", description)
    s = re.sub(r"[*/_|]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" -")
    return Extracted(pretty_name(s[:40]) if s else "Unknown")


def templates(s: Session) -> list[PayeeTemplate]:
    return list(s.scalars(select(PayeeTemplate).order_by(PayeeTemplate.priority, PayeeTemplate.id)))


def _alias(s: Session, key: str) -> PayeeAlias | None:
    return s.scalars(select(PayeeAlias).where(PayeeAlias.key == key)).first() if key else None


def _has_upi(s: Session, payee_id: int) -> bool:
    return s.scalars(select(PayeeAlias.id).where(PayeeAlias.payee_id == payee_id, PayeeAlias.kind == "upi")).first() is not None


def unique_name(s: Session, name: str, upi: str | None) -> str:
    """'Muhammed' if free, else 'Muhammed (muhammedfi)' so each UPI ID gets its own payee."""
    taken = lambda n: s.scalars(select(Payee.id).where(Payee.name == n)).first() is not None  # noqa: E731
    if not taken(name):
        return name
    base = f"{name} ({upi.lower()})" if upi else name
    cand, n = base, 2
    while taken(cand):
        cand, n = f"{base} {n}", n + 1
    return cand[:120]


def resolve(s: Session, ex: Extracted, cache: dict | None = None) -> Payee:
    """Find or create the payee for an extracted narration.

    With a UPI ID, the UPI ID decides who it is: banks cut names short (SBI keeps 8
    characters), so many different people show up as e.g. "MUHAMMED". A bare name only
    joins an existing payee if the user linked that name on purpose, or that payee has
    no UPI IDs yet. Without a UPI ID, the name decides.
    """
    cache = cache if cache is not None else {}
    upi_k, name_k = alias_key(ex.upi), alias_key(ex.payee)
    if upi_k and upi_k in cache:
        return cache[upi_k]
    if not upi_k and name_k in cache:
        return cache[name_k]

    p: Payee | None = None
    if upi_k:
        al = _alias(s, upi_k)
        if al:
            p = al.payee
        else:
            named = _alias(s, name_k)
            if named and (named.manual or not _has_upi(s, named.payee_id)):
                p = named.payee
            else:
                same = s.scalars(select(Payee).where(Payee.name == ex.payee)).first()
                if same and not _has_upi(s, same.id) and not named:
                    p = same
            if p is None:
                p = Payee(name=unique_name(s, ex.payee, ex.upi))
                s.add(p)
                s.flush()
            s.add(PayeeAlias(payee_id=p.id, key=upi_k, kind="upi"))
            if name_k and not named:
                s.add(PayeeAlias(payee_id=p.id, key=name_k, kind="name"))
            s.flush()
        cache[upi_k] = p
        return p

    al = _alias(s, name_k)
    if al:
        p = al.payee
    else:
        p = s.scalars(select(Payee).where(Payee.name == ex.payee)).first()
        if p is None:
            p = Payee(name=ex.payee)
            s.add(p)
            s.flush()
        if name_k:
            s.add(PayeeAlias(payee_id=p.id, key=name_k, kind="name"))
            s.flush()
    cache[name_k] = p
    return p


def split_by_upi(s: Session, payee: Payee) -> list[Payee]:
    """Give each UPI ID under this payee its own payee (for names merged by truncation).

    The UPI ID with the most transactions (plus rows without a UPI ID) stays on this payee.
    Moved rows are re-categorized unless they were set by hand.
    """
    from . import ledger
    from .models import Transaction
    rows = list(s.scalars(select(Transaction).where(Transaction.payee_id == payee.id)))
    groups: dict[str, list] = {}
    for t in rows:
        if t.upi:
            groups.setdefault(alias_key(t.upi), []).append(t)
    if len(groups) < 2:
        return []
    keep = max(groups, key=lambda k: len(groups[k]))
    created = []
    for key, txns in groups.items():
        if key == keep:
            continue
        new = Payee(name=unique_name(s, payee.name, txns[0].upi))
        s.add(new)
        s.flush()
        al = _alias(s, key)
        if al:
            al.payee_id, al.kind = new.id, "upi"
        else:
            s.add(PayeeAlias(payee_id=new.id, key=key, kind="upi"))
        for t in txns:
            t.payee_id = new.id
        s.flush()
        for t in txns:
            s.refresh(t)
            ledger.auto_categorize(s, t)
        created.append(new)
    keep_alias = _alias(s, keep)
    if keep_alias:
        keep_alias.kind = "upi"
    s.flush()
    return created


def rename_in_rules(s: Session, old: str, new: str) -> int:
    """Rules that name a payee keep working after the payee is renamed."""
    from sqlalchemy.orm.attributes import flag_modified
    from .models import Rule
    changed = 0
    for r in s.scalars(select(Rule)):
        conds, touched = [], False
        for c in r.conditions or []:
            c = dict(c)
            if c.get("field") == "payee":
                v = c.get("value")
                if isinstance(v, str) and v.strip().lower() == old.lower() and c.get("op") in ("equals", "not_equals"):
                    c["value"], touched = new, True
                elif isinstance(v, list) and any(isinstance(x, str) and x.strip().lower() == old.lower() for x in v):
                    c["value"] = [new if isinstance(x, str) and x.strip().lower() == old.lower() else x for x in v]
                    touched = True
                elif isinstance(v, str) and c.get("op") == "in" and old.lower() in [x.strip().lower() for x in v.split(",")]:
                    c["value"] = ",".join(new if x.strip().lower() == old.lower() else x for x in v.split(","))
                    touched = True
            conds.append(c)
        if touched:
            r.conditions = conds
            flag_modified(r, "conditions")
            if r.name == old:
                r.name = new
            changed += 1
    return changed


def add_alias(s: Session, payee: Payee, text: str) -> PayeeAlias:
    """Point a raw name / UPI ID at this payee, and move past transactions that used it."""
    from .models import Transaction  # local import to avoid a cycle
    key = alias_key(text)
    existing = s.scalars(select(PayeeAlias).where(PayeeAlias.key == key)).first()
    old_payee = existing.payee if existing else None
    looks_upi = "@" in key or s.scalars(select(Transaction.id).where(func.upper(Transaction.upi) == key)).first() is not None
    if existing:
        existing.payee_id, existing.manual = payee.id, True
        if looks_upi:
            existing.kind = "upi"
        al = existing
    else:
        al = PayeeAlias(payee_id=payee.id, key=key, kind="upi" if looks_upi else "name", manual=True)
        s.add(al)
    s.flush()
    moved = [t for t in s.scalars(select(Transaction).where(func.upper(Transaction.upi) == key))]
    if old_payee and old_payee.id != payee.id and alias_key(old_payee.name) == key:
        moved += list(s.scalars(select(Transaction).where(Transaction.payee_id == old_payee.id)))
    for t in moved:
        t.payee_id = payee.id
    s.flush()
    if moved:
        from . import ledger  # re-run categorisation for rows that were not set by hand
        for t in {t.id: t for t in moved}.values():
            s.refresh(t)
            ledger.auto_categorize(s, t)
    return al
