import io
from datetime import date

import openpyxl

from .conftest import acct_id, new_account
from .fakes import generic_csv, sbi_like, slice_like

AUG = [
    (date(2026, 8, 1), " DEP TFR   NEFT*HDFC0000001*HDFCH0000001*EMPLOYER PVT L   0000000000003 AT 00001 SAMPLE", 5000000),
    (date(2026, 8, 3), " WDL TFR   UPI/DR/123456789012/GROCER/SBIN/grocer@ok/Paym   0000000000001 AT 00001 SAMPLE", -71000),
    (date(2026, 8, 3), " WDL TFR   UPI/DR/123456789013/TEA STAL/SBIN/tea@ok/Paym   0000000000001 AT 00001 SAMPLE", -2000),
    (date(2026, 8, 3), " WDL TFR   UPI/DR/123456789014/TEA STAL/SBIN/tea@ok/Paym   0000000000001 AT 00001 SAMPLE", -2000),
    (date(2026, 8, 9), " INTEREST CREDIT", 1200),
    (date(2026, 8, 16), " WDL TFR   UPI/DR/300000000001/slice sm/NESF/ccrepaymen/Paym   0000000000001 AT 00001 SAMPLE", -350000),
    (date(2026, 8, 20), " WDL TFR   UPI/DR/600000000001/CRED Club/UTIB/cred.club@/pay   0000000000002 AT 00001 SAMPLE", -500000),
]
SEP = [
    (date(2026, 9, 2), " WDL TFR   UPI/DR/223456789012/GROCER/SBIN/grocer@ok/Paym   0000000000001 AT 00001 SAMPLE", -45000),
    (date(2026, 9, 5), " CEMTEX DEP   ACHCr NACH0000000001\n 00000924 SOME PHARMA", 750),
]
OPENING = 100000


def upload(client, data, password=None, name="Email_Statement.xlsx"):
    files = {"file": (name, data, "application/octet-stream")}
    return client.post("/api/imports", files=files, data={"password": password} if password else {})


def run_import(client, data, account_id, password=None):
    r = upload(client, data, password)
    assert r.status_code == 200, r.text
    up = r.json()
    fmt = up["detections"][0]["format_id"]
    p = client.post(f"/api/imports/{up['batch_id']}/preview", json={"account_id": account_id, "format_id": fmt})
    assert p.status_code == 200, p.text
    c = client.post(f"/api/imports/{up['batch_id']}/commit")
    assert c.status_code == 200, c.text
    return up, p.json(), c.json()


def test_full_import_dedupe_continuity_and_undo(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    aug = sbi_like(AUG, OPENING, password="pw123")

    assert upload(client, aug).json()["code"] == "password_required"
    assert upload(client, aug, "wrong").json()["code"] == "wrong_password"

    up, prev, res = run_import(client, aug, sbi, password="pw123")
    assert up["detections"][0]["name"].startswith("SBI")
    checks = {c["key"]: c["status"] for c in prev["checks"]}
    assert checks["row_balance"] == "pass" and checks["summary"] == "pass" and checks["continuity"] == "skip"
    assert prev["rows_new"] == 7 and prev["rows_duplicate"] == 0
    assert res["imported"] == 7 and res["notes"]  # opening balance was set from the file
    # Two identical tea payments on the same day are both kept
    teas = client.get("/api/transactions", params={"q": "tea"}).json()
    assert teas["total"] == 2

    # Interest went to Income › Interest by default rule; card payments flagged as transfers
    txns = client.get("/api/transactions", params={"account_id": sbi, "limit": 50}).json()["items"]
    interest = next(t for t in txns if t["description"] == "INTEREST CREDIT")
    assert interest["lines"][1]["account"] == "Interest" and interest["categorized_by"] == "rule"
    cred = next(t for t in txns if "CRED" in t["description"])
    assert cred["status"] == "transfer_pending"

    # Ledger balance equals the statement's closing balance
    dash = client.get("/api/dashboard", params={"month": "2026-08"}).json()
    sbi_row = next(a for a in dash["accounts"] if a["id"] == sbi)
    closing = OPENING + sum(a for *_, a in AUG)
    assert sbi_row["balance"] == closing
    assert any(h["level"] == "ok" for h in dash["health"])

    # Overlapping second file: Aug again + Sep. Aug rows are duplicates; continuity passes.
    both = sbi_like(AUG + SEP, OPENING, password="pw123", period=("01-08-2026", "30-09-2026"))
    up2, prev2, res2 = run_import(client, both, sbi, password="pw123")
    assert prev2["rows_duplicate"] == 7 and prev2["rows_new"] == 2
    assert {c["key"]: c["status"] for c in prev2["checks"]}["continuity"] == "pass"
    assert res2["imported"] == 2

    # Undo the second import only
    u = client.post(f"/api/imports/{up2['batch_id']}/undo").json()
    assert u["removed"] == 2
    assert client.get("/api/transactions", params={"account_id": sbi}).json()["total"] == 7


def test_continuity_detects_gap(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    later_opening = OPENING + sum(a for *_, a in AUG) - 99900  # something is missing in between
    _, prev, _ = run_import(client, sbi_like([(date(2026, 10, 2), " INTEREST CREDIT", 10)], later_opening), sbi)
    assert {c["key"]: c["status"] for c in prev["checks"]}["continuity"] == "fail"


def test_transfer_between_own_accounts(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    slc = new_account(client, "Assets › Bank accounts", "slice Savings")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    run_import(client, slice_like([(date(2026, 8, 16), "Fund Transfer-Credit-REF 700000000001-slice small finance bank-NESF-X-Payout", "R1", 350000),
                                   (date(2026, 8, 17), "Interest Cr. for 16-Aug-2026", "R2", 51)]), slc)
    sugg = client.get("/api/transfers/suggestions").json()
    pair = next(x for x in sugg if {x["a"]["account_id"], x["b"]["account_id"]} == {sbi, slc})
    assert pair["a"]["amount"] == -pair["b"]["amount"]
    r = client.post("/api/transfers/confirm", json={"a_id": pair["a"]["id"], "b_id": pair["b"]["id"]})
    assert r.status_code == 200, r.text
    dash = client.get("/api/dashboard", params={"month": "2026-08"}).json()
    bal = {a["id"]: a["balance"] for a in dash["accounts"]}
    assert bal[slc] == 350000 + 51
    assert bal[sbi] == OPENING + sum(a for *_, a in AUG)
    # A transfer is not income
    assert dash["income"] == 5000000 * 0 + 1200 + 51  # only interest is categorized income; salary NEFT is uncategorized
    assert not any({x["a"]["account_id"], x["b"]["account_id"]} == {sbi, slc} for x in client.get("/api/transfers/suggestions").json())


def test_split_with_people_and_rule_from_it(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    rahul = client.post("/api/people", json={"name": "Rahul", "aliases": ["rahul.k@okaxis"]}).json()["id"]
    eat = acct_id(client, "Expenses › Food › Eating out")
    grocer = next(t for t in client.get("/api/transactions", params={"q": "GROCER"}).json()["items"])
    assert grocer["amount"] == -71000
    r = client.put(f"/api/transactions/{grocer['id']}/lines", json={
        "lines": [{"account_id": eat, "amount": 35500}, {"account_id": rahul, "amount": 35500, "memo": "his half"}],
        "create_rule": True})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "categorized"
    people = client.get("/api/people").json()
    assert next(p for p in people if p["id"] == rahul)["balance"] == 35500  # Rahul owes 355
    # The split picker puts recently used people first
    flat = {a["id"]: a for a in client.get("/api/accounts/flat").json()}
    assert flat[rahul]["last_used"]
    assert all(a["last_used"] is None for a in flat.values() if a["kind"] == "person" and a["id"] != rahul)
    # Lines that don't add up are refused
    bad = client.put(f"/api/transactions/{grocer['id']}/lines", json={"lines": [{"account_id": eat, "amount": 100}]})
    assert bad.status_code == 400
    # Manual entry: Rahul paid ₹900 for a movie, my share 300 -> I owe him
    ent = acct_id(client, "Expenses › Entertainment")
    m = client.post("/api/transactions", json={"date": "2026-08-10", "description": "Movie",
                                               "lines": [{"account_id": rahul, "amount": -30000}, {"account_id": ent, "amount": 30000}]})
    assert m.status_code == 200, m.text
    hist = client.get(f"/api/people/{rahul}/history").json()
    assert [h["balance"] for h in hist] == [35500, 5500]
    # A note on any entry: shown in history, found by search, kept when the manual entry is edited
    r = client.patch(f"/api/transactions/{grocer['id']}", json={"notes": "  Rahul's half of the party snacks "})
    assert r.status_code == 200 and r.json()["notes"] == "Rahul's half of the party snacks"
    assert [t["id"] for t in client.get("/api/transactions", params={"q": "party snacks"}).json()["items"]] == [grocer["id"]]
    client.patch(f"/api/transactions/{m.json()['id']}", json={"notes": "He paid at the counter"})
    hist = client.get(f"/api/people/{rahul}/history").json()
    assert [h["note"] for h in hist] == ["Rahul's half of the party snacks", "He paid at the counter"]
    edited = client.put(f"/api/transactions/{m.json()['id']}", json={"date": "2026-08-10", "description": "Movie night",
                        "lines": [{"account_id": rahul, "amount": -30000}, {"account_id": ent, "amount": 30000}]})
    assert edited.json()["notes"] == "He paid at the counter"
    assert client.patch(f"/api/transactions/{m.json()['id']}", json={"notes": "  "}).json()["notes"] is None
    client.patch(f"/api/transactions/{m.json()['id']}", json={"notes": "He paid at the counter"})
    # Export the ledger as Excel and CSV
    r = client.get(f"/api/people/{rahul}/export")
    assert r.status_code == 200 and "Rahul ledger" in r.headers["content-disposition"]
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    assert ws["A1"].value == "Rahul · ledger" and ws["A2"].value == "Rahul owes you ₹55.00"
    table = [row for row in ws.iter_rows(min_row=6, values_only=True)]
    assert [row[5] for row in table] == [355.0, -300.0] and [row[6] for row in table] == [355.0, 55.0]
    assert [row[7] for row in table] == ["Rahul's half of the party snacks", "He paid at the counter"]
    r = client.get(f"/api/people/{rahul}/export", params={"format": "csv"})
    lines = r.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Date,Description") and lines[-1].endswith(",-300.00,55.00,He paid at the counter")
    assert client.get(f"/api/people/{eat}/export").status_code == 404
    # The rule created from the split exists
    rules = client.get("/api/rules").json()
    assert any(r["action"]["type"] == "split" and r["conditions"][0]["value"] == "Grocer" for r in rules)


def test_person_alias_moves_past_upi_rows(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    rows = [(date(2026, 8, 1), " WDL TFR   UPI/DR/100000000001/MOHAMMED/BARB/ameenabc/Paym", -10000),
            (date(2026, 8, 2), " WDL TFR   UPI/DR/100000000002/MOHAMMED/SBIN/jafarxyz/Paym", -20000)]
    run_import(client, sbi_like(rows, OPENING), sbi)
    # Same truncated name but different UPI IDs: two payees, so rules can tell them apart
    items = {t["upi"]: t for t in client.get("/api/transactions").json()["items"]}
    assert items["ameenabc"]["payee_id"] != items["jafarxyz"]["payee_id"]
    assert {items["ameenabc"]["payee"], items["jafarxyz"]["payee"]} == {"Mohammed", "Mohammed (jafarxyz)"}
    ameen = client.post("/api/people", json={"name": "Ameen"}).json()["id"]
    assert client.post(f"/api/people/{ameen}/aliases", json={"text": "ameenabc"}).status_code == 200
    items = {t["upi"]: t for t in client.get("/api/transactions").json()["items"]}
    assert items["ameenabc"]["lines"][1]["account_id"] == ameen  # went to Ameen automatically
    assert items["jafarxyz"]["status"] == "uncategorized"  # the other Mohammed is untouched
    assert next(p for p in client.get("/api/people").json() if p["id"] == ameen)["balance"] == 10000


def test_review_groups_bulk_and_rules(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    groups = client.get("/api/review/groups").json()
    tea = next(g for g in groups if g["payee"] == "Tea Stal")
    assert tea["count"] == 2
    eat = acct_id(client, "Expenses › Food › Eating out")
    r = client.post("/api/transactions/categorize", json={"ids": tea["ids"], "account_id": eat, "remember": True}).json()
    assert r == {"updated": 2, "skipped": 0, "rules_created": 1}
    # Rule tester sees both
    t = client.post("/api/rules/test", json={"match": "all", "conditions": [{"field": "payee", "op": "equals", "value": "Tea Stal"}]}).json()
    assert t["count"] == 2
    # Salary rule, then re-apply
    sal = acct_id(client, "Income › Salary")
    client.post("/api/rules", json={"name": "Salary", "match": "all", "conditions": [
        {"field": "description", "op": "contains", "value": "EMPLOYER"}, {"field": "direction", "op": "equals", "value": "in"}],
        "action": {"type": "category", "account_id": sal}})
    client.post("/api/rules/apply")
    dash = client.get("/api/dashboard", params={"month": "2026-08"}).json()
    assert dash["income"] == 5000000 + 1200


def test_tick_all_matching_and_categorize_at_once(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    eat = acct_id(client, "Expenses › Food › Eating out")
    # every match's id, past the first page, for "tick all that match"
    page = client.get("/api/transactions", params={"status": "review", "limit": 1}).json()
    every = client.get("/api/transactions", params={"status": "review", "ids_only": True}).json()
    assert every["total"] == page["total"] > 1 and len(every["ids"]) == page["total"]
    # a manual entry among them is left as it is, and said so
    cash = new_account(client, "Assets › Cash & wallets", "Pocket", kind="cash")
    m = client.post("/api/transactions", json={"date": "2026-08-03", "description": "Snack",
                                                "lines": [{"account_id": cash, "amount": -500}, {"account_id": eat, "amount": 500}]}).json()
    pre = client.post("/api/transactions/categorize/preview", json={"ids": every["ids"] + [m["id"]]}).json()
    assert pre == {"count": page["total"] + 1, "left_alone": 1, "splits": 0}
    r = client.post("/api/transactions/categorize", json={"ids": every["ids"] + [m["id"]], "account_id": eat}).json()
    assert r == {"updated": page["total"], "skipped": 1, "rules_created": 0}
    assert client.get("/api/transactions", params={"status": "review", "ids_only": True}).json() == {"total": 0, "ids": []}


def test_custom_format_via_wizard(client):
    fed = new_account(client, "Assets › Bank accounts", "Federal")
    up = upload(client, generic_csv(), name="fed.csv").json()
    assert up["file_kind"] == "csv" and up["detections"] == []
    sug = client.get(f"/api/imports/{up['batch_id']}/suggest").json()
    assert sug["header_row"] == 4
    assert sug["columns"]["date"] == "Txn Date" and sug["columns"]["amount"] == "Amount" and sug["columns"]["drcr"] == "Dr/Cr"
    assert sug["amount_style"] == "amount_drcr_column" and sug["date_format"] == "%d-%m-%Y"
    spec = {"header": sug["header"], "columns": sug["columns"], "amount_style": sug["amount_style"],
            "date_formats": [sug["date_format"]], "stop_at": ["End of statement"], "dedupe": ["date", "amount", "balance"]}
    test = client.post("/api/formats/test", json={"batch_id": up["batch_id"], "spec": spec}).json()
    assert test["ok"] and test["rows_found"] == 3
    f = client.post("/api/formats", json={"name": "Federal savings (mine)", "spec": spec}).json()
    p = client.post(f"/api/imports/{up['batch_id']}/preview", json={"account_id": fed, "format_id": f["id"]}).json()
    assert {c["key"]: c["status"] for c in p["checks"]}["row_balance"] == "pass"
    assert client.post(f"/api/imports/{up['batch_id']}/commit").json()["imported"] == 3
    # Next upload of the same layout is detected automatically
    again = upload(client, generic_csv(), name="fed2.csv").json()
    assert again["detections"][0]["format_id"] == f["id"] and again["already_imported"]


def test_builtin_format_is_read_only_but_can_be_copied(client):
    fmts = client.get("/api/formats").json()
    sbi = next(f for f in fmts if f["key"] == "sbi_savings_email_xlsx")
    assert client.put(f"/api/formats/{sbi['id']}", json={"name": "x", "spec": sbi["spec"]}).status_code == 400
    copy = client.post(f"/api/formats/{sbi['id']}/duplicate").json()
    assert not copy["builtin"] and copy["name"].endswith("(my copy)")


def test_accounts_tree_rules(client):
    roots = client.get("/api/accounts").json()
    assert [r["name"] for r in roots] == ["Assets", "Liabilities", "Income", "Expenses", "Equity"]
    assert client.patch(f"/api/accounts/{roots[0]['id']}", json={"name": "Stuff"}).status_code == 400
    g = client.post("/api/accounts", json={"name": "Kids", "parent_id": acct_id(client, "Expenses"), "is_group": True}).json()["id"]
    leaf = client.post("/api/accounts", json={"name": "School fees", "parent_id": g}).json()["id"]
    assert client.post("/api/accounts", json={"name": "Nope", "parent_id": leaf}).status_code == 400  # leaf is not a group
    assert client.patch(f"/api/accounts/{leaf}", json={"parent_id": acct_id(client, "Income")}).status_code == 400
    assert client.delete(f"/api/accounts/{g}").status_code == 409  # not empty
    assert client.delete(f"/api/accounts/{leaf}").status_code == 200


def test_dashboard_defaults_to_latest_month_with_data(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    run_import(client, sbi_like(SEP, OPENING), sbi)
    d = client.get("/api/dashboard").json()
    assert d["month"] == "2026-09"  # not the (empty) current month
    assert client.get("/api/dashboard?month=2026-08").json()["month"] == "2026-08"


def test_saved_statement_password_per_account(client):
    from sqlalchemy import select

    from kanak import db
    from kanak.models import Account

    sbi = new_account(client, "Assets › Bank accounts", "SBI Savings")
    other = new_account(client, "Assets › Bank accounts", "Other Bank")
    aug = sbi_like(AUG, OPENING, password="pw123")

    def up(acc, **form):
        files = {"file": ("Email_Statement.xlsx", aug, "application/octet-stream")}
        return client.post("/api/imports", files=files, data={"account_id": str(acc), **form})

    # typed but not remembered: nothing saved
    r = up(sbi, password="pw123")
    assert r.status_code == 200 and r.json()["password_saved"] is False
    assert up(sbi).json()["code"] == "password_required"

    # remembered: the next upload needs no password, and it is stored encrypted
    r = up(sbi, password="pw123", remember="true")
    assert r.json()["password_protected"] and r.json()["password_saved"]
    r = up(sbi)
    assert r.status_code == 200 and r.json()["used_saved_password"] is True
    with db.SessionLocal() as s:
        stored = s.scalar(select(Account.file_password).where(Account.id == sbi))
    assert stored and "pw123" not in stored
    flat = {a["id"]: a for a in client.get("/api/accounts/flat").json()}
    assert flat[sbi]["has_file_password"] and not flat[other]["has_file_password"]

    # saved only for that account
    assert up(other).json()["code"] == "password_required"

    # bank changed the password: say so, and a newly typed one replaces it
    changed = sbi_like(AUG, OPENING, password="new456")
    files = {"file": ("Email_Statement.xlsx", changed, "application/octet-stream")}
    r = client.post("/api/imports", files=files, data={"account_id": str(sbi)})
    assert r.status_code == 422 and r.json()["code"] == "saved_password_wrong"
    files = {"file": ("Email_Statement.xlsx", changed, "application/octet-stream")}
    r = client.post("/api/imports", files=files, data={"account_id": str(sbi), "password": "new456", "remember": "true"})
    assert r.status_code == 200
    files = {"file": ("Email_Statement.xlsx", changed, "application/octet-stream")}
    assert client.post("/api/imports", files=files, data={"account_id": str(sbi)}).json()["used_saved_password"]

    # forget
    assert client.patch(f"/api/accounts/{sbi}", json={"forget_file_password": True}).status_code == 200
    assert up(sbi).json()["code"] == "password_required"


def test_old_database_gets_new_columns(tmp_path):
    from sqlalchemy import inspect, text

    from kanak import db

    eng = db.make_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE accounts (id INTEGER PRIMARY KEY, name VARCHAR(120))"))
        c.execute(text("INSERT INTO accounts (id, name) VALUES (1, 'kept')"))
    db.add_missing_columns(eng)
    db.add_missing_columns(eng)  # safe to run twice
    assert "file_password" in {c["name"] for c in inspect(eng).get_columns("accounts")}
    with eng.connect() as c:
        assert c.execute(text("SELECT name FROM accounts")).scalar() == "kept"
    eng.dispose()


SAME_NAME = [
    (date(2026, 8, 1), " WDL TFR   UPI/DR/100000000011/MUHAMMED/KSBK/muhammedfi/Paid", -3200),
    (date(2026, 8, 2), " DEP TFR   UPI/CR/100000000012/Muhammed/NESF/bilaal8@sl/UPI", 35500),
    (date(2026, 8, 3), " DEP TFR   UPI/CR/100000000013/Muhammed/NESF/bilaal8@sl/UPI", 30000),
    (date(2026, 8, 4), " WDL TFR   UPI/DR/100000000014/MUHAMMED/SIBL/muhammedni/hyqe", -584700),
]


def test_same_short_name_different_upi_are_different_payees(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(SAME_NAME, OPENING), sbi)
    items = client.get("/api/transactions").json()["items"]
    by_upi = {}
    for t in items:
        by_upi.setdefault(t["upi"], set()).add(t["payee"])
    assert all(len(v) == 1 for v in by_upi.values())          # one payee per UPI ID...
    assert len({next(iter(v)) for v in by_upi.values()}) == 3  # ...and three different payees
    assert by_upi["bilaal8@sl"] == {"Muhammed (bilaal8@sl)"} or by_upi["bilaal8@sl"] == {"Muhammed"}

    # a rule made from one of them only catches that person
    nisham = next(t for t in items if t["upi"] == "muhammedni")
    misc = acct_id(client, "Expenses › Misc")
    r = client.put(f"/api/transactions/{nisham['id']}/lines",
                   json={"lines": [{"account_id": misc, "amount": 584700}], "create_rule": True})
    assert r.status_code == 200
    client.post("/api/rules/apply")
    after = {t["upi"]: t for t in client.get("/api/transactions").json()["items"]}
    assert after["muhammedfi"]["status"] == "uncategorized"

    # renaming the payee keeps its rule working
    pid = nisham["payee_id"]
    assert client.patch(f"/api/payees/{pid}", json={"name": "Muhammed Nisham"}).status_code == 200
    rule = next(x for x in client.get("/api/rules").json() if x["conditions"][0].get("value") == "Muhammed Nisham")
    assert rule["name"] == "Muhammed Nisham"
    run_import(client, sbi_like([(date(2026, 8, 9), " WDL TFR   UPI/DR/100000000015/MUHAMMED/SIBL/muhammedni/hyqe", -1000)],
                                OPENING - 3200 + 35500 + 30000 - 584700), sbi)
    new_row = next(t for t in client.get("/api/transactions").json()["items"] if t["date"] == "2026-08-09")
    assert new_row["payee"] == "Muhammed Nisham" and new_row["rule"] == "Muhammed Nisham"


def test_split_payee_merged_by_an_older_version(client):
    from sqlalchemy import select, update

    from kanak import db
    from kanak.models import Payee, PayeeAlias, Transaction

    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(SAME_NAME, OPENING), sbi)
    with db.SessionLocal() as s:  # recreate what older versions did: everyone under one "Muhammed"
        first = s.scalars(select(Payee).order_by(Payee.id)).first()
        s.execute(update(Transaction).where(Transaction.upi.is_not(None)).values(payee_id=first.id))
        s.execute(update(PayeeAlias).values(payee_id=first.id))
        for p in s.scalars(select(Payee).where(Payee.id != first.id)):
            s.delete(p)
        s.commit()
        pid = first.id
    payee = client.get(f"/api/payees/{pid}").json()
    assert payee["upi_count"] == 3 and payee["count"] == 4
    r = client.post(f"/api/payees/{pid}/split").json()
    assert len(r["created"]) == 2
    items = client.get("/api/transactions").json()["items"]
    assert len({t["payee_id"] for t in items}) == 3
    assert {t["payee_id"] for t in items if t["upi"] == "bilaal8@sl"} == {pid}  # biggest group keeps the payee
    assert client.post(f"/api/payees/{pid}/split").json()["created"] == []      # nothing left to split
    # new imports for those UPI IDs go to the split payees
    nisham_pid = next(t["payee_id"] for t in items if t["upi"] == "muhammedni")
    run_import(client, sbi_like([(date(2026, 8, 9), " WDL TFR   UPI/DR/100000000016/MUHAMMED/SIBL/muhammedni/hyqe", -1000)],
                                OPENING - 3200 + 35500 + 30000 - 584700), sbi)
    new_row = next(t for t in client.get("/api/transactions").json()["items"] if t["date"] == "2026-08-09")
    assert new_row["payee_id"] == nisham_pid


def test_rename_payee_to_existing_name_is_refused(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(SAME_NAME, OPENING), sbi)
    ids = sorted({t["payee_id"] for t in client.get("/api/transactions").json()["items"]})
    taken = client.get(f"/api/payees/{ids[0]}").json()["name"]
    r = client.patch(f"/api/payees/{ids[1]}", json={"name": taken})
    assert r.status_code == 400 and "Merge" in r.json()["detail"]


def test_old_alias_table_is_backfilled(tmp_path):
    from sqlalchemy import text

    from kanak import db

    eng = db.make_engine(f"sqlite:///{(tmp_path / 'old2.db').as_posix()}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE payees (id INTEGER PRIMARY KEY, name TEXT, account_id INTEGER)"))
        c.execute(text("CREATE TABLE transactions (id INTEGER PRIMARY KEY, upi TEXT)"))
        c.execute(text("CREATE TABLE payee_aliases (id INTEGER PRIMARY KEY, payee_id INTEGER, key TEXT)"))
        c.execute(text("INSERT INTO payees VALUES (1, 'Muhammed', NULL), (2, 'Rahul', 7)"))
        c.execute(text("INSERT INTO transactions VALUES (1, 'muhammedfi'), (2, NULL)"))
        c.execute(text("INSERT INTO payee_aliases VALUES (1, 1, 'MUHAMMED'), (2, 1, 'MUHAMMEDFI'), (3, 2, 'RAHUL K')"))
    db.add_missing_columns(eng)
    with eng.connect() as c:
        rows = {r[0]: (r[1], bool(r[2])) for r in c.execute(text("SELECT key, kind, manual FROM payee_aliases"))}
    assert rows == {"MUHAMMED": ("name", False), "MUHAMMEDFI": ("upi", False), "RAHUL K": ("name", True)}
    eng.dispose()


def test_recent_people_follow_when_you_assigned_not_the_txn_date(client):
    """Categorizing an old statement today makes those people the most recent."""
    import time
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    run_import(client, sbi_like(AUG, OPENING), sbi)
    newer = client.post("/api/people", json={"name": "Newer"}).json()["id"]
    older = client.post("/api/people", json={"name": "Older"}).json()["id"]
    rows = sorted(client.get("/api/transactions", params={"account_id": sbi}).json()["items"], key=lambda t: t["date"])
    late, early = rows[-1], rows[0]
    assert late["date"] > early["date"]
    client.post("/api/transactions/categorize", json={"ids": [late["id"]], "account_id": newer})
    time.sleep(0.01)
    client.post("/api/transactions/categorize", json={"ids": [early["id"]], "account_id": older})
    flat = {a["id"]: a for a in client.get("/api/accounts/flat").json()}
    assert flat[older]["last_used"] > flat[newer]["last_used"]  # picked last, though its transaction is older



def test_search_finds_an_amount_whichever_way_it_was_typed(client):
    """₹43 finds an entry of −₹43, typing the minus or ₹ sign is fine, and manual entries (no
    statement amount) are found by any of their lines."""
    cash = acct_id(client, "Assets › Cash & wallets › Cash in hand")
    pal = new_account(client, "Assets › People", "Pal", kind="person")
    food = acct_id(client, "Expenses › Food › Eating out")
    client.post("/api/transactions", json={"date": "2026-08-10", "description": "Gave cash", "lines": [
        {"account_id": cash, "amount": -4300}, {"account_id": pal, "amount": 4300}]})
    client.post("/api/transactions", json={"date": "2026-08-11", "description": "Lunch split", "lines": [
        {"account_id": cash, "amount": -9000}, {"account_id": food, "amount": 3000}, {"account_id": pal, "amount": 6000}]})
    found = lambda q: [t["description"] for t in client.get("/api/transactions", params={"q": q}).json()["items"]]  # noqa: E731
    for q in ("43", "-43", "₹43.00", "43.00"):
        assert found(q) == ["Gave cash"], q
    assert found("30") == ["Lunch split"]  # a share of a split
    assert found("90") == ["Lunch split"]


def test_filters_by_date_range_several_accounts_direction_and_amount(client):
    """From/to dates, more than one account (a group means everything in it), money in or out and amount
    limits, all from the chosen accounts' side, with totals of what came in and went out."""
    cash = acct_id(client, "Assets › Cash & wallets › Cash in hand")
    pal = new_account(client, "Assets › People", "Pal", kind="person")
    kit = new_account(client, "Assets › People", "Kit", kind="person")
    food = acct_id(client, "Expenses › Food › Eating out")
    add = lambda d, desc, lines: client.post("/api/transactions", json={"date": d, "description": desc, "lines": lines})  # noqa: E731
    add("2026-08-01", "Gave Pal", [{"account_id": cash, "amount": -4300}, {"account_id": pal, "amount": 4300}])
    add("2026-08-15", "Kit paid back", [{"account_id": cash, "amount": 1200}, {"account_id": kit, "amount": -1200}])
    add("2026-09-02", "Lunch", [{"account_id": cash, "amount": -700}, {"account_id": food, "amount": 700}])
    people = next(a["id"] for a in client.get("/api/accounts/flat").json() if a["path"] == "Assets › People")

    def get(**p):
        r = client.get("/api/transactions", params=p).json()
        return sorted(t["description"] for t in r["items"]), r["money_in"], r["money_out"]

    assert get(date_from="2026-08-10", date_to="2026-09-30")[0] == ["Kit paid back", "Lunch"]
    assert get(accounts=f"{pal},{kit}")[0] == ["Gave Pal", "Kit paid back"]
    assert get(accounts=str(people)) == (["Gave Pal", "Kit paid back"], 4300, -1200)  # the group includes Pal and Kit
    assert get(accounts=str(cash), direction="out") == (["Gave Pal", "Lunch"], 0, -5000)
    assert get(direction="in")[0] == ["Kit paid back"]  # manual entries: the cash side
    assert get(min_amount=10, max_amount=20)[0] == ["Kit paid back"]
    assert get(accounts=f"{cash},{pal}", min_amount=40)[0] == []  # Gave Pal nets to zero between the two
    # leaving accounts out: everything except what touches them (a group leaves out all of it)
    assert get(exclude_accounts=str(pal))[0] == ["Kit paid back", "Lunch"]
    assert get(exclude_accounts=str(people)) == (["Lunch"], 0, -700)
    assert get(accounts=str(cash), exclude_accounts=str(food))[0] == ["Gave Pal", "Kit paid back"]


def test_sort_by_each_column(client):
    """Each column sorts on what the list shows in it, either way round, and ties stay newest first."""
    cash = acct_id(client, "Assets › Cash & wallets › Cash in hand")
    zeta = new_account(client, "Assets › Cash & wallets", "Zeta wallet", kind="cash")
    abe = new_account(client, "Assets › People", "Abe", kind="person")
    food = acct_id(client, "Expenses › Food › Eating out")
    add = lambda d, desc, lines: client.post("/api/transactions", json={"date": d, "description": desc, "lines": lines})  # noqa: E731
    add("2026-08-01", "bread", [{"account_id": zeta, "amount": -300}, {"account_id": food, "amount": 300}])
    add("2026-08-15", "Apples", [{"account_id": cash, "amount": -4300}, {"account_id": abe, "amount": 4300}])
    add("2026-09-02", "Cake", [{"account_id": cash, "amount": 1200}, {"account_id": abe, "amount": -1200}])

    def order(**p):
        return [t["description"] for t in client.get("/api/transactions", params=p).json()["items"]]

    assert order() == ["Cake", "Apples", "bread"]
    assert order(sort="date", order="asc") == ["bread", "Apples", "Cake"]
    assert order(sort="payee") == ["Apples", "bread", "Cake"]  # A to Z, whatever the case
    assert order(sort="payee", order="desc") == ["Cake", "bread", "Apples"]
    assert order(sort="amount") == ["Cake", "bread", "Apples"]  # most money in first
    assert order(sort="amount", order="asc") == ["Apples", "bread", "Cake"]
    assert order(sort="account") == ["Cake", "Apples", "bread"]  # by the path shown: Cash & wallets › Cash in hand (newest first), then … › Zeta wallet
    assert order(sort="category") == ["bread", "Cake", "Apples"]  # Food › Eating out, then People › Abe (by the path shown, not just "Abe")
    # from Abe's side the "category" is the cash account, and the amounts flip
    assert order(accounts=str(abe), sort="amount") == ["Apples", "Cake"]
    assert client.get("/api/transactions", params={"sort": "colour"}).status_code == 422
