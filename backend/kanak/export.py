"""Downloadable ledgers: one person's entries with a running balance, as Excel or CSV."""
import csv
import io
import re
from datetime import date

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy.orm import Session

from . import reports
from .models import Account

HEADERS = ["Date", "Description", "Details", "Via", "Bank line total (₹)", "Change (₹)", "Balance (₹)", "Note"]
MONEY = "#,##0.00;-#,##0.00;0.00"


def _rupees(paise: int | None):
    return None if paise is None else round(paise / 100, 2)


def _status(balance: int, name: str) -> str:
    if balance > 0:
        return f"{name} owes you ₹{balance / 100:,.2f}"
    if balance < 0:
        return f"You owe {name} ₹{-balance / 100:,.2f}"
    return "Settled"


def person_label(s: Session, acc: Account) -> str:
    """'Uppa › General' for a person inside a group under People, else just the name."""
    names: list[str] = []
    a: Account | None = acc
    while a is not None:
        names.append(a.name)
        a = s.get(Account, a.parent_id) if a.parent_id else None
    below = list(reversed(names))[2:]  # drop "Assets › People"
    return " › ".join(below) or acc.name


def person_ledger(s: Session, acc: Account, fmt: str) -> tuple[bytes, str, str]:
    """Returns (file bytes, file name, media type). Positive change = they owe you more."""
    label = person_label(s, acc)
    rows = reports.person_history(s, acc.id)
    opening = 0  # an opening balance is one of the rows (an entry against Equity › Opening balances)
    closing = rows[-1]["balance"] if rows else opening
    stem = re.sub(r"[^\w .-]+", "-", label.replace(" › ", " - ")).strip() or "person"
    stem = f"{stem} ledger {date.today().isoformat()}"
    body = [[r["date"], r["description"], r["detail"] if r["detail"] != r["description"] else "", r["via"],
             _rupees(abs(r["total"])) if r["total"] is not None else None, _rupees(r["amount"]), _rupees(r["balance"]), r["note"]]
            for r in rows]

    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(HEADERS)
        if opening:
            w.writerow(["", "Opening balance", "", "", "", "", f"{opening / 100:.2f}"])
        for r in body:
            w.writerow(["" if v is None else (f"{v:.2f}" if isinstance(v, float) else v) for v in r])
        # utf-8-sig so Excel shows ₹ and names correctly when the CSV is opened directly
        return buf.getvalue().encode("utf-8-sig"), f"{stem}.csv", "text/csv; charset=utf-8"

    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\[\]:*?/\\]", "-", label)[:31] or "Ledger"
    ws.append([f"{label} · ledger"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([_status(closing, label)])
    ws.append([f"Exported {date.today():%d %b %Y} · {len(rows)} entries · + means they owe you more, − means they paid you back or paid for you"])
    ws["A3"].font = Font(italic=True, color="666666")
    ws.append([])
    ws.append(HEADERS)
    head = ws.max_row
    for c in ws[head]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="EEF2F7")
    if opening:
        ws.append([None, "Opening balance", None, None, None, None, _rupees(opening)])
    for r in body:
        ws.append([date.fromisoformat(r[0]), *r[1:]])
    for row in ws.iter_rows(min_row=head + 1):
        if row[0].value is not None:
            row[0].number_format = "DD MMM YYYY"
        for c in row[4:7]:
            c.number_format = MONEY
        if row[5].value is not None:
            row[5].font = Font(color="15803D" if row[5].value > 0 else "B91C1C")
        row[6].font = Font(bold=True)
    for col, width in zip("ABCDEFGH", (13, 34, 40, 16, 18, 14, 14, 40)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=head + 1, min_col=2, max_col=8):
        for c in (row[0], row[1], row[6]):
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), f"{stem}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


LEDGER_HEADERS = ["Date", "Description", "Details", "Against", "Change (₹)", "Balance (₹)", "Note"]
SIDE_WORDS = {  # what a rise and a fall mean, by kind of account
    "asset": ("money in", "money out"), "liability": ("owed more", "paid off"),
    "income": ("earned", "taken back"), "expense": ("spent", "refunded"), "equity": ("added", "taken out"),
}


def account_ledger(s: Session, acc: Account, fmt: str, date_from: date | None = None,
                   date_to: date | None = None) -> tuple[bytes, str, str]:
    """Any account's ledger between two dates as Excel or CSV: opening, each entry with a running balance, closing."""
    led = reports.account_ledger(s, acc.id, date_from, date_to)
    up, down = SIDE_WORDS.get(led["root_type"], ("up", "down"))
    span = (f"{date_from:%d %b %Y}" if date_from else "the start") + " – " + (f"{date_to:%d %b %Y}" if date_to else "today")
    stem = re.sub(r"[^\w .-]+", "-", led["path"].replace(" › ", " - ")).strip() or "account"
    stem = f"{stem} ledger {(date_from or date.today()).isoformat()}{f' to {date_to.isoformat()}' if date_to else ''}"
    body = [[r["date"], r["description"], r["detail"] if r["detail"] != r["description"] else "", r["against"],
             _rupees(r["amount"]), _rupees(r["balance"]), r["note"]] for r in led["rows"]]
    opening_row = [None, "Opening balance", None, None, None, _rupees(led["opening"]), None]
    closing_row = [None, "Closing balance", None, None, None, _rupees(led["closing"]), None]

    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(LEDGER_HEADERS)
        for r in [opening_row, *body, closing_row]:
            w.writerow(["" if v is None else (f"{v:.2f}" if isinstance(v, float) else v) for v in r])
        return buf.getvalue().encode("utf-8-sig"), f"{stem}.csv", "text/csv; charset=utf-8"

    wb = Workbook()
    ws = wb.active
    ws.title = re.sub(r"[\[\]:*?/\\]", "-", led["name"])[:31] or "Ledger"
    ws.append([f"{led['path']} · ledger"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"{span} · {led['count']} entries · {up} ₹{led['money_in'] / 100:,.2f} · {down} ₹{-led['money_out'] / 100:,.2f}"])
    ws.append([f"Exported {date.today():%d %b %Y} · + means {up}, − means {down}"])
    ws["A3"].font = Font(italic=True, color="666666")
    ws.append([])
    ws.append(LEDGER_HEADERS)
    head = ws.max_row
    for c in ws[head]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="EEF2F7")
    ws.append(opening_row)
    for r in body:
        ws.append([date.fromisoformat(r[0]), *r[1:]])
    ws.append(closing_row)
    for row in ws.iter_rows(min_row=head + 1):
        if row[0].value is not None:
            row[0].number_format = "DD MMM YYYY"
        for c in row[4:6]:
            c.number_format = MONEY
        if row[4].value is not None:
            row[4].font = Font(color="15803D" if row[4].value > 0 else "B91C1C")
        row[5].font = Font(bold=True)
        if row[1].value in ("Opening balance", "Closing balance") and row[0].value is None:
            row[1].font = Font(bold=True)
    for col, width in zip("ABCDEFG", (13, 34, 44, 26, 14, 16, 40)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=head + 1, min_col=2, max_col=7):
        for c in (row[0], row[1], row[5]):
            c.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue(), f"{stem}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
