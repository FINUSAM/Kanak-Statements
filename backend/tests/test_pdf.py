"""PDF statements: the reader, line-record and table layouts, card checks. All files are synthetic."""
from datetime import date

from kanak.formats import engine
from kanak.readers import PasswordRequired, WrongPassword, read_file

from .conftest import acct_id, new_account
from .fakes import sbi_like, slice_card_pdf, table_card_pdf

OCT_NOV = [
    (date(2026, 11, 12), "Tea stall", 3500),
    (date(2026, 11, 10), "Green grocery shop", 15950),
    (date(2026, 11, 10), "Tea stall", 3500),
    (date(2026, 10, 20), "Petrol pump", 100000),
] + [(date(2026, 10, 14 + i), f"Shop {i}", 1000 * (i + 1)) for i in range(9)]  # 13 rows: two pages of spends
SPENT = sum(a for _, _, a in OCT_NOV)


def upload(client, data, name="statement.pdf", **form):
    return client.post("/api/imports", files={"file": (name, data, "application/pdf")}, data=form)


def preview(client, up, account_id, fmt=None):
    fmt = fmt or up["detections"][0]["format_id"]
    r = client.post(f"/api/imports/{up['batch_id']}/preview", json={"account_id": account_id, "format_id": fmt})
    assert r.status_code == 200, r.text
    return r.json()


def checks(p):
    return {c["key"]: c for c in p["checks"]}


def test_slice_card_pdf_is_detected_parsed_and_checked(client):
    card = new_account(client, "Liabilities › Credit cards", "slice card", kind="credit_card")
    r = upload(client, slice_card_pdf(OCT_NOV, last4="4321"))
    assert r.status_code == 200, r.text
    up = r.json()
    assert up["file_kind"] == "pdf"
    top = up["detections"][0]
    assert top["name"] == "slice · Credit card (PDF)" and top["score"] == 100
    assert "slice · Savings" not in [d["name"] for d in up["detections"]]

    p = preview(client, up, card)
    assert p["rows_found"] == 13
    dates = [r["date"] for r in p["rows"]]
    assert dates == sorted(dates) and dates[0] == "2026-10-14"
    assert all(r["amount"] < 0 for r in p["rows"])
    assert sum(r["amount"] for r in p["rows"]) == -SPENT
    assert {r["description"] for r in p["rows"]} >= {"Tea stall", "Green grocery s", "Petrol pump"}  # "…" removed
    c = checks(p)
    assert c["summary"]["status"] == "pass", c["summary"]
    assert c["account"]["status"] == "warn" and "4321" in c["account"]["detail"]
    assert (p["period_from"], p["period_to"]) == ("2026-10-13", "2026-11-12")  # year taken from the rows
    assert p["meta"]["due_date"] == "2026-11-28"
    assert p["summary"]["due"] == SPENT and p["summary"]["min_due"] == SPENT // 20
    assert p["closing_balance"] == -SPENT and p["opening_balance"] == 0

    res = client.post(f"/api/imports/{up['batch_id']}/commit").json()
    assert res["imported"] == 13
    # the same file again: everything is a duplicate (same day, same shop, same amount is kept twice)
    p2 = preview(client, upload(client, slice_card_pdf(OCT_NOV, last4="4321")).json(), card)
    assert p2["rows_new"] == 0 and p2["rows_duplicate"] == 13

    dash = client.get("/api/dashboard?month=2026-11").json()
    row = next(a for a in dash["accounts"] if a["id"] == card)
    assert row["balance"] == -SPENT
    assert row["card"]["due"] == SPENT and row["card"]["left"] == SPENT and row["card"]["due_date"] == "2026-11-28"
    assert any(h["title"] == "Credit cards › slice card: balances agree" for h in dash["health"])
    # lists name the account with its group, so a card and a bank account with the same name can be told apart
    assert client.get("/api/imports").json()[0]["account"] == "Credit cards › slice card"


def test_card_payment_pairs_and_next_statement_continues(client):
    card = new_account(client, "Liabilities › Credit cards", "slice card", kind="credit_card")
    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    up = upload(client, slice_card_pdf(OCT_NOV)).json()
    preview(client, up, card)
    client.post(f"/api/imports/{up['batch_id']}/commit")

    # pay the bill from the bank, and the next card statement shows the repayment
    bank = sbi_like([(date(2026, 11, 20), " WDL TFR   UPI/DR/700000000001/slice/NESF/cc@slice/Paym   0000000000001 AT 00001 SAMPLE", -SPENT)],
                    1_000_000, period=("01-11-2026", "30-11-2026"))
    b = client.post("/api/imports", files={"file": ("Email_Statement.xlsx", bank, "application/octet-stream")}).json()
    preview(client, b, sbi)
    client.post(f"/api/imports/{b['batch_id']}/commit")

    # next cycle: spent more, and repaid part of it during the cycle (that repayment is listed; payments
    # of the earlier bill are not). Each statement bills only its own cycle, so the periods must join up.
    dec = [(date(2026, 12, 2), "Bakery", SPENT + 25000)]
    nxt = slice_card_pdf(dec, credits=[(date(2026, 11, 21), "Repayment", SPENT)], period="13 NOV - 12 DEC", due_on="28 Dec")
    up2 = upload(client, nxt).json()
    p = preview(client, up2, card)
    assert [r["amount"] for r in p["rows"]] == [SPENT, -(SPENT + 25000)]  # the refunds section is money in
    c = checks(p)
    assert c["summary"]["status"] == "pass"
    assert c["continuity"]["status"] == "pass", c["continuity"]
    assert "follows on from your statement ending 12 Nov 2026" in c["continuity"]["detail"]
    client.post(f"/api/imports/{up2['batch_id']}/commit")

    sugg = client.get("/api/transfers/suggestions").json()
    pair = next(x for x in sugg if {x["a"]["account_id"], x["b"]["account_id"]} == {card, sbi})
    assert any("full amount due" in r for r in pair["reasons"])


def test_card_payment_with_reward_links_to_the_repayment_row(client):
    """A bank payment split as card + reward (part of the bill paid with points) still matches the
    repayment line on the next card statement, and confirming keeps the split."""
    card = new_account(client, "Liabilities › Credit cards", "slice card", kind="credit_card")
    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    rewards = acct_id(client, "Income › Cashback & rewards")
    up = upload(client, slice_card_pdf(OCT_NOV)).json()
    preview(client, up, card)
    client.post(f"/api/imports/{up['batch_id']}/commit")

    reward = 200
    bank = sbi_like([(date(2026, 11, 20), " WDL TFR   UPI/DR/700000000001/CRED/UTIB/cred@pay/Paym   0000000000001 AT 00001 SAMPLE",
                      -(SPENT - reward))], 1_000_000, period=("01-11-2026", "30-11-2026"))
    b = client.post("/api/imports", files={"file": ("Email_Statement.xlsx", bank, "application/octet-stream")}).json()
    preview(client, b, sbi)
    client.post(f"/api/imports/{b['batch_id']}/commit")
    pay = next(t for t in client.get("/api/transactions", params={"account_id": sbi}).json()["items"])
    r = client.put(f"/api/transactions/{pay['id']}/lines", json={"lines": [
        {"account_id": card, "amount": SPENT}, {"account_id": rewards, "amount": -reward}]})
    assert r.status_code == 200, r.text

    nxt = slice_card_pdf([(date(2026, 12, 2), "Bakery", 25000)], credits=[(date(2026, 11, 21), "Repayment", SPENT)],
                         period="13 NOV - 12 DEC", due_on="28 Dec")
    up2 = upload(client, nxt).json()
    preview(client, up2, card)
    client.post(f"/api/imports/{up2['batch_id']}/commit")

    sugg = client.get("/api/transfers/suggestions").json()
    s = next(x for x in sugg if x["kind"] == "already_recorded")
    assert s["a"]["id"] == pay["id"] and s["b"]["amount"] == SPENT
    assert client.post("/api/transfers/confirm", json={"a_id": s["a"]["id"], "b_id": s["b"]["id"]}).status_code == 200

    kept = client.get(f"/api/transactions/{pay['id']}").json()
    assert sorted(l["amount"] for l in kept["lines"] if not l["is_source"]) == [-reward, SPENT]  # split kept
    bal = {a["id"]: a["balance"] for a in client.get("/api/dashboard?month=2026-12").json()["accounts"]}
    assert bal[card] == -25000  # the repayment is counted once

    # listed under the card, the bank payment shows from the card's side: money in, from SBI
    row = next(t for t in client.get("/api/transactions", params={"account_id": card}).json()["items"] if t["id"] == pay["id"])
    assert row["seen_from"] == {"account_id": card, "account_ids": [card], "account": "Credit cards › slice card", "amount": SPENT, "from": "Bank accounts › SBI Savings"}
    own = client.get("/api/transactions", params={"account_id": sbi}).json()["items"]
    assert "seen_from" not in next(t for t in own if t["id"] == pay["id"])  # its own account: as before


def test_missing_card_statement_breaks_continuity(client):
    card = new_account(client, "Liabilities › Credit cards", "slice card", kind="credit_card")
    up = upload(client, slice_card_pdf(OCT_NOV)).json()
    preview(client, up, card)
    client.post(f"/api/imports/{up['batch_id']}/commit")
    # skip a month: 13 Nov – 12 Dec is not imported
    later = slice_card_pdf([(date(2027, 1, 3), "Bakery", 25000)], period="13 DEC - 12 JAN", due_on="28 Jan")
    c = checks(preview(client, upload(client, later).json(), card))["continuity"]
    assert c["status"] == "fail" and "13 Nov 2026 – 12 Dec 2026" in c["detail"], c


def test_older_card_statement_imported_later_and_excess_balance(client):
    """The month before an imported statement can be imported afterwards; "Excess balance" counts as money out."""
    card = new_account(client, "Liabilities › Credit cards", "slice card", kind="credit_card")
    up = upload(client, slice_card_pdf(OCT_NOV)).json()
    preview(client, up, card)
    client.post(f"/api/imports/{up['batch_id']}/commit")

    sep = [(date(2026, 9, 14), "Tea stall", 20000), (date(2026, 10, 11), "Petrol pump", 50000)]
    older = slice_card_pdf(sep, credits=[(date(2026, 9, 16), "Online shop", 45000)], excess=(date(2026, 9, 16), 35000),
                           period="13 SEP - 12 OCT", due_on="28 Oct")
    up2 = upload(client, older).json()
    assert up2["detections"][0]["version"] == 2
    p = preview(client, up2, card)
    c = checks(p)
    assert c["summary"]["status"] == "pass", c["summary"]  # spends + excess balance = rows' money out
    assert sorted(r["amount"] for r in p["rows"]) == [-50000, -35000, -20000, 45000]
    assert c["continuity"]["status"] == "pass" and "leads into your statement from 13 Oct 2026" in c["continuity"]["detail"]
    assert p["summary"]["due"] == 60000
    client.post(f"/api/imports/{up2['batch_id']}/commit")

    # a statement two months earlier: the month in between is reported missing
    jul = slice_card_pdf([(date(2026, 7, 20), "Tea stall", 1000)], period="13 JUL - 12 AUG", due_on="28 Aug")
    c = checks(preview(client, upload(client, jul).json(), card))["continuity"]
    assert c["status"] == "fail" and "13 Aug 2026 – 12 Sep 2026" in c["detail"], c


def test_password_protected_pdf(client):
    card = new_account(client, "Liabilities › Credit cards", "slice card", kind="credit_card")
    data = slice_card_pdf(OCT_NOV, password="cardpw")
    assert upload(client, data).json()["code"] == "password_required"
    assert upload(client, data, password="nope").json()["code"] == "wrong_password"
    r = upload(client, data, password="cardpw", account_id=str(card), remember="true").json()
    assert r["password_protected"] and r["password_saved"]
    r = upload(client, data, account_id=str(card)).json()
    assert r["used_saved_password"] and r["detections"][0]["name"] == "slice · Credit card (PDF)"


def test_reader_password_errors_and_plain_pdf():
    data = slice_card_pdf(OCT_NOV[:2], password="x1")
    for pw, err in ((None, PasswordRequired), ("bad", WrongPassword)):
        try:
            read_file(data, pw)
            raise AssertionError("should have failed")
        except err:
            pass
    rr = read_file(data, "x1")
    assert rr.kind == "pdf" and rr.encrypted and rr.sheets[0].xs
    plain = read_file(slice_card_pdf(OCT_NOV[:2]), "typed-anyway")
    assert not plain.encrypted  # an unprotected PDF ignores a typed password


TABLE_ROWS = [
    (date(2026, 9, 2), "AMAZON PAY INDIA PRIVATE LIMITED BANGALORE IN", -123456),
    (date(2026, 9, 5), "PAYMENT RECEIVED - THANK YOU", 50000),
    (date(2026, 9, 9), "SWIGGY", -45000),
    (date(2026, 9, 12), "FUEL SURCHARGE REVERSAL", 1000),
    (date(2026, 9, 20), "IRCTC WEB BOOKING NEW DELHI RAILWAY RESERVATION", -99900),
]
TABLE_SPEC = {
    "header": ["Date", "Transaction Details", "Amount (Rs.)"],
    "columns": {"date": "Date", "description": "Transaction Details", "amount": "Amount (Rs.)"},
    "amount_style": "amount_drcr_suffix", "date_formats": ["%d/%m/%Y"], "stop_at": ["End of Statement"],
    "description": {"join_lines": "nospace"},
    "meta": {"account_number": "Card No", "period": "Statement Period"},
    "dedupe": ["date", "amount", "description"],
}


def test_table_pdf_lines_up_columns_and_joins_wrapped_text():
    rr = read_file(table_card_pdf(TABLE_ROWS, per_page=2))
    res = engine.parse(rr.sheets, TABLE_SPEC)
    assert [(r["date"], r["amount"]) for r in res.rows] == [(d.isoformat(), a) for d, _, a in TABLE_ROWS]
    assert res.rows[0]["description"] == TABLE_ROWS[0][1]  # the wrapped tail is joined back on
    assert res.rows[4]["description"] == TABLE_ROWS[4][1]
    assert res.meta["account_last4"] == "9876" and res.meta["period_to"] == "2026-09-30"
    assert not any("Amount" in str(s["cells"]) for s in res.skipped)  # header repeated per page is dropped


def test_table_pdf_through_the_wizard(client):
    card = new_account(client, "Liabilities › Credit cards", "Test card", kind="credit_card")
    up = upload(client, table_card_pdf(TABLE_ROWS)).json()
    assert up["detections"] == []
    sug = client.get(f"/api/imports/{up['batch_id']}/suggest").json()
    assert sug["header"] == ["Date", "Transaction Details", "Amount (Rs.)"]
    t = client.post("/api/formats/test", json={"batch_id": up["batch_id"], "spec": TABLE_SPEC}).json()
    assert t["ok"] and t["rows_found"] == 5
    f = client.post("/api/formats", json={"name": "Test card PDF", "spec": TABLE_SPEC}).json()
    p = preview(client, up, card, f["id"])
    assert p["rows_new"] == 5 and sum(r["amount"] for r in p["rows"]) == sum(a for _, _, a in TABLE_ROWS)


def test_lines_spec_is_validated(client):
    bad = {"pdf": {"mode": "lines", "record": ["^(?P<description>.+)  (?P<amount>[\\d.]+$"]}}
    r = client.post("/api/formats", json={"name": "Broken", "spec": bad})
    assert r.status_code == 400 and "regex" in r.json()["detail"].lower()
    no_date = {"pdf": {"mode": "lines", "record": ["^(?P<description>.+)  (?P<amount>[\\d.]+)$"]}}
    r = client.post("/api/formats", json={"name": "No date", "spec": no_date})
    assert r.status_code == 400 and "date" in r.json()["detail"]


def test_yearless_dates_pick_the_nearest_year():
    assert engine.dates_in("13 DEC - 12 JAN", date(2027, 1, 10)) == [date(2026, 12, 13), date(2027, 1, 12)]
    assert engine.dates_in("Due on 28 Nov", date(2026, 11, 12)) == [date(2026, 11, 28)]
    assert engine.dates_in("01/09/2026 To 30/09/2026") == [date(2026, 9, 1), date(2026, 9, 30)]


SEP_OCT = [
    (date(2026, 9, 19), "TEST MART", -31000),
    (date(2026, 9, 26), "SOME PHARMACY", -98750),
    (date(2026, 10, 1), "FUEL STATION", -120040),
    (date(2026, 10, 3), "Fuel Cashback Rebates", 1200),
    (date(2026, 10, 5), "MB/IB PAYMENT #TEST0000000001", 2500000),
    (date(2026, 10, 9), "BIG SHOP", -1800000),
    (date(2026, 10, 13), "Transaction conversion into EMI", 1800000),
    (date(2026, 10, 13), "EMI Processing Fee, Ref# 00000001", -19900),
    (date(2026, 10, 13), "GST", -3582),
]
AXIS_OPENING = 2500000


def test_axis_card_pdf(client):
    from .fakes import axis_card_pdf

    card = new_account(client, "Liabilities › Credit cards", "Axis card", kind="credit_card")
    data = axis_card_pdf(SEP_OCT, AXIS_OPENING)
    assert upload(client, data).json()["code"] == "password_required"
    up = upload(client, data, password="TEST1234", account_id=str(card), remember="true").json()
    assert up["password_saved"] and up["detections"][0]["name"] == "Axis · Credit card (PDF)"
    assert up["detections"][0]["score"] == 100

    p = preview(client, up, card)
    assert p["rows_found"] == len(SEP_OCT)
    # newest-first file: oldest row first after reading; same-day rows keep their true (reversed) order
    assert [(r["date"], r["amount"]) for r in p["rows"]][-3:] == [("2026-10-13", -3582), ("2026-10-13", -19900), ("2026-10-13", 1800000)]
    assert sorted((r["date"], r["amount"]) for r in p["rows"]) == sorted((d.isoformat(), a) for d, _, a in SEP_OCT)
    due = AXIS_OPENING - sum(a for _, _, a in SEP_OCT)
    c = checks(p)
    assert c["summary"]["status"] == "pass" and "matches the closing balance" in c["summary"]["detail"]
    assert p["opening_balance"] == -AXIS_OPENING and p["closing_balance"] == -due
    assert p["meta"]["due_date"] == "2026-11-09" and p["meta"]["account_last4"] == "4321"
    assert p["summary"]["due"] == due
    assert not any("SHOP" in str(s["cells"]) and "12000" in str(s["cells"]) for s in p["skipped"])  # loans table ignored
    client.post(f"/api/imports/{up['batch_id']}/commit")

    dash = client.get("/api/dashboard?month=2026-10").json()
    row = next(a for a in dash["accounts"] if a["id"] == card)
    assert row["balance"] == -due  # opening balance was taken from the statement
    assert row["card"]["due"] == due and row["card"]["due_date"] == "2026-11-09"
    assert any(h["title"] == "Credit cards › Axis card: balances agree" for h in dash["health"])

    # next month: picked up with the saved password, continues from this one, and the date gap
    # between the two statements (no period printed) is not reported as a missing statement
    nov = [(date(2026, 10, 25), "MB/IB PAYMENT #TEST0000000002", due), (date(2026, 11, 2), "BAKERY", -50000)]
    up2 = upload(client, axis_card_pdf(nov, due, month="Nov 2026", due_date="09 Dec '26"), account_id=str(card)).json()
    assert up2["used_saved_password"]
    p2 = preview(client, up2, card)
    assert checks(p2)["continuity"]["status"] == "pass"
    client.post(f"/api/imports/{up2['batch_id']}/commit")
    health = client.get("/api/dashboard").json()["health"]
    assert not any("missing" in h["title"] for h in health)


def test_older_axis_statement_imported_after_newer_moves_the_opening_balance(client):
    """Import November, then October: the account now starts where October starts, the two
    statements count as joined up, and undoing October puts the start back at November's."""
    from .fakes import axis_card_pdf

    card = new_account(client, "Liabilities › Credit cards", "Axis card", kind="credit_card")
    due = AXIS_OPENING - sum(a for _, _, a in SEP_OCT)
    nov = [(date(2026, 10, 25), "MB/IB PAYMENT #TEST0000000002", due), (date(2026, 11, 2), "BAKERY", -50000)]

    def bring_in(data):
        up = upload(client, data, password="TEST1234", account_id=str(card)).json()
        preview(client, up, card)
        return client.post(f"/api/imports/{up['batch_id']}/commit").json()

    bring_in(axis_card_pdf(nov, due, month="Nov 2026", due_date="09 Dec '26"))
    def acc():
        stack = list(client.get("/api/accounts").json())
        while stack:
            n = stack.pop()
            if n["id"] == card:
                return n
            stack += n.get("children", [])
    assert acc()["opening_balance"] == -due

    res = bring_in(axis_card_pdf(SEP_OCT, AXIS_OPENING))
    assert acc()["opening_balance"] == -AXIS_OPENING and acc()["opening_date"] == "2026-09-18"
    assert any("earliest statement" in n for n in res["notes"])
    dash = client.get("/api/dashboard").json()
    assert next(a for a in dash["accounts"] if a["id"] == card)["balance"] == -50000
    assert not any("missing" in h["title"] for h in dash["health"])
    assert any(h["title"] == "Credit cards › Axis card: balances agree" for h in dash["health"])

    october = next(b for b in client.get("/api/imports").json() if b["period_to"] == "2026-10-13")
    client.post(f"/api/imports/{october['id']}/undo")
    assert acc()["opening_balance"] == -due


def test_health_flags_what_the_balance_checks_cannot_see(client):
    """A card paid from the bank but with no statements of its own, entries older than an account's
    first statement, and cash below zero: none of these show up as "ledger and statement differ"."""
    card = new_account(client, "Liabilities › Credit cards", "Other card", kind="credit_card")
    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    bank = sbi_like([(date(2026, 8, 20), " WDL TFR   UPI/DR/600000000001/CRED Club/UTIB/cred.club@/pay   0000000000002 AT 00001 SAMPLE",
                      -500000)], 1_000_000, period=("01-08-2026", "31-08-2026"))
    b = client.post("/api/imports", files={"file": ("Email_Statement.xlsx", bank, "application/octet-stream")}).json()
    preview(client, b, sbi)
    client.post(f"/api/imports/{b['batch_id']}/commit")
    pay = client.get("/api/transactions", params={"account_id": sbi}).json()["items"][0]
    client.post("/api/transactions/categorize", json={"ids": [pay["id"]], "account_id": card})

    health = lambda: {h["title"]: h for h in client.get("/api/dashboard").json()["health"]}  # noqa: E731
    h = health()
    assert h["Credit cards › Other card: no statements imported"]["level"] == "bad"
    assert "20 Aug 2026" in h["Credit cards › Other card: no statements imported"]["detail"]
    assert "Credit cards › Other card: balances agree" not in h

    # its first statement starts in October, but the August payment is older than that
    up = upload(client, slice_card_pdf(OCT_NOV)).json()
    preview(client, up, card)
    client.post(f"/api/imports/{up['batch_id']}/commit")
    h = health()
    assert "Credit cards › Other card: no statements imported" not in h
    early = h["Credit cards › Other card: entries before its first statement"]
    assert early["level"] == "warn" and "20 Aug 2026" in early["detail"] and "13 Oct 2026" in early["detail"]

    # cash can't go below zero
    cash = acct_id(client, "Assets › Cash & wallets › Cash in hand")
    food = acct_id(client, "Expenses › Food › Eating out")
    client.post("/api/transactions", json={"date": "2026-08-10", "description": "Lunch", "lines": [
        {"account_id": cash, "amount": -30000}, {"account_id": food, "amount": 30000}]})
    assert health()["Cash & wallets › Cash in hand is below zero"]["level"] == "warn"


def test_health_flags_a_first_statement_that_opens_with_an_old_balance(client):
    """The card's first statement starts in October owing money, the bank goes back to August, and
    the old bill is paid after October starts, so no entry is older than the first statement."""
    from .fakes import sbm_card_pdf

    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    card = new_account(client, "Liabilities › Credit cards", "Late card", kind="credit_card")
    bank = sbi_like([(date(2026, 8, 20), " WDL TFR   UPI/DR/600000000001/Tea stall/YESB/tea@ok/pay   0000000000002 AT 00001 SAMPLE",
                      -10000)], 1_000_000, period=("01-08-2026", "31-08-2026"))
    b = client.post("/api/imports", files={"file": ("Email_Statement.xlsx", bank, "application/octet-stream")}).json()
    preview(client, b, sbi)
    client.post(f"/api/imports/{b['batch_id']}/commit")

    def add(rows, opening, period, due_on):
        up = upload(client, sbm_card_pdf(rows, opening, period=period, due_on=due_on), password="TEST1234").json()
        preview(client, up, card)
        client.post(f"/api/imports/{up['batch_id']}/commit")

    title = "Credit cards › Late card: starts with a balance from earlier"
    health = lambda: {h["title"]: h for h in client.get("/api/dashboard").json()["health"]}  # noqa: E731
    add([(date(2026, 10, 15), "Bill Payment/bill amount", 100000)], 100000, ("10-10-2026", "09-11-2026"), "25-11-2026")
    h = health()[title]
    assert h["level"] == "warn" and "10 Oct 2026" in h["detail"] and "01 Aug 2026" in h["detail"], h

    # the statement before it opens at zero: nothing older is missing
    add([(date(2026, 9, 12), "UPI/DR/000000000001/Tea stall/YESB/tea@ok/Payment fr", -100000)], 0,
        ("10-09-2026", "09-10-2026"), "25-10-2026")
    assert title not in health()


SBM_SEP_OCT = [
    (date(2026, 9, 12), "UPI/DR/000000000001/Tea stall/YESB/tea@ok/Payment fr", -2000),
    (date(2026, 9, 17), "UPI/DR/000000000002/Mobile rech/UTIB/recharge@ok/UPIIntent", -19900),
    (date(2026, 9, 25), "Bill Payment/bill amount", 50000),
    (date(2026, 10, 3), "UPI/DR/000000000003/Green groce/YESB/grocer@ok/Payment fr", -45050),
]


def test_sbm_card_pdf(client):
    from .fakes import sbm_card_pdf

    card = new_account(client, "Liabilities › Credit cards", "SBM card", kind="credit_card")
    data = sbm_card_pdf(SBM_SEP_OCT, 50000)
    assert upload(client, data).json()["code"] == "password_required"
    up = upload(client, data, password="TEST1234", account_id=str(card), remember="true").json()
    top = up["detections"][0]
    assert top["name"] == "SBM · ZET credit card (PDF)" and top["score"] == 100
    assert all(d["score"] == 0 for d in up["detections"][1:])

    p = preview(client, up, card)
    assert p["rows_found"] == len(SBM_SEP_OCT)  # the reference text after the table isn't read as rows
    assert [(r["date"], r["amount"]) for r in p["rows"]] == [(d.isoformat(), a) for d, _, a in SBM_SEP_OCT]
    due = 50000 - sum(a for _, _, a in SBM_SEP_OCT)
    c = checks(p)
    assert c["summary"]["status"] == "pass", c["summary"]
    assert p["opening_balance"] == -50000 and p["closing_balance"] == -due
    assert (p["meta"]["account_last4"], p["meta"]["period_from"], p["meta"]["period_to"], p["meta"]["due_date"]) == \
        ("4321", "2026-09-10", "2026-10-09", "2026-10-25")
    client.post(f"/api/imports/{up['batch_id']}/commit")
    again = preview(client, upload(client, data, account_id=str(card)).json(), card)  # saved password
    assert again["rows_duplicate"] == len(SBM_SEP_OCT) and again["rows_new"] == 0

    # next month: the columns sit elsewhere, interest and GST appear as rows, and it opens where this one closed
    nov = [(date(2026, 10, 29), "Repayment/BBPS Repayment", due), (date(2026, 11, 10), "INTEREST/FINANCE CHARGES", -504),
           (date(2026, 11, 10), "FINANCE CHARGES GST", -91)]
    up2 = upload(client, sbm_card_pdf(nov, due, period=("10-10-2026", "09-11-2026"), due_on="25-11-2026", desc_x=115),
                 account_id=str(card)).json()
    p2 = preview(client, up2, card)
    assert [r["amount"] for r in p2["rows"]] == [due, -504, -91]
    assert checks(p2)["summary"]["status"] == "pass" and checks(p2)["continuity"]["status"] == "pass", checks(p2)["continuity"]
    client.post(f"/api/imports/{up2['batch_id']}/commit")
    dash = client.get("/api/dashboard").json()
    assert next(a for a in dash["accounts"] if a["id"] == card)["balance"] == -595
    assert any(h["title"] == "Credit cards › SBM card: balances agree" for h in dash["health"])
