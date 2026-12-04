"""Opening balances are double entry: each is an entry against Equity › Opening balances, so the books
always add up to zero. Synthetic data only."""
import json
from datetime import date
from urllib.parse import unquote

from .conftest import acct_id, new_account
from .fakes import sbi_like
from .test_flow import AUG, OPENING, run_import, upload


def books(client) -> tuple[bool, dict]:
    """(do the books balance, {root type: balance as the Accounts page shows it})"""
    roots = {n["root_type"]: n["balance"] for n in client.get("/api/accounts").json()}
    health = client.get("/api/dashboard").json()["health"]
    ok = any(h["title"] == "Books balance" for h in health) and not any(h["title"].startswith("Books are off") for h in health)
    # natural signs: income and equity are flipped, so assets + expenses = liabilities' debt + income + equity
    return ok and roots["asset"] + roots["liability"] + roots["expense"] - roots["income"] - roots["equity"] == 0, roots


def opening_equity(client) -> int:
    """Equity › Opening balances (Equity as a whole also holds what isn't categorized yet)"""
    return client.get(f"/api/accounts/{acct_id(client, 'Equity › Opening balances')}/ledger").json()["closing"]


def opening_rows(client):
    ob = acct_id(client, "Equity › Opening balances")
    return client.get("/api/transactions", params={"accounts": ob}).json()["items"]


def popup(r) -> dict | None:
    h = r.headers.get("x-activity")
    return json.loads(unquote(h)) if h else None


def test_typed_opening_balance_has_an_equity_side(client):
    wallet = new_account(client, "Assets › Cash & wallets", "Wallet", kind="cash", opening_balance=5000)
    ok, roots = books(client)
    assert ok and roots["asset"] == 5000 and roots["equity"] == 5000
    [o] = opening_rows(client)
    assert o["opening_for"] == wallet and o["description"] == "Opening balance"
    # it is not something that happened: the normal list leaves it out
    assert client.get("/api/transactions", params={"accounts": wallet}).json()["total"] == 0
    node = next(a for a in client.get("/api/accounts").json()[0]["children"][1]["children"] if a["id"] == wallet)
    assert node["opening_balance"] == 5000 and node["opening_date"] is None  # no date given


def test_undated_opening_stays_before_the_first_entry(client):
    wallet = new_account(client, "Assets › Cash & wallets", "Wallet", kind="cash", opening_balance=5000)
    food = acct_id(client, "Expenses › Food › Eating out")
    client.post("/api/transactions", json={"date": "2026-07-20", "description": "Lunch",
                                           "lines": [{"account_id": wallet, "amount": -700}, {"account_id": food, "amount": 700}]})
    [o] = opening_rows(client)
    assert o["date"] == "2026-07-19"
    july = client.get(f"/api/accounts/{wallet}/ledger", params={"date_from": "2026-07-01"}).json()
    assert july["opening"] == 0 and [r["amount"] for r in july["rows"]] == [5000, -700]  # dated inside the range: a row
    assert client.get(f"/api/accounts/{wallet}/ledger").json()["opening"] == 5000  # all time: the opening card


def test_editing_an_opening_balance_is_in_history_and_can_be_undone(client):
    bank = new_account(client, "Assets › Bank accounts", "Test bank", opening_balance=10000, opening_date="2026-07-31")
    r = client.patch(f"/api/accounts/{bank}", json={"opening_balance": 25000})
    p = popup(r)
    assert p["title"] == "Opening balance changed"
    [o] = opening_rows(client)
    assert o["amount"] == 25000 and o["date"] == "2026-07-31"  # a new amount keeps its date
    assert books(client)[0]
    assert client.post(f"/api/activity/{p['id']}/undo").status_code == 200
    assert opening_rows(client)[0]["amount"] == 10000 and books(client)[0]
    # zero removes it
    assert popup(client.patch(f"/api/accounts/{bank}", json={"opening_balance": 0}))["title"] == "Opening balance removed"
    assert opening_rows(client) == [] and opening_equity(client) == 0 and books(client)[0]


def test_opening_entry_is_changed_only_from_the_account(client):
    bank = new_account(client, "Assets › Bank accounts", "Test bank", opening_balance=10000, opening_date="2026-07-31")
    tid = opening_rows(client)[0]["id"]
    eq = acct_id(client, "Equity › Opening balances")
    lines = [{"account_id": bank, "amount": 1}, {"account_id": eq, "amount": -1}]
    assert client.put(f"/api/transactions/{tid}", json={"date": "2026-07-31", "description": "x", "lines": lines}).status_code == 400
    assert client.delete(f"/api/transactions/{tid}").status_code == 400
    # an account with only its opening balance can still be deleted, and takes the entry with it
    assert client.delete(f"/api/accounts/{bank}").status_code == 200
    assert opening_rows(client) == [] and books(client)[0]


def test_no_opening_balance_on_income_or_expenses(client):
    r = client.post("/api/accounts", json={"name": "Odd", "parent_id": acct_id(client, "Expenses › Food"),
                                           "kind": "category", "opening_balance": 100})
    assert r.status_code == 400
    food = acct_id(client, "Expenses › Food › Eating out")
    assert client.patch(f"/api/accounts/{food}", json={"opening_balance": 100}).status_code == 400


def test_statement_opening_is_an_entry_and_undo_removes_it(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    up, _, res = run_import(client, sbi_like(AUG, OPENING), sbi)
    [o] = opening_rows(client)
    assert o["amount"] == OPENING and o["opening_for"] == sbi and o["date"] == "2026-07-31"
    assert books(client)[0] and opening_equity(client) == OPENING
    assert client.post(f"/api/imports/{up['batch_id']}/undo").status_code == 200
    assert opening_rows(client) == [] and books(client)[0]


def test_old_one_sided_openings_become_entries(client):
    from kanak import db, ledger
    from kanak.models import Account

    bank = new_account(client, "Assets › Bank accounts", "Old bank")
    card = new_account(client, "Liabilities › Credit cards", "Old card", kind="credit_card")
    with db.SessionLocal() as s:  # how an older database kept them: a number on the account, no other side
        s.get(Account, bank).opening_balance, s.get(Account, bank).opening_date = 40000, date(2026, 7, 31)
        s.get(Account, card).opening_balance = -15000
        s.commit()
        assert ledger.move_openings_to_entries(s) == 2
        assert ledger.move_openings_to_entries(s) == 0  # safe to run at every start
        assert s.get(Account, bank).opening_balance == 0
    rows = {o["opening_for"]: o for o in opening_rows(client)}
    assert rows[bank]["date"] == "2026-07-31" and rows[bank]["amount"] == 40000
    assert books(client)[0] and opening_equity(client) == 25000  # 40,000 in the bank less 15,000 owed on the card
