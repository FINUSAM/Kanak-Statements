"""Data health reminders: a card's next bill once it's out, a fresh bank statement every month, and
card bills that aren't paid. Made-up statements only."""
from datetime import date

from kanak import reports

from .conftest import new_account
from .fakes import sbi_like, sbm_card_pdf


def _commit(client, data, account, name="statement.pdf", **form):
    up = client.post("/api/imports", files={"file": (name, data, "application/octet-stream")}, data=form).json()
    assert "batch_id" in up, up
    r = client.post(f"/api/imports/{up['batch_id']}/preview", json={"account_id": account, "format_id": up["detections"][0]["format_id"]})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/imports/{up['batch_id']}/commit").status_code == 200


def _health(client, monkeypatch, today):
    monkeypatch.setattr(reports, "_today", lambda: today)
    return {h["title"]: h for h in client.get("/api/dashboard").json()["health"]}


def test_reminders_for_new_statements_and_unpaid_bills(client, monkeypatch):
    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    card = new_account(client, "Liabilities › Credit cards", "Test card", kind="credit_card")
    new_account(client, "Liabilities › Credit cards", "Unused card", kind="credit_card")

    bank = sbi_like([(date(2026, 8, 20), " WDL TFR   UPI/DR/600000000001/Tea stall/YESB/tea@ok/pay   0000000000002 AT 00001 SAMPLE",
                      -10000)], 1_000_000, period=("01-08-2026", "31-08-2026"))
    _commit(client, bank, sbi, name="Email_Statement.xlsx")
    # two monthly bills closing on the 9th, each due on the 25th; the second asks for ₹50
    _commit(client, sbm_card_pdf([(date(2026, 8, 14), "UPI/DR/000000000001/Tea stall/YESB/tea@ok/Payment fr", -2000)], 0,
                                 period=("10-08-2026", "09-09-2026"), due_on="25-09-2026"), card, password="TEST1234")
    _commit(client, sbm_card_pdf([(date(2026, 9, 20), "UPI/DR/000000000002/Green groce/YESB/grocer@ok/Payment fr", -3000)], 2000,
                                 period=("10-09-2026", "09-10-2026"), due_on="25-10-2026"), card, password="TEST1234")

    ready, bank_due = "Credit cards › Test card: new bill ready to import", "Bank accounts › SBI Savings: time for a new statement"
    h = _health(client, monkeypatch, date(2026, 10, 20))
    assert ready not in h
    assert h[bank_due]["level"] == "warn" and "31 Aug 2026" in h[bank_due]["detail"] and "01 Sep 2026" in h[bank_due]["detail"]
    assert h["Credit cards › Test card: bill not paid"]["level"] == "bad"
    assert "₹50.00" in h["Credit cards › Test card: bill not paid"]["detail"]
    assert not any("Unused card" in t for t in h)  # never used: nothing to ask for

    h = _health(client, monkeypatch, date(2026, 11, 5))
    assert ready not in h and h["Credit cards › Test card: bill overdue"]["level"] == "bad"

    h = _health(client, monkeypatch, date(2026, 11, 11))  # closed on the 9th, out two days later
    assert h[ready]["level"] == "warn" and "10 Oct 2026 – 09 Nov 2026" in h[ready]["detail"]
    assert "2 bills" in _health(client, monkeypatch, date(2026, 12, 12))[ready]["detail"]

    # paid off: no more bill warnings
    client.post("/api/transactions", json={"date": "2026-10-15", "description": "Card payment", "lines": [
        {"account_id": card, "amount": 5000}, {"account_id": sbi, "amount": -5000}]})
    h = _health(client, monkeypatch, date(2026, 10, 20))
    assert not any(t.startswith("Credit cards › Test card: bill") for t in h)


def test_bill_day_short_months():
    assert reports._on_day(2027, 2, 31) == date(2027, 2, 28)
    assert reports._add_month(date(2026, 12, 31)) == date(2027, 1, 31)
    assert reports._add_month(date(2027, 1, 31)) == date(2027, 2, 28)
