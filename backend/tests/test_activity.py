"""Activity history and undo."""
import json
from datetime import date
from urllib.parse import unquote

from .conftest import acct_id, new_account
from .fakes import sbi_like, slice_like
from .test_flow import AUG, OPENING, run_import, upload


def popup(r) -> dict | None:
    h = r.headers.get("x-activity")
    return json.loads(unquote(h)) if h else None


def txn(client, q):
    return next(t for t in client.get("/api/transactions", params={"q": q}).json()["items"])


def where(t):
    return [l["account"] for l in t["lines"] if not l["is_source"]]


def test_categorize_shows_popup_history_and_undo(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    eat = acct_id(client, "Expenses › Food › Eating out")
    g = txn(client, "GROCER")
    assert where(g) == ["Uncategorized"]

    r = client.post("/api/transactions/categorize", json={"ids": [g["id"]], "account_id": eat})
    p = popup(r)
    assert p["title"] == "Categorized" and "Uncategorized → Food › Eating out" in p["detail"] and "Grocer" in p["detail"]

    hist = client.get("/api/activity").json()["items"]
    assert hist[0]["id"] == p["id"] and hist[0]["undoable"]
    assert hist[1]["title"] == f"Imported {len(AUG)} rows into SBI"  # the import is in the history too

    u = client.post(f"/api/activity/{p['id']}/undo")
    assert u.status_code == 200 and u.json()["undone_at"]
    assert where(txn(client, "GROCER")) == ["Uncategorized"]
    assert client.post(f"/api/activity/{p['id']}/undo").status_code == 409  # only once

    # doing nothing new records nothing
    assert popup(client.patch(f"/api/transactions/{g['id']}", json={"notes": None})) is None


def test_undo_refuses_when_changed_later(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    eat = acct_id(client, "Expenses › Food › Eating out")
    groc = acct_id(client, "Expenses › Food › Groceries")
    g = txn(client, "GROCER")
    rules_before = len(client.get("/api/rules").json())
    first = popup(client.post("/api/transactions/categorize", json={"ids": [g["id"]], "account_id": eat}))
    second = popup(client.put(f"/api/transactions/{g['id']}/lines", json={"lines": [
        {"account_id": groc, "amount": 50000}, {"account_id": eat, "amount": 21000}], "create_rule": True}))
    assert second["title"] == "Split + rule added"
    assert len(client.get("/api/rules").json()) == rules_before + 1

    r = client.post(f"/api/activity/{first['id']}/undo")
    assert r.status_code == 409 and "changed after this" in r.json()["detail"]
    assert client.post(f"/api/activity/{second['id']}/undo").status_code == 200
    assert where(txn(client, "GROCER")) == ["Food › Eating out"] and len(client.get("/api/rules").json()) == rules_before  # rule removed
    assert client.post(f"/api/activity/{first['id']}/undo").status_code == 200
    assert where(txn(client, "GROCER")) == ["Uncategorized"]


def test_transfer_confirm_and_dismiss_undo(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    slc = new_account(client, "Assets › Bank accounts", "slice Savings")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    run_import(client, slice_like([(date(2026, 8, 16), "Fund Transfer-Credit-REF 700000000001-slice small finance bank-NESF-X-Payout",
                                    "R1", 350000)]), slc)
    pair = next(x for x in client.get("/api/transfers/suggestions").json() if {x["a"]["account_id"], x["b"]["account_id"]} == {sbi, slc})
    ids = {"a_id": pair["a"]["id"], "b_id": pair["b"]["id"]}

    before = {t["id"]: (t["status"], where(t)) for t in client.get("/api/transactions", params={"limit": 500}).json()["items"]}
    p = popup(client.post("/api/transfers/confirm", json=ids))
    assert p["title"] == "Transfer confirmed"
    assert not any(x["a"]["id"] == ids["a_id"] for x in client.get("/api/transfers/suggestions").json())
    assert client.post(f"/api/activity/{p['id']}/undo").status_code == 200
    after = {t["id"]: (t["status"], where(t)) for t in client.get("/api/transactions", params={"limit": 500}).json()["items"]}
    assert after == before  # both rows exactly as they were, and the suggestion is back
    assert any(x["a"]["id"] == ids["a_id"] for x in client.get("/api/transfers/suggestions").json())

    d = popup(client.post("/api/transfers/reject", json=ids))
    assert d["title"] == "Not a transfer" and d["detail"] == "Transfer suggestion dismissed"
    assert not any(x["a"]["id"] == ids["a_id"] for x in client.get("/api/transfers/suggestions").json())
    client.post(f"/api/activity/{d['id']}/undo")
    assert any(x["a"]["id"] == ids["a_id"] for x in client.get("/api/transfers/suggestions").json())


def test_deleted_manual_entry_comes_back(client):
    rahul = client.post("/api/people", json={"name": "Rahul"}).json()["id"]
    ent = acct_id(client, "Expenses › Entertainment")
    m = client.post("/api/transactions", json={"date": "2026-08-10", "description": "Movie", "notes": "his treat",
                                               "lines": [{"account_id": rahul, "amount": -30000}, {"account_id": ent, "amount": 30000}]})
    assert popup(m)["title"] == "Manual entry added"
    d = popup(client.delete(f"/api/transactions/{m.json()['id']}"))
    assert d["title"] == "Manual entry deleted" and "Movie" in d["detail"]
    assert client.post(f"/api/activity/{d['id']}/undo").status_code == 200
    back = client.get(f"/api/transactions/{m.json()['id']}").json()
    assert back["description"] == "Movie" and back["notes"] == "his treat" and back["date"] == "2026-08-10"
    assert sorted(l["amount"] for l in back["lines"]) == [-30000, 30000]
    assert client.get(f"/api/people/{rahul}/history").json()[0]["amount"] == -30000


def test_payee_merge_undo(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    payees = {p["name"]: p for p in client.get("/api/payees").json()}
    a, b = payees["Grocer"], payees["Tea Stal"] if "Tea Stal" in payees else next(p for n, p in payees.items() if n.lower().startswith("tea"))
    p = popup(client.post("/api/payees/merge", json={"from_id": b["id"], "into_id": a["id"]}))
    assert p["title"] == "Payees merged"
    assert not any(x["id"] == b["id"] for x in client.get("/api/payees").json())
    assert client.post(f"/api/activity/{p['id']}/undo").status_code == 200
    again = {x["id"]: x for x in client.get("/api/payees").json()}
    assert again[b["id"]]["name"] == b["name"] and len(again[b["id"]]["aliases"]) == len(b["aliases"])


def test_import_undo_from_history(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    up = upload(client, sbi_like(AUG, OPENING)).json()
    client.post(f"/api/imports/{up['batch_id']}/preview", json={"account_id": sbi, "format_id": up["detections"][0]["format_id"]})
    p = popup(client.post(f"/api/imports/{up['batch_id']}/commit"))
    assert p["title"] == f"Imported {len(AUG)} rows into SBI"
    assert client.get("/api/transactions").json()["total"] == len(AUG)
    assert client.post(f"/api/activity/{p['id']}/undo").status_code == 200
    assert client.get("/api/transactions").json()["total"] == 0
