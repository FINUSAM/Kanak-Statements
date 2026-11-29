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
             # or {"style": "pairs" | "below", "fields": {"due": "Total amount due", ...}} for cards
  "dedupe": ["ref"] | ["date", "amount", "balance"],
  "detect": {"text_any": ["State Bank of India"]}
}
Columns are found by header NAME, so a bank reordering columns does not break anything. When two
columns share a name, add "#1" / "#2" to the name in `columns` to pick the first or second one.

PDFs are read as lines of text with x positions (see readers._read_pdf). Two ways to parse them:
- table PDFs (the default): the same spec as above. Each text run is put under the header column it
  sits beneath, and wrapped description lines are joined to the row above. See pdf_table().
- "pdf": {"mode": "lines", ...}: every transaction is one or more lines matched by regexes, for
  statements that are not a grid (mobile-style card statements). See parse_lines().
Full guide: docs/formats.md (people) and docs/agents/import-formats.md (agents).
"""
import re
from dataclasses import dataclass, field
from datetime import date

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


def _runs(cells: list[str], want: list[str]) -> dict | None:
    """Where each wanted header name sits in a PDF line: a name may be split over adjacent text runs
    ("Transaction" + "Details"). Returns name -> (first, last) cell index, or None if any is missing."""
    out = {}
    for w in want:
        hit = None
        for i in range(len(cells)):
            joined = ""
            for j in range(i, min(i + 4, len(cells))):
                joined = f"{joined} {cells[j]}".strip()
                if joined == w:
                    hit = (i, j)
                    break
                if not w.startswith(joined):
                    break
            if hit:
                break
        if not hit:
            return None
        out[w] = hit
    return out


def _base(name: str) -> str:
    """A header name without its "#2" occurrence suffix."""
    return re.sub(r"#\d+$", "", name)


def find_header(sheets: list[Sheet], header: list[str], max_scan: int = 80) -> HeaderHit | None:
    want = [norm(h) for h in header if norm(h)]
    if not want:
        return None
    for si, sh in enumerate(sheets):
        for ri, row in enumerate(sh.rows[: max_scan if sh.xs is None else 400]):  # PDF: header may be on page 2
            cells = [norm(c) for c in row]
            if all(_base(w) in cells for w in want):
                col, seen = {}, {}
                for i, c in enumerate(cells):
                    if c:
                        col[c] = i  # a repeated name means its last column, as before
                        seen[c] = seen.get(c, 0) + 1
                        col[f"{c}#{seen[c]}"] = i  # "Dr / Cr#1": the first of two columns with that name
                return HeaderHit(si, ri, col)
            if sh.xs is not None:
                runs = _runs(cells, want)
                if runs:
                    return HeaderHit(si, ri, {w: r[0] for w, r in runs.items()})
    return None


def is_lines_spec(spec: dict) -> bool:
    return (spec.get("pdf") or {}).get("mode") == "lines"


def detect(sheets: list[Sheet], spec: dict) -> tuple[int, list[str]]:
    """Score 0-100 for how well a format matches this file, plus human reasons."""
    if is_lines_spec(spec):
        return _detect_lines(sheets, spec)
    hit = find_header(sheets, spec.get("header", []))
    if not hit:
        return 0, []
    score = 70
    reasons = [f"Header row found at row {hit.row_index + 1} with all {len(spec['header'])} expected column names"]
    texts = spec.get("detect", {}).get("text_any", [])
    if texts:
        blob = " ".join(norm(c) for sh in sheets for r in sh.rows[:60 if sh.xs is None else 400] for c in r)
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


def _label_value(rows: list[list], label: str) -> str | None:
    """The value next to a label: after a colon, the rest of the same cell, or the next cell."""
    lab = norm(label)
    if not lab:
        return None
    for r in rows:
        for ci, c in enumerate(r):
            if not norm(c).startswith(lab):
                continue
            raw = re.sub(r"\s+", " ", str(c)).strip()
            after = raw[len(lab):] if raw.lower().startswith(lab) else ""
            if ":" in after:
                val = after.split(":", 1)[1].strip()
            elif after.strip(" -–"):
                val = after.strip(" -–")
            else:
                val = next((str(x).strip() for x in r[ci + 1:] if x not in (None, "")), "")
            if val:
                return val
    return None


def _value_below(rows: list[list], label: str, xs: list | None = None) -> str | None:
    """The value printed under a label ("Total Payment Due" / next line "₹ 12,345.67").
    In a PDF the value is the text on the next line that sits under the label; in a grid, the same column."""
    lab = norm(label)
    if not lab:
        return None
    spots = [(i, j) for i, r in enumerate(rows) for j, c in enumerate(r) if norm(c) == lab]
    spots = spots or [(i, j) for i, r in enumerate(rows) for j, c in enumerate(r) if norm(c).startswith(lab)]
    for i, j in spots:
        k = next((k for k in range(i + 1, min(i + 4, len(rows))) if any(c not in (None, "") for c in rows[k])), None)
        if k is None:
            continue
        below = rows[k]
        if xs is not None and i < len(xs) and k < len(xs):
            x0, x1 = xs[i][j]
            best, best_ov = None, 0.0
            for n, (b0, b1) in enumerate(xs[k]):
                ov = min(x1, b1) - max(x0, b0)
                if ov > best_ov:
                    best, best_ov = n, ov
            if best is not None and below[best] not in (None, ""):
                return str(below[best]).strip()
        elif j < len(below) and below[j] not in (None, ""):
            return str(below[j]).strip()
    return None


def row_text(row: list) -> str:
    """A row as one string, cells joined by two spaces (what lines-mode regexes and patterns see)."""
    return "  ".join(re.sub(r"\s+", " ", str(c)).strip() for c in row if c not in (None, ""))


def _pattern_value(rows: list[list], pattern: str) -> str | None:
    """First match of a regex over each row's text; the "value" group if it has one."""
    rx = re.compile(pattern)
    for r in rows:
        m = rx.search(row_text(r))
        if m:
            return (m.groupdict().get("value") or m.group(0)).strip()
    return None


YEARLESS = re.compile(r"\b(\d{1,2})[-/ .]?([A-Za-z]{3,9})\b")


def dates_in(text: str, near: date | None = None) -> list[date]:
    """Dates in a text. "13 OCT - 12 NOV" has no year: with `near`, the closest year is used."""
    found = [d for d in (parse_date(x) for x in DATE_TOKEN.findall(text)) if d]
    if found or near is None:
        return found
    out = []
    for day, mon in YEARLESS.findall(text):
        best = None
        for y in (near.year - 1, near.year, near.year + 1):
            d = parse_date(f"{day} {mon[:3]} {y}", ["%d %b %Y"])
            if d and (best is None or abs((d - near).days) < abs((best - near).days)):
                best = d
        if best:
            out.append(best)
    return out


def _meta(rows: list[list], labels: dict, near: date | None = None, xs: list | None = None) -> dict:
    out = {}
    for key, label in labels.items():
        if isinstance(label, dict):  # {"pattern": "regex (?P<value>...)"}, {"below": "Label"} or {"label": "..."}
            if label.get("pattern"):
                val = _pattern_value(rows, label["pattern"])
            elif label.get("below"):
                val = _value_below(rows, label["below"], xs)
            else:
                val = _label_value(rows, label.get("label", ""))
            if val:
                out[key] = val
            continue
        val = _label_value(rows, label)
        if val:
            out[key] = val
    if "account_number" in out:
        digits = re.sub(r"\D", "", out["account_number"])
        out["account_last4"] = digits[-4:] if len(digits) >= 4 else None
    if "period" in out:
        found = dates_in(out["period"], near)
        if len(found) >= 2:
            out["period_from"], out["period_to"] = found[0].isoformat(), found[1].isoformat()
    if "due_date" in out:
        found = dates_in(out["due_date"], date.fromisoformat(out["period_to"]) if out.get("period_to") else near)
        if found:
            out["due_date"] = found[0].isoformat()
        else:
            del out["due_date"]
    return out


def _money_in(v: str | None) -> int | None:
    if not v:
        return None
    p = balance_paise(v)
    if p is None:  # "₹123.45 (pay by 5 Jan)": take the first amount in the text
        m = re.search(r"\(?-?(?:₹|Rs\.?|INR)?\s?\d[\d,]*(?:\.\d+)?\)?(?:\s?(?:Cr|Dr|CR|DR)\b)?", v)
        p = balance_paise(m.group(0)) if m else None
    return p


def _summary_pairs(rows: list[list], fields: dict, lookup=_label_value) -> dict:
    """Card-style summary: each figure is a label with its value beside it ("Total amount due  ₹1,234.00").
    A field may list several labels; their values are added up (e.g. debits = spends + interest + fees)."""
    out = {}
    for key, labels in fields.items():
        vals = [_money_in(lookup(rows, lab)) for lab in (labels if isinstance(labels, list) else [labels])]
        vals = [v for v in vals if v is not None]
        if not vals:
            continue
        if key.endswith("_count"):
            out[key] = int(sum(abs(v) for v in vals) // 100)
        elif key in ("opening", "closing"):
            out[key] = sum(vals)
        else:
            out[key] = sum(abs(v) for v in vals)
    return _card_summary(out)


def _card_summary(out: dict) -> dict:
    """A card statement's "total due" is what you owe: the card account's closing balance, negative."""
    if "due" in out and "closing" not in out:
        out["closing"] = -abs(out["due"])
    if "previous_due" in out and "opening" not in out:
        out["opening"] = -abs(out["previous_due"])
    return out


def _summary(rows: list[list], sspec: dict, start: int, xs: list | None = None) -> dict:
    if sspec.get("style") == "pairs":
        return _summary_pairs(rows, sspec.get("fields", {}))
    if sspec.get("style") == "below":  # each value is printed under its label
        return _summary_pairs(rows, sspec.get("fields", {}), lambda r, lab: _value_below(r, lab, xs))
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
                    out[key] = abs(p) if key in ("debits", "credits", "due", "previous_due", "min_due") else p
        return _card_summary(out)
    return {}


def parse(sheets: list[Sheet], spec: dict) -> ParseResult:
    if is_lines_spec(spec):
        sheet = next((sh for sh in sheets if sh.xs is not None), None)
        if sheet is None:
            raise ValueError("This format is for PDF statements")
        return parse_lines(sheet, spec)
    hit = find_header(sheets, spec["header"])
    if not hit:
        raise ValueError("The header row for this format was not found in the file")
    pdf_src = sheets[hit.sheet_index] if sheets[hit.sheet_index].xs is not None else None
    if pdf_src is not None:
        sheets = list(sheets)
        sheets[hit.sheet_index] = pdf_table(sheets[hit.sheet_index], hit, spec)
        hit = find_header(sheets, spec["header"])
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

    last = max((date.fromisoformat(r["date"]) for r in res.rows), default=None)
    if pdf_src is not None:  # the lines above the header are unchanged, so their positions still apply
        res.meta = _meta(pdf_src.rows[: hit.row_index], spec.get("meta", {}), last, pdf_src.xs[: hit.row_index])
    else:
        res.meta = _meta(sheet.rows[: hit.row_index], spec.get("meta", {}), last)
    sspec = spec.get("summary", {})
    if pdf_src is not None and sspec.get("style") in ("pairs", "below"):
        res.summary = _summary(pdf_src.rows, sspec, 0, pdf_src.xs)
    else:
        res.summary = _summary(sheet.rows, sspec, stop_row if stop_row < len(sheet.rows) else hit.row_index + 1)
    if not res.rows:
        res.warnings.append("No transaction rows were found under the header")
    return res


# ---------- PDF: tables ----------

def pdf_table(sheet: Sheet, hit: HeaderHit, spec: dict) -> Sheet:
    """Line a PDF up into a grid under its header row.

    Each text run goes to the header column it overlaps most (or the nearest one). A line with no
    date and nothing in the money columns continues the description of the row above it.
    Repeats of the header (one per page) are dropped. Lines above the header are kept for meta.
    """
    header = [h for h in spec["header"] if norm(h)]
    hxs = sheet.xs[hit.row_index]
    runs = _runs([norm(c) for c in sheet.rows[hit.row_index]], [norm(h) for h in header]) or {}
    bands = []
    for h in header:
        i, j = runs.get(norm(h), (hit.col.get(norm(h)), hit.col.get(norm(h))))
        bands.append((hxs[i][0], hxs[j][1]))
    cols = spec.get("columns", {})
    idx = {k: next((n for n, h in enumerate(header) if norm(h) == norm(v)), None) for k, v in cols.items() if v}
    money = [idx[k] for k in ("debit", "credit", "amount", "balance") if idx.get(k) is not None]
    text_cols = {idx[k] for k in ("description", "ref") if idx.get(k) is not None}
    join = (spec.get("pdf") or {}).get("join_wrapped", True)
    stops = [norm(s) for s in spec.get("stop_at", []) if norm(s)]

    def column(x0, x1):
        best, best_overlap = None, 0.0
        for n, (b0, b1) in enumerate(bands):
            ov = min(x1, b1) - max(x0, b0)
            if ov > best_overlap:
                best, best_overlap = n, ov
        if best is not None:
            return best
        mid = (x0 + x1) / 2
        return min(range(len(bands)), key=lambda n: min(abs(mid - bands[n][0]), abs(mid - bands[n][1])))

    out = [list(r) for r in sheet.rows[: hit.row_index]] + [list(header)]
    last_txn = None
    stopped = False
    for row, xs in zip(sheet.rows[hit.row_index + 1:], sheet.xs[hit.row_index + 1:]):
        if stopped or any(norm(c).startswith(s) for c in row for s in stops if norm(c)):
            stopped = True
            out.append(list(row))  # kept as-is so a summary block below the table can be read
            continue
        grid: list = [None] * len(header)
        for c, (x0, x1) in zip(row, xs):
            n = column(x0, x1)
            grid[n] = c if grid[n] is None else f"{grid[n]} {c}"
        if [norm(c) for c in grid] == [norm(h) for h in header]:
            continue  # the header again, on the next page
        if (join and last_txn is not None and idx.get("date") is not None and not grid[idx["date"]]
                and not any(grid[m] for m in money) and any(grid[n] for n in text_cols)
                and not any(grid[n] for n in range(len(header)) if n not in text_cols)):
            for n in text_cols:
                if grid[n]:
                    last_txn[n] = grid[n] if not last_txn[n] else f"{last_txn[n]}\n{grid[n]}"
            continue
        out.append(grid)
        if idx.get("date") is not None and grid[idx["date"]]:
            last_txn = grid
    return Sheet(sheet.name, out)


# ---------- PDF: line records ----------

def _detect_lines(sheets: list[Sheet], spec: dict) -> tuple[int, list[str]]:
    sheet = next((sh for sh in sheets if sh.xs is not None), None)
    if sheet is None:
        return 0, []
    try:
        res = parse_lines(sheet, spec, limit=3)
    except (re.error, ValueError):
        return 0, []
    if not res.rows:
        return 0, []
    score, reasons = 60, ["Transaction lines in this format's layout were found"]
    texts = spec.get("detect", {}).get("text_any", [])
    blob = " ".join(norm(c) for r in sheet.rows[:400] for c in r)
    found = [x for x in texts if norm(x) in blob]
    if found:
        score += 40
        reasons.append(f"Found “{found[0]}” in the statement")
    elif texts:
        score -= 20
    return score, reasons


def _sign(word) -> int:
    return 1 if str(word).lower() in ("credit", "cr", "+", "1", "in") else -1


def parse_lines(sheet: Sheet, spec: dict, limit: int | None = None) -> ParseResult:
    """Transactions written as one or more lines each, matched by regexes:

    "pdf": {
      "mode": "lines",
      "record": ["^(?P<description>.+?)  (?P<amount>₹[\\d,.]+)$", "^(?P<date>\\d{1,2} \\w{3} '\\d{2})"],
      "ignore": ["^[A-Z]$"],                      # lines to skip anywhere (e.g. avatar letters)
      "sections": [{"match": "^Spends$", "sign": "debit"}, {"match": "^Refunds", "sign": "credit"}],
      "default_sign": "debit",                    # when nothing else says which way the money went
      "credit_if": "(?i)refund|repayment",        # regex on the record's text
      "debit_if": null,
      "continuation": "^[a-z]"                    # extra description lines right after a record
    }
    "records": [[...], [...]] may list several record shapes; the first that fits is used.
    A line's text is its text runs joined by two spaces. Named groups: date, description, amount
    (required) and ref, type_code, balance, drcr (optional). The amount's direction comes from, in
    order: a Cr/Dr suffix on it, a drcr group, credit_if / debit_if, a leading "+", the section, default_sign.
    """
    ps = spec.get("pdf") or {}
    shapes = ps.get("records") or ([ps["record"]] if ps.get("record") else [])
    if not shapes:
        raise ValueError("A lines-mode PDF format needs a 'record' list of regexes")
    shapes = [[re.compile(p) for p in shape] for shape in shapes]
    ignore = [re.compile(p) for p in ps.get("ignore", [])]
    sections = [(re.compile(x["match"]), _sign(x.get("sign", "debit"))) for x in ps.get("sections", [])]
    credit_if = re.compile(ps["credit_if"]) if ps.get("credit_if") else None
    debit_if = re.compile(ps["debit_if"]) if ps.get("debit_if") else None
    cont = re.compile(ps["continuation"]) if ps.get("continuation") else None
    default = _sign(ps.get("default_sign", "debit"))
    stops = [norm(s) for s in spec.get("stop_at", []) if norm(s)]
    date_fmts = spec.get("date_formats") or COMMON_DATE_FORMATS
    dspec = spec.get("description", {})

    texts = [row_text(r) for r in sheet.rows]
    res = ParseResult(sheet_name=sheet.name, header_row=0)
    section = None
    i = 0
    while i < len(texts):
        line = texts[i]
        if stops and any(norm(line).startswith(s) for s in stops):
            break
        sec = next((sg for rx, sg in sections if rx.search(line)), None)
        if sec is not None:
            section = sec
            i += 1
            continue
        if any(rx.search(line) for rx in ignore):
            i += 1
            continue
        rec = None
        for shape in shapes:
            j, groups, used = i, {}, []
            for n, rx in enumerate(shape):
                while n and j < len(texts) and any(r.search(texts[j]) for r in ignore):
                    j += 1
                m = rx.search(texts[j]) if j < len(texts) else None
                if not m:
                    break
                groups.update({k: v for k, v in m.groupdict().items() if v is not None})
                used.append(j)
                j += 1
            else:
                rec = (groups, used, j)
                break
        if rec is None:
            if res.rows and cont and cont.search(line) and res.rows[-1]["_end"] == i:
                r = res.rows[-1]
                r["raw_description"] += "\n" + line
                r["description"], _ = clean_description(r["raw_description"], dspec)
                r["_end"] = i + 1
            elif res.rows or res.skipped:
                res.skipped.append({"row": i + 1, "reason": "not a transaction line", "cells": [line[:80]]})
            i += 1
            continue
        groups, used, i = rec
        whole = " ".join(texts[k] for k in used)
        d = parse_date(groups.get("date"), date_fmts)
        amt, suffix = parse_amount(groups.get("amount"))
        if d is None or not amt:
            res.skipped.append({"row": used[0] + 1, "reason": "no valid date" if d is None else "no amount", "cells": [whole[:80]]})
            continue
        drcr = norm(groups.get("drcr"))
        if suffix:
            sign = 1 if suffix == "C" else -1
        elif drcr:
            sign = 1 if drcr.startswith("c") else -1
        elif credit_if and credit_if.search(whole):
            sign = 1
        elif debit_if and debit_if.search(whole):
            sign = -1
        elif str(groups.get("amount", "")).strip().startswith("+"):
            sign = 1
        else:
            sign = section if section is not None else default
        raw = groups.get("description", "")
        desc, code = clean_description(raw, dspec)
        tc = groups.get("type_code")
        res.rows.append({
            "row": used[0] + 1, "date": d.isoformat(), "raw_description": raw, "description": desc,
            "type_code": tc.strip() if tc else code, "ref": (groups.get("ref") or "").strip() or None,
            "amount": sign * abs(amt), "balance": balance_paise(groups["balance"]) if groups.get("balance") else None,
            "_end": i,
        })
        if limit and len(res.rows) >= limit:
            break

    for r in res.rows:
        del r["_end"]
    # Lists are often newest first, and in sections (spends, then refunds): put them in date order,
    # keeping the file's order within a day.
    pairs = list(zip(res.rows, res.rows[1:]))
    if sum(a["date"] > b["date"] for a, b in pairs) > sum(a["date"] < b["date"] for a, b in pairs):
        res.rows.reverse()
        res.reversed = True
    res.rows.sort(key=lambda r: r["date"])
    for n, r in enumerate(res.rows):
        r["seq"] = n
    last = max((date.fromisoformat(r["date"]) for r in res.rows), default=None)
    res.meta = _meta(sheet.rows, spec.get("meta", {}), last, sheet.xs)
    res.summary = _summary(sheet.rows, spec.get("summary", {}), 0, sheet.xs)
    if not res.rows:
        res.warnings.append("No transaction lines matched this format")
    return res
