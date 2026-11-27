from datetime import date

import pytest

from kanak.formats import engine, load_builtin_specs, validate_spec
from kanak.money import balance_paise, fmt_inr, parse_amount, parse_date
from kanak.readers import PasswordRequired, UnsupportedFile, WrongPassword, read_file

from .fakes import generic_csv, sbi_like, slice_like

SPECS = {s["key"]: s for s in load_builtin_specs()}


@pytest.mark.parametrize("text,expected", [
    ("1,23,456.78", (12345678, None)), ("₹ 500", (50000, None)), ("(120.50)", (-12050, None)),
    ("1,126.12CR", (112612, "C")), ("77,113.49 Dr", (7711349, "D")), ("-", (None, None)), ("", (None, None)),
    (258.45, (25845, None)), (0.04, (4, None)), ("abc", (None, None)), ("Rs. 10", (1000, None)),
])
def test_parse_amount(text, expected):
    assert parse_amount(text) == expected


def test_balance_dr_is_negative():
    assert balance_paise("500.00DR") == -50000


@pytest.mark.parametrize("text,expected", [
    ("16 Aug '26", date(2026, 8, 16)), ("01/08/2026", date(2026, 8, 1)), ("2026-08-01", date(2026, 8, 1)),
    ("05-Sep-2026", date(2026, 9, 5)), ("Date", None), ("********", None),
])
def test_parse_date(text, expected):
    assert parse_date(text) == expected


def test_fmt_inr_indian_grouping():
    assert fmt_inr(12345678) == "₹1,23,456.78"
    assert fmt_inr(-50) == "−₹0.50"


def test_builtin_specs_are_valid():
    for spec in SPECS.values():
        assert validate_spec(spec) == [], spec["key"]


SBI_TXNS = [
    (date(2026, 8, 1), " DEP TFR   NEFT*HDFC0000001*HDFCH0000001*EMPLOYER PVT L   0000000000003 AT 00001 SAMPLE", 7900),
    (date(2026, 8, 3), " WDL TFR   UPI/DR/123456789012/GROCER/SBIN/grocer@ok/Paym   0000000000001 AT 00001 SAMPLE", -71000),
    (date(2026, 8, 5), " ECS/ACH RET CH   Razorpay NACH FA\n IL INSUF BAL", -29500),
    (date(2026, 8, 7), " CEMTEX DEP   ACHCr NACH0000000001\n 00000924 SOME PHARMA", 750),
    (date(2026, 8, 9), " INTEREST CREDIT", 12),
]


def test_encrypted_file_needs_password():
    data = sbi_like(SBI_TXNS, opening=100000, password="secret1")
    with pytest.raises(PasswordRequired):
        read_file(data)
    with pytest.raises(WrongPassword):
        read_file(data, "nope")
    rr = read_file(data, "secret1")
    assert rr.encrypted and rr.kind == "xlsx"


def test_sbi_like_parse():
    rr = read_file(sbi_like(SBI_TXNS, opening=100000))
    score, reasons = engine.detect(rr.sheets, SPECS["sbi_savings_email_xlsx"])
    assert score == 100 and reasons
    assert engine.detect(rr.sheets, SPECS["slice_savings_xlsx"])[0] == 0
    res = engine.parse(rr.sheets, SPECS["sbi_savings_email_xlsx"])
    assert len(res.rows) == 5 and not res.skipped
    r0, r1, r2, r3, r4 = res.rows
    assert r0["type_code"] == "DEP TFR" and r0["description"].startswith("NEFT*HDFC0000001*")
    assert "AT 00001" not in r1["description"]  # branch suffix stripped
    assert r2["description"] == "Razorpay NACH FAIL INSUF BAL"  # wrapped mid-word, re-joined
    assert r3["type_code"] == "CEMTEX DEP"
    assert r4["type_code"] is None and r4["description"] == "INTEREST CREDIT"
    assert r1["amount"] == -71000 and r1["balance"] == 100000 + 7900 - 71000
    assert res.meta["account_last4"] == "1234" and res.meta["period_from"] == "2026-08-01"
    assert res.summary["opening"] == 100000 and res.summary["debit_count"] == 2 and res.summary["credit_count"] == 3


def test_slice_like_parse():
    txns = [(date(2026, 8, 16), "622800161882-monies transfer", "R1", 25845),
            (date(2026, 8, 17), "Interest Cr. for 16-Aug-2026", "R2", 4),
            (date(2026, 9, 1), "UPI-Debit-624462574859-HOTEL X-YESB0YBLUPI-q1@ybl", "R3", -24000)]
    rr = read_file(slice_like(txns))
    res = engine.parse(rr.sheets, SPECS["slice_savings_xlsx"])
    assert [r["amount"] for r in res.rows] == [25845, 4, -24000]
    assert res.rows[-1]["balance"] == 25845 + 4 - 24000
    assert res.rows[0]["date"] == "2026-08-16" and res.rows[0]["ref"] == "R1"
    assert res.meta["account_last4"] == "2222"


def test_csv_reads_and_pdf_is_refused():
    rr = read_file(generic_csv())
    assert rr.kind == "csv" and rr.sheets[0].rows[3][0] == "Txn Date"
    with pytest.raises(UnsupportedFile):
        read_file(b"%PDF-1.7 ...")
