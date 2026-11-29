"""Kotak savings CSV: detection, the two 'Dr / Cr' columns, cleaned descriptions, payees. Synthetic data."""
from .conftest import new_account
from .fakes import kotak_like

ROWS = [
    ("01-09-2026 09:15:00", "UPI/TEST PERSON/SBIN/111111111111/Payment from", 26300),
    ("02-09-2026 10:00:00", "UPI/TEA STALL/BARB/222222222222/UPI", -1150),
    ("03-09-2026 11:30:00", "UPI/TEST PERSON/SBIN/333333333333/Paid via app(Value Date: 02-09-2026)", -483000),
    ("04-09-2026 12:00:00", "REV-UPI/TEA STALL/222222222222/refund", 1150),
    ("05-09-2026 13:00:00", "UPI/Test Landlord/444444444444/rent", -166500),
    ("30-09-2026 23:00:00", "Int.Pd:0000001234:01-04-2026 to 30-06-2026", 3700),
]
OPENING = 1_000_000


def _upload(client, data):
    r = client.post("/api/imports", files={"file": ("AccountStatement.csv", data, "text/csv")})
    assert r.status_code == 200, r.text
    return r.json()


def test_kotak_csv_is_detected_parsed_and_checked(client):
    acc = new_account(client, "Assets › Bank accounts", "Kotak")
    up = _upload(client, kotak_like(ROWS, OPENING))
    top = up["detections"][0]
    assert top["name"] == "Kotak · Savings (CSV)" and top["score"] == 100
    assert all(d["score"] < 100 for d in up["detections"][1:])

    r = client.post(f"/api/imports/{up['batch_id']}/preview", json={"account_id": acc, "format_id": top["format_id"]})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["rows_found"] == len(ROWS)
    # the sign comes from the amount's own Dr / Cr, not the balance's (which is CR on every row)
    assert [row["amount"] for row in p["rows"]] == [a for _, _, a in ROWS]
    assert p["rows"][0]["date"] == "2026-09-01" and p["rows"][-1]["date"] == "2026-09-30"
    assert p["rows"][2]["description"] == "UPI/TEST PERSON/SBIN/333333333333/Paid via app"  # value date dropped
    assert {row["payee"] for row in p["rows"]} >= {"Test Person", "Tea Stall", "Test Landlord", "Interest"}
    assert p["meta"]["account_last4"] == "1234"
    assert (p["period_from"], p["period_to"]) == ("2026-09-01", "2026-09-30")
    assert p["opening_balance"] == OPENING and p["closing_balance"] == OPENING + sum(a for _, _, a in ROWS)
    c = {x["key"]: x for x in p["checks"]}
    assert c["row_balance"]["status"] == "pass", c["row_balance"]

    assert client.post(f"/api/imports/{up['batch_id']}/commit").json()["imported"] == len(ROWS)
    again = _upload(client, kotak_like(ROWS, OPENING))
    p2 = client.post(f"/api/imports/{again['batch_id']}/preview",
                     json={"account_id": acc, "format_id": top["format_id"]}).json()
    assert p2["rows_new"] == 0 and p2["rows_duplicate"] == len(ROWS)


def test_new_builtin_payee_templates_reach_an_existing_database(client):
    from kanak import db
    from kanak.models import PayeeTemplate
    from kanak.seed import sync_builtin_templates

    with db.SessionLocal() as s:
        t = s.query(PayeeTemplate).filter_by(name="UPI (Kotak style)").one()
        s.delete(t)
        s.commit()
        sync_builtin_templates(s)
        sync_builtin_templates(s)  # twice: no duplicates
        assert s.query(PayeeTemplate).filter_by(name="UPI (Kotak style)").count() == 1
