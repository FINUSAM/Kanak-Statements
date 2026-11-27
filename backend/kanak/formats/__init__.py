"""Statement formats: built-in JSON recipes plus user-made custom ones."""
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import StatementFormat

BUILTIN_DIR = Path(__file__).parent / "builtin"

REQUIRED_KEYS = ("header", "columns", "amount_style")
AMOUNT_STYLES = ("debit_credit", "signed", "amount_drcr_column", "amount_drcr_suffix")


def load_builtin_specs() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(BUILTIN_DIR.glob("*.json"))]


def sync_builtin_formats(s: Session) -> None:
    """Insert or refresh built-in formats from the JSON files (keyed by key + version)."""
    for spec in load_builtin_specs():
        row = s.scalars(select(StatementFormat).where(
            StatementFormat.key == spec["key"], StatementFormat.version == spec["version"])).first()
        if row is None:
            s.add(StatementFormat(key=spec["key"], version=spec["version"], name=spec["name"], builtin=True, spec=spec))
        else:
            row.name, row.spec, row.builtin = spec["name"], spec, True
    s.commit()


def validate_spec(spec: dict) -> list[str]:
    errors = []
    for k in REQUIRED_KEYS:
        if not spec.get(k):
            errors.append(f"Missing '{k}'")
    cols = spec.get("columns", {})
    if not cols.get("date"):
        errors.append("A date column is required")
    style = spec.get("amount_style")
    if style and style not in AMOUNT_STYLES:
        errors.append(f"Unknown amount style '{style}'")
    if style == "debit_credit" and not (cols.get("debit") or cols.get("credit")):
        errors.append("Debit/credit style needs a debit or credit column")
    if style in ("signed", "amount_drcr_suffix") and not cols.get("amount"):
        errors.append("This amount style needs an amount column")
    if style == "amount_drcr_column" and not (cols.get("amount") and cols.get("drcr")):
        errors.append("This amount style needs an amount column and a Dr/Cr column")
    header = [h.strip().lower() for h in spec.get("header", [])]
    for key, name in cols.items():
        if name and name.strip().lower() not in header:
            errors.append(f"Column '{name}' (for {key}) is not in the header list")
    return errors
