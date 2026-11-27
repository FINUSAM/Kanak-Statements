"""Apply a statement format (a JSON "recipe") to the raw grid of a file.

A format spec looks like:
{
  "header": ["Date", "Details", ...],         # cells that must all appear in ONE row
  "columns": {"date": "Date", "description": "Details", "ref": ..., "debit": ..., "credit": ...,
              "balance": ..., "amount": ..., "drcr": ...},
  "amount_style": "debit_credit" | "signed" | "amount_drcr_column" | "amount_drcr_suffix",
  "invert_sign": false,                        # e.g. card files where purchases are positive
  "date_formats": ["%d/%m/%Y"],
  "stop_at": ["Statement Summary"],            # stop reading at a row starting with this text
  "description": {"join_lines": "nospace", "type_code": "<regex with code/rest groups>", "strip": ["<regex>"]},
  "meta": {"account_number": "Account Number", "period": "Statement From"},
  "summary": {"anchor": "Brought Forward", "fields": {"opening": "Brought Forward", ...}},
  "dedupe": ["ref"] | ["date", "amount", "balance"],
  "detect": {"text_any": ["State Bank of India"]}
}
Columns are found by header NAME, so a bank reordering columns does not break anything.
"""
import re
from dataclasses import dataclass, field

from ..money import COMMON_DATE_FORMATS, balance_paise, parse_amount, parse_date
from ..readers import Sheet

DATE_TOKEN = re.compile(r"\d{1,2}[-/ .](?:\d{1,2}|[A-Za-z]{3,9})[-/ .]'?\d{2,4}")


def norm(v) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v)).strip().lower()


@dataclass
class HeaderHit:
    sheet_index: int
    row_index: int
    col: dict  # normalised header name -> column index


@dataclass
class ParseResult:
    rows: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    summary: dict = field(default_factory=dict)
    sheet_name: str = ""
    header_row: int = 0  # 1-based, as a user sees it in Excel
    reversed: bool = False
    warnings: list[str] = field(default_factory=list)


def find_header(sheets: list[Sheet], header: list[str], max_scan: int = 80) -> HeaderHit | None:
    want = [norm(h) for h in header if norm(h)]
    if not want:
        return None
    for si, sh in enumerate(sheets):
        for ri, row in enumerate(sh.rows[:max_scan]):
            cells = [norm(c) for c in row]
            if all(w in cells for w in want):
                return HeaderHit(si, ri, {c: i for i, c in enumerate(cells) if c})
    return None


def detect(sheets: list[Sheet], spec: dict) -> tuple[int, list[str]]:
    """Score 0-100 for how well a format matches this file, plus human reasons."""
    hit = find_header(sheets, spec.get("header", []))
    if not hit:
        return 0, []
    score = 70
    reasons = [f"Header row found at row {hit.row_index + 1} with all {len(spec['header'])} expected column names"]
    texts = spec.get("detect", {}).get("text_any", [])
    if texts:
        blob = " ".join(norm(c) for sh in sheets for r in sh.rows[:60] for c in r)
        found = [t for t in texts if norm(t) in blob]
        if found:
            score += 30
            reasons.append(f"Found “{found[0]}” in the bank info rows")
    else:
        score += 10
    return min(score, 100), reasons


def _col(hit: HeaderHit, spec: dict, key: str) -> int | None:
    name = spec.get("columns", {}).get(key)
    if not name:
        return None
    return hit.col.get(norm(name))


def _get(row: list, idx: int | None):
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def clean_description(raw, dspec: dict) -> tuple[str, str | None]:
    """Return (cleaned description, type code)."""
    s = "" if raw is None else str(raw)
    if dspec.get("join_lines", "space") == "nospace":
        s = re.sub(r"\r?\n ?", "", s)
    else:
        s = re.sub(r"\s*\r?\n\s*", " ", s)
    s = s.replace("\t", " ").strip()
    code = None
    tc = dspec.get("type_code")
    if tc:
        m = re.match(tc, s)
        if m:
            code = re.sub(r"\s+", " ", m.group("code")).strip()
            s = m.group("rest")
    for pat in dspec.get("strip", []):
        s = re.sub(pat, "", s)
    s = re.sub(r"\s{2,}", " ", s).strip()
    return s, code


def _amount(row, hit, spec) -> int | None:
    style = spec.get("amount_style", "debit_credit")
    if style == "debit_credit":
        dr = parse_amount(_get(row, _col(hit, spec, "debit")))[0]
        cr = parse_amount(_get(row, _col(hit, spec, "credit")))[0]
        if dr is None and cr is None:
            return None
        amt = abs(cr or 0) - abs(dr or 0)
    elif style == "signed":
        amt = parse_amount(_get(row, _col(hit, spec, "amount")))[0]
    elif style == "amount_drcr_column":
        amt = parse_amount(_get(row, _col(hit, spec, "amount")))[0]
        flag = norm(_get(row, _col(hit, spec, "drcr")))
        if amt is None or not flag:
            return None
        amt = -abs(amt) if flag.startswith("d") else abs(amt)
    elif style == "amount_drcr_suffix":
        amt, suffix = parse_amount(_get(row, _col(hit, spec, "amount")))
        if amt is None:
            return None
        amt = -abs(amt) if suffix == "D" else abs(amt)
    else:
        raise ValueError(f"Unknown amount_style {style}")
    if amt is None:
        return None
    return -amt if spec.get("invert_sign") else amt


def _meta(rows: list[list], labels: dict) -> dict:
    out = {}
    for key, label in labels.items():
        lab = norm(label)
        for r in rows:
            for ci, c in enumerate(r):
                txt = norm(c)
                if not txt.startswith(lab):
                    continue
                raw =re.sub(r"\s+", " ", str(c)).strip()
                after = raw[len(label):] if raw.lower().startswith(label.lower()) else raw
                if ":" in after:
                    val = after.split(":", 1)[1].strip()
                else:
                    val = next((str(x).strip() for x in r[ci + 1:] if x not in (None, "")), "")
                if val:
                    out[key] = val
                    break
            if key in out:
                break
    if "account_number" in out:
        digits = re.sub(r"\D", "", out["account_number"])
        out["account_last4"] = digits[-4:] if len(digits) >= 4 else None
    if "period" in out:
        found = [parse_date(t) for t in DATE_TOKEN.findall(out["period"])]
        found = [d for d in found if d]
        if len(found) >= 2:
            out["period_from"], out["period_to"] = found[0].isoformat(), found[1].isoformat()
    return out


def _summary(rows: list[list], sspec: dict, start: int) -> dict:
    anchor = norm(sspec.get("anchor"))
    if not anchor:
        return {}
    for ri in range(start, len(rows)):
        cells = [norm(c) for c in rows[ri]]
        if not any(c.startswith(anchor) for c in cells):
            continue
        if ri + 1 >= len(rows):
            return {}
        values = rows[ri + 1]
        out = {}
        for key, label in sspec.get("fields", {}).items():
            lab = norm(label)
            idx = next((i for i, c in enumerate(cells) if c.startswith(lab)), None)
            if idx is None:
                continue
            v = _get(values, idx)
            if key.endswith("_count"):
                try:
                    out[key] = int(float(str(v).replace(",", "")))
                except (TypeError, ValueError):
                    pass
            else:
                p = balance_paise(v)
                if p is not None:
                    out[key] = abs(p) if key in ("debits", "credits") else p
        return out
    return {}


def parse(sheets: list[Sheet], spec: dict) -> ParseResult:
    hit = find_header(sheets, spec["header"])
    if not hit:
        raise ValueError("The header row for this format was not found in the file")
    sheet = sheets[hit.sheet_index]
    res = ParseResult(sheet_name=sheet.name, header_row=hit.row_index + 1)
    date_fmts = spec.get("date_formats") or COMMON_DATE_FORMATS
    dspec = spec.get("description", {})
    stops = [norm(s) for s in spec.get("stop_at", []) if norm(s)]
    c_date, c_desc, c_ref, c_bal = (_col(hit, spec, k) for k in ("date", "description", "ref", "balance"))
    if c_date is None:
        raise ValueError("This format has no date column mapped")

    stop_row = len(sheet.rows)
    for ri in range(hit.row_index + 1, len(sheet.rows)):
        row = sheet.rows[ri]
        cells = [norm(c) for c in row]
        if any(c.startswith(s) for c in cells for s in stops if c):
            stop_row = ri
            break
        if not any(cells):
            continue
        d = parse_date(_get(row, c_date), date_fmts)
        amt = _amount(row, hit, spec) if d else None
        if d is None or amt is None or amt == 0:
            reason = "no valid date" if d is None else "no amount"
            res.skipped.append({"row": ri + 1, "reason": reason, "cells": [str(c)[:40] for c in row if c not in (None, "")][:6]})
            continue
        raw_desc = _get(row, c_desc)
        desc, code = clean_description(raw_desc, dspec)
        ref = _get(row, c_ref)
        ref = str(ref).strip() if ref not in (None, "") else None
        if ref and re.fullmatch(r"\d+\.0", ref):
            ref = ref[:-2]
        res.rows.append({
            "row": ri + 1,
            "date": d.isoformat(),
            "raw_description": "" if raw_desc is None else str(raw_desc),
            "description": desc,
            "type_code": code,
            "ref": ref,
            "amount": amt,
            "balance": balance_paise(_get(row, c_bal)) if c_bal is not None else None,
        })

    if len(res.rows) >= 2 and res.rows[0]["date"] > res.rows[-1]["date"]:
        res.rows.reverse()  # newest-first statements
        res.reversed = True
    for i, r in enumerate(res.rows):
        r["seq"] = i

    res.meta = _meta(sheet.rows[: hit.row_index], spec.get("meta", {}))
    res.summary = _summary(sheet.rows, spec.get("summary", {}), stop_row if stop_row < len(sheet.rows) else hit.row_index + 1)
    if not res.rows:
        res.warnings.append("No transaction rows were found under the header")
    return res
