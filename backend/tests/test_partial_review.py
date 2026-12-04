"""An entry with any part left in Uncategorized shows in Review. Synthetic data only."""
from .conftest import acct_id, new_account


def review_ids(client):
    return {t["id"] for t in client.get("/api/transactions", params={"status": "review"}).json()["items"]}


def test_split_with_an_uncategorized_part_is_in_review(client):
    wallet = new_account(client, "Assets › Cash & wallets", "Wallet", kind="cash", opening_balance=5000)
    food = acct_id(client, "Expenses › Food › Eating out")
    uncat = acct_id(client, "Equity › Uncategorized")
    t = client.post("/api/transactions", json={"date": "2026-07-20", "description": "Lunch", "lines": [
        {"account_id": wallet, "amount": -700}, {"account_id": food, "amount": 650}, {"account_id": uncat, "amount": 50}]}).json()
    assert t["status"] == "uncategorized" and t["id"] in review_ids(client)
    # sorting out the rest takes it out of Review
    t = client.put(f"/api/transactions/{t['id']}", json={"date": "2026-07-20", "description": "Lunch", "lines": [
        {"account_id": wallet, "amount": -700}, {"account_id": food, "amount": 700}]}).json()
    assert t["status"] == "categorized" and t["id"] not in review_ids(client)
