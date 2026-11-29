"""Transfer suggestions say how sure they are, and why. Synthetic data."""
from datetime import date

from .conftest import new_account
from .fakes import kotak_like, sbi_like
from .test_flow import run_import


def _pairs(client):
    return {abs(x["a"]["amount"]): x for x in client.get("/api/transfers/suggestions").json() if x["kind"] == "pair"}


def test_suggestions_are_likely_check_or_unlikely_with_reasons(client):
    sbi = new_account(client, "Assets › Bank accounts", "SBI")
    kotak = new_account(client, "Assets › Bank accounts", "Kotak")
    run_import(client, sbi_like([
        (date(2026, 8, 10), "UPI/DR/700000000001/TEST FRIEND/SBIN/friend@x/Pay", -12300),
        (date(2026, 8, 11), "UPI/DR/700000000003/TEST PERSON/KKBK/me@x/to kotak", -45600),
        (date(2026, 8, 12), "NEFT DR-ABCD0000001-SOMETHING", -78900),
    ], 1_000_000), sbi)
    run_import(client, kotak_like([
        ("10-08-2026 10:00:00", "UPI/OTHER PERSON/SBIN/700000000002/UPI", 12300),
        ("11-08-2026 10:00:00", "UPI/TEST PERSON/SBIN/700000000004/UPI", 45600),
        ("12-08-2026 10:00:00", "CASH DEPOSIT", 78900),
    ], 50_000, period=("01/08/2026", "31/08/2026")), kotak)
    p = _pairs(client)

    # two different people who happen to send the same amount; "SBIN" (a payer's bank code) is not the account "SBI"
    assert p[12300]["level"] == "unlikely"
    assert any(r.startswith("Different people") for r in p[12300]["against"])
    assert not any("“sbi”" in r for r in p[12300]["reasons"])

    # the account's name in the text and the same person on both sides
    assert p[45600]["level"] == "likely" and p[45600]["against"] == []
    assert any("“kotak”" in r for r in p[45600]["reasons"]) and "Test Person on both sides" in p[45600]["reasons"]

    # nothing but the amount and the date
    assert p[78900]["level"] == "check"
    order = [x["level"] for x in client.get("/api/transfers/suggestions").json()]
    assert order == sorted(order, key=["likely", "check", "unlikely"].index)

    # once you confirm a payee as a transfer, it counts in favour next time
    client.post("/api/transfers/confirm", json={"a_id": p[45600]["a"]["id"], "b_id": p[45600]["b"]["id"]})
    run_import(client, sbi_like([(date(2026, 9, 3), "UPI/DR/700000000005/TEST PERSON/KKBK/me@x/Pay", -32100)],
                                1_000_000, period=("01-09-2026", "30-09-2026")), sbi)
    run_import(client, kotak_like([("03-09-2026 09:00:00", "UPI/SOMEONE ELSE/SBIN/700000000006/UPI", 32100)],
                                  50_000, period=("01/09/2026", "30/09/2026")), kotak)
    nxt = _pairs(client)[32100]
    assert "You confirmed Test Person as a transfer before" in nxt["reasons"] and nxt["level"] == "likely"
