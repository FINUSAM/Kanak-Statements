"""HTTP routes. All money values in and out are integer paise."""
from datetime import date

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Account


def account_paths(s: Session) -> dict[int, str]:
    accounts = {a.id: a for a in s.scalars(select(Account))}
    cache: dict[int, str] = {}

    def path(i: int) -> str:
        if i not in cache:
            a = accounts[i]
            cache[i] = a.name if a.parent_id is None else f"{path(a.parent_id)} › {a.name}"
        return cache[i]
    return {i: path(i) for i in accounts}


def short_path(full: str) -> str:
    """'Expenses › Food › Groceries' -> 'Food › Groceries' (drop the root)."""
    parts = full.split(" › ")
    return " › ".join(parts[1:]) if len(parts) > 1 else full


def account_labels(s: Session) -> dict[int, str]:
    """Account names as shown in lists: 'Bank accounts › Slice', 'Credit cards › Slice' (two accounts can share a name)."""
    return {i: short_path(p) for i, p in account_paths(s).items()}


class LineIn(BaseModel):
    account_id: int
    amount: int
    memo: str | None = None


def parse_month(m: str | None) -> tuple[date, date] | None:
    if not m:
        return None
    from ..reports import month_bounds
    return month_bounds(m)
