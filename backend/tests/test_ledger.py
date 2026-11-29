"""Any account's ledger: opening, running and closing balance over a date range, and its export. Synthetic data."""
import csv
import io

import openpyxl

from .conftest import acct_id, new_account


def _setup(client):
    wallet = new_account(client, "Assets › Cash & wallets", "Wallet", kind="cash", opening_balance=10000)
    card = new_account(client, "Liabilities › Credit cards", "Test card", kind="credit_card")
    food = acct_id(client, "Expenses › Food › Eating out")
    groceries = acct_id(client, "Expenses › Food › Groceries")
    salary = acct_id(client, "Income › Salary")
    add = lambda d, desc, lines: client.post("/api/transactions", json={"date": d, "description": desc, "lines": lines})  # noqa: E731
    add("2026-07-20", "Pay", [{"account_id": wallet, "amount": 50000}, {"account_id": salary, "amount": -50000}])
    add("2026-08-01", "Lunch", [{"account_id": wallet, "amount": -700}, {"account_id": food, "amount": 700}])
    add("2026-08-10", "Shop", [{"account_id": card, "amount": -2300}, {"account_id": groceries, "amount": 2300}])
    add("2026-08-20", "Card bill", [{"account_id": wallet, "amount": -2300}, {"account_id": card, "amount": 2300}])
    add("2026-09-05", "Dinner", [{"account_id": card, "amount": -900}, {"account_id": food, "amount": 900}])
    return wallet, card, food, salary


def test_ledger_has_opening_running_and_closing_balance(client):
    wallet, card, food, salary = _setup(client)

    led = client.get(f"/api/accounts/{wallet}/ledger").json()
    assert led["opening"] == 10000  # the account's own opening balance
    assert [(r["description"], r["amount"], r["balance"]) for r in led["rows"]] == [
        ("Pay", 50000, 60000), ("Lunch", -700, 59300), ("Card bill", -2300, 57000)]
    assert led["closing"] == 57000 and (led["money_in"], led["money_out"]) == (50000, -3000)
    assert led["rows"][2]["against"] == "Credit cards › Test card"

    # a date range starts from the balance on the day before
    aug = client.get(f"/api/accounts/{wallet}/ledger", params={"date_from": "2026-08-01", "date_to": "2026-08-31"}).json()
    assert aug["opening"] == 60000 and aug["closing"] == 57000 and len(aug["rows"]) == 2

    # what you owe counts up: a card's purchases raise its balance, the bill brings it down
    c = client.get(f"/api/accounts/{card}/ledger").json()
    assert c["flipped"] and [r["balance"] for r in c["rows"]] == [2300, 0, 900] and c["closing"] == 900

    # income counts up too; a group covers every account in it, and a move inside it nets out
    assert client.get(f"/api/accounts/{salary}/ledger").json()["closing"] == 50000
    food_group = next(a["id"] for a in client.get("/api/accounts/flat").json() if a["path"] == "Expenses › Food")
    g = client.get(f"/api/accounts/{food_group}/ledger").json()
    assert g["closing"] == 3900 and [r["account"] for r in g["rows"]] == ["Food › Eating out", "Food › Groceries", "Food › Eating out"]


def test_ledger_exports_as_excel_and_csv(client):
    wallet, *_ = _setup(client)
    r = client.get(f"/api/accounts/{wallet}/ledger/export", params={"format": "csv", "date_from": "2026-08-01"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[1][1] == "Opening balance" and rows[1][5] == "600.00"
    assert [x[1] for x in rows[2:4]] == ["Lunch", "Card bill"]
    assert rows[-1][1] == "Closing balance" and rows[-1][5] == "570.00"

    x = client.get(f"/api/accounts/{wallet}/ledger/export", params={"format": "xlsx"})
    ws = openpyxl.load_workbook(io.BytesIO(x.content)).active
    values = [[c.value for c in row] for row in ws.iter_rows()]
    assert values[0][0].endswith("· ledger")
    assert any(v[1] == "Closing balance" and v[5] == 570 for v in values)
    assert client.get(f"/api/accounts/{wallet}/ledger/export", params={"format": "pdf"}).status_code == 400
