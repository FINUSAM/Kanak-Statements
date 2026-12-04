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


def where(t) -> dict:
    return {l["account"]: l["amount"] for l in t["lines"]}


def test_picking_a_category_moves_only_the_uncategorized_part(client):
    card = new_account(client, "Liabilities › Credit cards", "Test card", kind="credit_card")
    pal = new_account(client, "Assets › People", "Pal", kind="person")
    food = acct_id(client, "Expenses › Food › Eating out")
    uncat = acct_id(client, "Equity › Uncategorized")
    # a manual entry left wholly to sort out: in Review, and its group shows what it cost
    umbrella = client.post("/api/transactions", json={"date": "2026-07-20", "description": "Umbrella", "lines": [
        {"account_id": card, "amount": -450}, {"account_id": uncat, "amount": 450}]}).json()
    [g] = [g for g in client.get("/api/review/groups").json() if umbrella["id"] in g["ids"]]
    assert g["total"] == -450
    # a manual split with one part left
    lunch = client.post("/api/transactions", json={"date": "2026-07-21", "description": "Lunch", "lines": [
        {"account_id": card, "amount": -700}, {"account_id": pal, "amount": 650}, {"account_id": uncat, "amount": 50}]}).json()
    pre = client.post("/api/transactions/categorize/preview", json={"ids": [umbrella["id"], lunch["id"]]}).json()
    assert pre == {"count": 2, "left_alone": 0, "splits": 0}
    r = client.post("/api/transactions/categorize", json={"ids": [umbrella["id"], lunch["id"]], "account_id": food}).json()
    assert r["updated"] == 2 and r["skipped"] == 0
    umbrella, lunch = (client.get(f"/api/transactions/{t['id']}").json() for t in (umbrella, lunch))
    assert where(umbrella) == {"Credit cards › Test card": -450, "Food › Eating out": 450} and umbrella["status"] == "categorized"
    assert where(lunch) == {"Credit cards › Test card": -700, "People › Pal": 650, "Food › Eating out": 50}
    assert review_ids(client) == set()
    # the rest can't go onto the entry's own side
    left = client.post("/api/transactions", json={"date": "2026-07-22", "description": "Odd", "lines": [
        {"account_id": card, "amount": -100}, {"account_id": uncat, "amount": 100}]}).json()
    assert client.post("/api/transactions/categorize", json={"ids": [left["id"]], "account_id": card}).json()["skipped"] == 1
    # and one that's fully sorted out is left as it is
    assert client.post("/api/transactions/categorize/preview", json={"ids": [umbrella["id"]]}).json()["left_alone"] == 1
