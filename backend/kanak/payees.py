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


def resolve(s: Session, ex: Extracted, cache: dict | None = None) -> Payee:
    """Find the payee via UPI alias, name alias, or exact name; create it if new."""
    cache = cache if cache is not None else {}
    keys = [k for k in (alias_key(ex.upi), alias_key(ex.payee)) if k]
    for k in keys:
        if k in cache:
            return cache[k]
        al = s.scalars(select(PayeeAlias).where(PayeeAlias.key == k)).first()
        if al:
            cache[k] = al.payee
            return al.payee
    p = s.scalars(select(Payee).where(Payee.name == ex.payee)).first()
    if p is None:
        p = Payee(name=ex.payee)
        s.add(p)
        s.flush()
    # Remember both the name and the UPI ID. Banks truncate names (SBI keeps 8 chars), so
    # several people can share a name; the UPI alias lets the user split them apart later.
    for k in keys:
        if not s.scalars(select(PayeeAlias).where(PayeeAlias.key == k)).first():
            s.add(PayeeAlias(payee_id=p.id, key=k))
    s.flush()
    for k in keys:
        cache[k] = p
    return p


def add_alias(s: Session, payee: Payee, text: str) -> PayeeAlias:
    """Point a raw name / UPI ID at this payee, and move past transactions that used it."""
    from .models import Transaction  # local import to avoid a cycle
    key = alias_key(text)
    existing = s.scalars(select(PayeeAlias).where(PayeeAlias.key == key)).first()
    old_payee = existing.payee if existing else None
    if existing:
        existing.payee_id = payee.id
        al = existing
    else:
        al = PayeeAlias(payee_id=payee.id, key=key)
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
