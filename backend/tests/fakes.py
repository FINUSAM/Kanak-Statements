"""Synthetic statement files that copy the LAYOUT of real bank exports with made-up data.

Real statements never go into the repo; these let tests exercise the same quirks:
info rows above the header, wrapped descriptions, text amounts, summary blocks, encryption.
"""
import io
from datetime import date

import openpyxl
from msoffcrypto.format.ooxml import OOXMLFile


def _wb_bytes(wb) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def encrypt(plain: bytes, password: str) -> bytes:
    out = io.BytesIO()
    OOXMLFile(io.BytesIO(plain)).encrypt(password, out)
    return out.getvalue()


def sbi_like(txns: list[tuple[date, str, int]], opening: int, password: str | None = None,
             acct: str = "00000001234", period=("01-08-2026", "31-08-2026")) -> bytes:
    """txns: (date, details, amount_paise +in/-out). Mirrors the SBI e-mail statement XLSX."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "sheet"
    ws.append([])
    ws.append(["Mr. Test Person\ntest@example.com", None, None, None, "State Bank of India  \nSAMPLE BRANCH"])
    ws.append(["C/O: Somebody, Some Street", None, None, None, "SAMPLE BUILDING"])
    ws.append(["Date of Statement  :  26-11-2026", None, None, None, "Branch Code  :  00001"])
    ws.append(["Clear Balance  :  9,99,999.00CR", None, None, None, "Branch Name  :  SAMPLE"])
    ws.append(["Lien  :  0.00", None, None, None, f"Account Number  :  {acct}"])
    ws.append(["Account Open Date  :  01/01/2020", None, None, None, "IFSC Code  :  SBIN0000001"])
    ws.append([f"Statement From  :  {period[0]}  to  {period[1]}"])
    ws.append(["Date", "Details", "Ref No/Cheque No", "Debit", "Credit", "Balance"])
    bal = opening
    debits = credits = dr_n = cr_n = 0
    for d, details, amt in txns:
        bal += amt
        if amt < 0:
            debits, dr_n = debits - amt, dr_n + 1
        else:
            credits, cr_n = credits + amt, cr_n + 1
        ws.append([d.strftime("%d/%m/%Y"), details, None,
                   f"{-amt / 100:.2f}" if amt < 0 else None,
                   f"{amt / 100:.2f}" if amt > 0 else None,
                   f"{bal / 100:.2f}"])
    ws.append([])
    ws.append([f"Statement Summary : {period[0]}  To  {period[1]}"])
    ws.append(["Brought Forward (₹)", "Dr Count", "Cr Count", "Total Debits (₹)", "Total Credits (₹)", "Closing Balance (₹)"])
    fmt = lambda p: f"{p / 100:,.2f}"  # noqa: E731
    ws.append([fmt(opening) + "CR", str(dr_n), str(cr_n), fmt(debits), fmt(credits), fmt(bal) + "CR"])
    ws.append([])
    ws.append(["Please do not share your ATM, Debit/Credit card number, PIN and OTP with anyone."])
    data = _wb_bytes(wb)
    return encrypt(data, password) if password else data


def slice_like(txns: list[tuple[date, str, str, int]], opening: int = 0, acct: str = "000011112222") -> bytes:
    """txns: (date, details, ref, amount). Mirrors the slice savings XLSX."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Statement"
    ws.append(["Customer ID", "100000000001", None, "Account", "SAVINGS"])
    ws.append(["Phone", "9000000000", None, "A/C Number", acct])
    ws.append(["Email", "test@example.com", None, "IFSC", "NESF0000001"])
    ws.append(["Address", "Somewhere", None, "Branch", "Somewhere else"])
    ws.append(["Account opening date", "07 Aug '26"])
    ws.append([])
    ws.append(["DATE", "DETAILS", "REF NO.", "TRANSACTION TYPE", "DEBIT", "CREDIT", "BALANCE"])
    bal = opening
    for d, details, ref, amt in txns:
        bal += amt
        ws.append([d.strftime("%d %b '%y"), details, ref, "DEBIT" if amt < 0 else "CREDIT",
                   -amt / 100 if amt < 0 else None, amt / 100 if amt > 0 else None, bal / 100])
    return _wb_bytes(wb)


def generic_csv() -> bytes:
    """An unknown bank: needs the mapping wizard."""
    lines = [
        "Federal-ish Bank,Account statement",
        "Account,XXXX9876",
        "",
        "Txn Date,Narration,Amount,Dr/Cr,Running Balance",
        "02-09-2026,UPI/DR/111111111111/GROCER/FDRL/grocer@x/Pay,450.00,DR,9550.00",
        "05-09-2026,SALARY SEP,25000.00,CR,34550.00",
        "07-09-2026,UPI/DR/222222222222/CAFE/FDRL/cafe@x/Pay,120.50,DR,34429.50",
        "",
        "End of statement",
    ]
    return ("\r\n".join(lines)).encode()
