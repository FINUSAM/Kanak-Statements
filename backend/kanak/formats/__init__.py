"""Statement formats: built-in JSON recipes plus user-made custom ones."""
import json
import re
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


def _validate_lines(spec: dict) -> list[str]:
    import re
    errors = []
    ps = spec.get("pdf") or {}
    shapes = ps.get("records") or ([ps["record"]] if ps.get("record") else [])
    if not shapes:
        return ["A lines-mode PDF format needs 'pdf.record': a list of regexes, one per line of a transaction"]
    groups = set()
    for shape in shapes:
        for pat in shape:
            try:
                groups |= set(re.compile(pat).groupindex)
            except re.error as e:
                errors.append(f"Bad regex {pat!r}: {e}")
    for g in ("date", "amount"):
        if not errors and g not in groups:
            errors.append(f"The record regexes need a (?P<{g}>...) group")
    for key in ("ignore",):
        for pat in ps.get(key, []):
            try:
                re.compile(pat)
            except re.error as e:
                errors.append(f"Bad regex in {key} {pat!r}: {e}")
    for key in ("credit_if", "debit_if", "continuation"):
        if ps.get(key):
            try:
                re.compile(ps[key])
            except re.error as e:
                errors.append(f"Bad regex in {key}: {e}")
    for sec in ps.get("sections", []):
        try:
            re.compile(sec.get("match", ""))
        except re.error as e:
            errors.append(f"Bad regex in sections: {e}")
        if sec.get("sign", "debit") not in ("debit", "credit"):
            errors.append("A section's sign must be 'debit' or 'credit'")
    return errors


def validate_spec(spec: dict) -> list[str]:
    if (spec.get("pdf") or {}).get("mode") == "lines":
        return _validate_lines(spec)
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
        if name and re.sub(r"#\d+$", "", name.strip().lower()) not in header:
            errors.append(f"Column '{name}' (for {key}) is not in the header list")
    return errors
