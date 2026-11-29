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


# ---------- PDFs ----------
# A tiny PDF writer: Helvetica text at given positions, optional RC4 password (PDF 1.4 "standard
# security handler", revision 2). Enough for pdfminer to read the same way it reads bank PDFs.

_PAD = bytes.fromhex("28BF4E5E4E758A4164004E56FFFA01082E2E00B6D0683E802F0CA9FE6453697A")
_SPECIAL = {"₹": 0x80, "…": 0x85, "•": 0x95, "’": 0x92}  # ₹ … • ’


def _rc4(key: bytes, data: bytes) -> bytes:
    s, j = list(range(256)), 0
    for i in range(256):
        j = (j + s[i] + key[i % len(key)]) % 256
        s[i], s[j] = s[j], s[i]
    out, i, j = bytearray(), 0, 0
    for b in data:
        i = (i + 1) % 256
        j = (j + s[i]) % 256
        s[i], s[j] = s[j], s[i]
        out.append(b ^ s[(s[i] + s[j]) % 256])
    return bytes(out)


def _pdf_text(t: str) -> bytes:
    raw = bytes(_SPECIAL.get(ch, ord(ch) if ord(ch) < 256 else 0x3F) for ch in t)
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def make_pdf(pages: list[list[tuple[float, float, str]]], size=(270, 607), font_size=9,
             password: str | None = None) -> bytes:
    """pages: [(x, y, text), ...] per page, y from the bottom. Returns PDF bytes."""
    import hashlib

    cmap = ("/CIDInit /ProcSet findresource begin 12 dict begin begincmap /CMapName /K def "
            "1 begincodespacerange <00> <FF> endcodespacerange 1 beginbfrange <20> <7E> <0020> endbfrange "
            f"{len(_SPECIAL)} beginbfchar " + " ".join(f"<{c:02X}> <{ord(ch):04X}>" for ch, c in _SPECIAL.items())
            + " endbfchar endcmap CMapName currentdict /CMap defineresource pop end end").encode()
    objs: list[bytes | None] = [None, None, None, None]  # 1 catalog, 2 pages, 3 font, 4 cmap
    page_ids = []
    for items in pages:
        content = b"".join(b"BT /F1 %d Tf %.1f %.1f Td (%s) Tj ET\n" % (font_size, x, y, _pdf_text(t)) for x, y, t in items)
        objs.append(("stream", content))
        cid = len(objs)
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {size[0]} {size[1]}] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>".encode())
        page_ids.append(len(objs))
    objs[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{i} 0 R' for i in page_ids)}] /Count {len(page_ids)} >>".encode()
    objs[2] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding /ToUnicode 4 0 R >>"
    objs[3] = ("stream", cmap)

    file_id = hashlib.md5(b"kanak-test").digest()
    key = None
    if password is not None:
        pad = lambda pw: (pw.encode("latin-1") + _PAD)[:32]  # noqa: E731
        o = _rc4(hashlib.md5(pad(password + "-owner")).digest()[:5], pad(password))
        p = (-4).to_bytes(4, "little", signed=True)
        key = hashlib.md5(pad(password) + o + p + file_id).digest()[:5]
        u = _rc4(key, _PAD)
        objs.append(f"<< /Filter /Standard /V 1 /R 2 /Length 40 /P -4 /O <{o.hex()}> /U <{u.hex()}> >>".encode())
    enc_id = len(objs) if password is not None else None

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for n, body in enumerate(objs, start=1):
        offsets.append(len(out))
        if isinstance(body, tuple):
            data = body[1]
            if key is not None:
                data = _rc4(hashlib.md5(key + n.to_bytes(3, "little") + b"\0\0").digest()[:10], data)
            body = b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    trailer = f"<< /Size {len(objs) + 1} /Root 1 0 R /ID [<{file_id.hex()}> <{file_id.hex()}>]"
    trailer += f" /Encrypt {enc_id} 0 R >>" if enc_id else " >>"
    out += b"trailer\n" + trailer.encode() + b"\nstartxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def _rupees(paise: int, decimals: bool = False) -> str:
    r, ps = divmod(abs(paise), 100)
    s = f"{r:,}"
    return f"₹{s}.{ps:02d}" if decimals or ps else f"₹{s}"


def slice_card_pdf(spends: list[tuple[date, str, int]], credits: list[tuple[date, str, int]] = (),
                   due: int | None = None, last4: str = "4321", period: str = "13 OCT - 12 NOV",
                   due_on: str = "28 Nov", password: str | None = None, excess: tuple[date, int] | None = None) -> bytes:
    """Mirrors the slice credit card PDF: a summary page, then one 3-line block per transaction
    (merchant + amount / avatar letter / date and channel), 10 per page. Amounts are positive paise.
    Each statement bills only its own cycle. excess: (date, paise) of an "Excess balance" line, which the
    real file lists among the spends (no avatar, no channel) but sums on its own line in the summary."""
    total_sp, total_cr = sum(a for _, _, a in spends), sum(a for _, _, a in credits)
    ex = excess[1] if excess else 0
    due = total_sp + ex - total_cr if due is None else due
    pages = [[
        (18, 534, "TEST's"), (18, 516, "Credit card statement"),
        (18, 494, "X X X X   X X X X   X X X X   " + " ".join(last4)), (18, 473, period),
        (37, 412, _rupees(due, True)), (188, 412, "Repay"), (37, 400, f"Due on {due_on}"),
        (18, 349, "Statement summary"),
        (18, 320, "Spends"), (200, 320, _rupees(total_sp, True)),
        (18, 293, "Refunds & repayments"), (220, 293, _rupees(total_cr, True)),
        (18, 254, "Interest"), (226, 254, "₹0.00"), (18, 227, "Surcharge"), (226, 227, "₹0.00"),
        *([(18, 205, "Excess balance"), (200, 205, _rupees(ex, True))] if excess else []),
        (18, 184, "Total amount due"), (190, 184, _rupees(due, True)),
        (18, 169, f"Min amount due {_rupees(due // 20, True)}"),
    ]]
    spend_rows = list(spends) + ([(excess[0], "Excess balance", ex)] if excess else [])
    for title, rows in (("Spends", spend_rows), ("Refunds & repayments", credits)):
        rows = sorted(rows, key=lambda r: r[0], reverse=True)  # newest first, like the app
        for start in range(0, len(rows), 10):
            page, y = [(18, 578, title)], 543
            for d, name, amt in rows[start:start + 10]:
                shown = name if len(name) <= 15 else name[:15] + "…"
                if name == "Excess balance":
                    page += [(57, y, shown), (222, y, _rupees(amt)), (57, y - 16, f"{d.day} {d:%b} '{d:%y}")]
                else:
                    page += [(57, y, shown), (222, y, _rupees(amt)), (28, y - 9, name[0].upper()),
                             (57, y - 16, f"{d.day} {d:%b} '{d:%y} • UPI")]
                y -= 56
            pages.append(page)
    pages.append([(18, 578, "GST details"), (18, 549, "IGST"), (236, 549, "₹0"),
                  (18, 449, "monies"), (57, 414, "Earned"), (213, 414, "1,234")])
    pages.append([(18, 578, "Glossary"), (18, 549, "Payment obligations"),
                  (18, 528, "The Total Amount Due is the full outstanding balance on your slice card.")])
    return make_pdf(pages, password=password)


def table_card_pdf(rows: list[tuple[date, str, int]], password: str | None = None, per_page: int = 4) -> bytes:
    """A classic table-style card statement on A4: header repeated on each page, long
    descriptions wrapped onto a second line, amounts with Dr / Cr. rows: (date, details, +in/-out paise)."""
    pages = []
    for start in range(0, len(rows), per_page):
        page = [(40, 800, "TEST BANK CREDIT CARD STATEMENT"), (40, 780, "Card No: 5555 XXXX XXXX 9876"),
                (40, 760, "Statement Period : 01/09/2026 To 30/09/2026"),
                (40, 720, "Date"), (120, 720, "Transaction Details"), (430, 720, "Amount (Rs.)")]
        y = 700
        for d, details, amt in rows[start:start + per_page]:
            first, rest = details[:40], details[40:]
            r, ps = divmod(abs(amt), 100)
            page += [(40, y, d.strftime("%d/%m/%Y")), (120, y, first), (430, y, f"{r:,}.{ps:02d} {'Cr' if amt > 0 else 'Dr'}")]
            if rest:
                y -= 12
                page.append((120, y, rest))
            y -= 20
        page.append((260, 40, f"Page {start // per_page + 1}"))
        pages.append(page)
    pages[-1].append((40, 300, "End of Statement"))
    return make_pdf(pages, size=(595, 842), password=password)


def axis_card_pdf(rows: list[tuple[date, str, int]], opening_due: int, month: str = "Oct 2026",
                  due_date: str = "09 Nov '26", last4: str = "4321", password: str | None = "TEST1234") -> bytes:
    """Mirrors the Axis credit card PDF: payment summary with each value under its label, then a
    Date / Transaction Details / Amount (INR) / Debit/Credit table, newest first, then an active-loans
    page. rows: (date, details, +in/-out paise). opening_due: what was owed before these rows."""
    def inr(p):
        r, ps = divmod(abs(p), 100)
        s = str(r)
        if len(s) > 3:  # Indian grouping: 1,15,000
            head, tail = s[:-3], s[-3:]
            head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
            s = f"{head},{tail}"
        return f"₹ {s}.{ps:02d}"

    due = opening_due - sum(a for _, _, a in rows)
    page = [(279, 790, "TestOil Axis Bank Credit Card Monthly Statement"), (48, 770, "TEST PERSON"),
            (48, 758, "SOME STREET,"), (48, 746, "SOMEWHERE 600001"), (369, 746, f"Credit Card Number: 5555XXXXXXXX{last4}"),
            (261, 720, "Payment Summary"),
            (55, 700, "Total Payment Due"), (222, 700, "Minimum Payment Due"), (388, 700, "Payment Due Date"),
            (55, 686, inr(due)), (222, 686, inr(max(due // 20, 0))), (388, 686, due_date),
            (55, 666, "Selected Statement Month"), (222, 666, "Credit Limit"), (388, 666, "Opening Balance"),
            (55, 652, month), (222, 652, inr(10_000_000)), (388, 652, inr(opening_due)),
            (254, 626, "Transaction Summary"),
            (52, 606, "Date"), (152, 606, "Transaction Details"), (352, 606, "Amount (INR)"), (452, 606, "Debit/Credit")]
    y = 588
    for d, details, amt in sorted(rows, key=lambda r: r[0], reverse=True):
        page += [(52, y, f"{d:%d %b} '{d:%y}"), (152, y, details), (352, y, inr(amt)), (452, y, "Credit" if amt > 0 else "Debit")]
        y -= 18
    page += [(240, y - 10, "**End of Transaction Summary**"), (528, 40, "Page 1 of 2")]
    loans = [(252, 760, "Active Loans Summary"), (52, 740, "S.No"), (90, 740, "Loan Type"), (161, 740, "Transaction Details"),
             (284, 740, "Loan Amount"), (53, 720, "1"), (162, 720, "SHOP"), (286, 720, "₹12000.00"),
             (239, 700, "**End of Active Loans Summary**"), (528, 40, "Page 2 of 2")]
    return make_pdf([page, loans], size=(595, 842), password=password)


def sbm_card_pdf(rows: list[tuple[date, str, int]], opening_due: int, period=("10-09-2026", "09-10-2026"),
                 due_on="25-10-2026", last4: str = "4321", password: str | None = "TEST1234", desc_x: float = 96) -> bytes:
    """Mirrors the SBM ZET credit card PDF: card details, a statement summary with each value under its
    label, a calculation summary, then a Date / Description / Purchase/Debit / Payment/Credit table
    (oldest first, '-' on the empty side), then pages of reference text that must not be read as rows.
    rows: (date, details, +in/-out paise). desc_x moves the description column (it shifts between months)."""
    def amt(p):
        r, ps = divmod(abs(p), 100)
        return str(r) if ps == 0 else f"{r}.{ps:02d}"

    debits = -sum(a for _, _, a in rows if a < 0)
    credits = sum(a for _, _, a in rows if a > 0)
    due = opening_due + debits - credits
    page = [(26, 800, "Full"), (85, 795, "TEST PERSON"), (26, 788, "Name:"), (85, 770, "SOME STREET, SOMEWHERE 600001"),
            (26, 752, "Card"), (85, 746, f"5555XXXXXXXX{last4}"), (26, 740, "Number:"),
            (196, 715, "SBM ZET Credit Card Statement"), (251, 700, "Statement Summary"),
            (25, 685, f"Statement Date : {period[1]}"), (400, 685, f"Statement Duration : {period[0]} to {period[1]}"),
            (25, 670, "Payment Due Date"), (243, 670, "Total Amount Due"), (416, 670, "Minimum Amount Due"),
            (25, 658, due_on), (243, 658, amt(due)), (416, 658, amt(due // 20)),
            (25, 643, "Credit Limit"), (243, 643, "Available Credit Limit"), (416, 643, "Available Cash Limit"),
            (25, 631, "10000"), (243, 631, "10000.00"), (416, 631, "0"),
            (248, 616, "Calculation summary"),
            (25, 601, "Opening Balance"), (141, 601, "Purchase/Debits"), (251, 601, "Finance Charges"),
            (364, 601, "Payment/Credit"), (471, 601, "Total Amount Due"),
            (25, 589, amt(opening_due)), (141, 589, amt(debits)), (251, 589, "0"), (364, 589, amt(credits)), (471, 589, amt(due)),
            (272, 574, "Transactions"),
            (25, 559, "Date"), (desc_x, 559, "Transaction Description/Narration"), (412, 559, "Purchase/Debit"), (502, 559, "Payment/Credit")]
    y = 545
    for d, details, a in rows:
        page += [(25, y, d.strftime("%d-%m-%Y")), (desc_x, y, details),
                 (412, y, amt(a) if a < 0 else "-"), (502, y, amt(a) if a > 0 else "-")]
        y -= 14
    page += [(246, y - 6, "Important Information"),
             (60, y - 20, "Method of Payment: You can pay the outstanding dues on the app via UPI."),
             (34, y - 34, "Purchase on 20th April 2022"), (252, y - 34, "Rs.2000"),
             (34, y - 48, "Total Amount Due"), (252, y - 48, "Rs.1342.62")]
    return make_pdf([page], size=(595, 842), password=password)


def kotak_like(txns: list[tuple[str, str, int]], opening: int, acct: str = "0000001234",
               period: tuple[str, str] = ("01/09/2026", "30/09/2026")) -> bytes:
    """Kotak net-banking CSV: name/address and label/value details on top, a header with two
    'Dr / Cr' columns (the amount's, then the balance's), a closing line and notes at the end.
    txns: ("DD-MM-YYYY HH:MM:SS", description, signed paise)."""
    def money(p: int) -> str:
        r, ps = divmod(abs(p), 100)
        s = str(r)
        if len(s) > 3:  # Indian grouping, as Kotak prints it
            head, tail = s[:-3], s[-3:]
            head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
            s = f"{head},{tail}"
        return f"{s}.{ps:02d}"

    lines = [
        ",,,Account Statement",
        "Test Person",
        "C-O: Test Parent,,,,Cust. Reln. No.,00000001",
        "1 Test Street,,,,Account No.," + acct,
        "Test Town,,,,Period,From " + period[0] + " To " + period[1],
        "TEST STATE,,,,Currency,INR",
        "INDIA,,,,Branch,TEST BRANCH",
        ",,,,IFSC,KKBK0000001",
        "",
        "Sl. No.,Transaction Date,Value Date,Description,Chq /Ref No.,Amount,Dr / Cr,Balance,Dr / Cr",
    ]
    bal = opening
    for i, (when, desc, amt) in enumerate(txns, 1):
        bal += amt
        last = i == len(txns)
        lines.append(",".join([str(i), when, when[:10], f'"{desc}"', f"UPI-{i:012d}", f'"{money(amt)}"',
                               "CR" if amt > 0 else "DR", f'"{money(bal)}"'] + ([] if last else ["CR"])))
    lines += [f'"Closing Balance as on {period[1]} INR {money(bal)}"', "", "Important Note:",
              "The transaction date refers to the date & time when the transactions have been posted in the system."]
    return "\r\n".join(lines).encode()
