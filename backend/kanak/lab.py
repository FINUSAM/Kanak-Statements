"""Statement lab: look inside a statement and try a format on it, from the command line.

Nothing is saved and nothing leaves your computer. Run from the backend folder:

    python -m kanak.lab dump   <file> [--limit 120] [--from 1]   # rows as Kanak reads them (PDF: with x positions)
    python -m kanak.lab detect <file>                            # which saved/built-in formats match, and how well
    python -m kanak.lab try    <file> <spec.json> [--rows 15]    # parse with a format: rows, totals, checks

For a password-protected file, put the password in an environment variable and pass its NAME:
    $env:STMT_PW = "..."; python -m kanak.lab dump file.pdf --password-env STMT_PW
so the password never lands in your shell history or in a file.

The output contains your real transactions. Read it; don't paste it into the repo, tests or docs.
"""
import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from . import importer
from .db import make_engine
from .formats import engine, load_builtin_specs, validate_spec
from .models import Account
from .money import fmt_inr
from .readers import ReadError, read_file


def _read(args):
    pw = os.environ.get(args.password_env) if args.password_env else None
    if args.password_env and pw is None:
        sys.exit(f"Environment variable {args.password_env} is not set")
    try:
        return read_file(Path(args.file).read_bytes(), pw)
    except ReadError as e:
        sys.exit(f"{e.code}: {e}")


def dump(args):
    rr = _read(args)
    print(f"kind={rr.kind} encrypted={rr.encrypted} sheets={len(rr.sheets)}")
    for sh in rr.sheets:
        print(f"\n=== sheet {sh.name!r}: {len(sh.rows)} rows")
        start = max(args.start, 1) - 1
        for i in range(start, min(len(sh.rows), start + args.limit)):
            row = sh.rows[i]
            if sh.xs is not None:
                cells = "  ".join(f"[{x0:.0f}-{x1:.0f}] {c!r}" for c, (x0, x1) in zip(row, sh.xs[i]))
                print(f"{i + 1:4d} | {cells}")
                if args.text:
                    print(f"     | text: {engine.row_text(row)!r}")
            else:
                print(f"{i + 1:4d} | " + " | ".join("" if c is None else repr(c) for c in row))


def detect(args):
    rr = _read(args)
    specs = load_builtin_specs()
    hits = sorted(((engine.detect(rr.sheets, sp), sp) for sp in specs), key=lambda h: -h[0][0])
    for (score, reasons), sp in hits:
        print(f"{score:3d}  {sp['key']} v{sp['version']}  {sp['name']}" + (f"  · {'; '.join(reasons)}" if reasons else ""))
    print("\n(Only built-in formats are checked here; custom formats live in the app's database.)")


def try_spec(args):
    rr = _read(args)
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    errs = validate_spec(spec)
    if errs:
        sys.exit("Spec errors:\n  " + "\n  ".join(errs))
    score, reasons = engine.detect(rr.sheets, spec)
    print(f"detect score: {score}  {'; '.join(reasons)}")
    try:
        res = engine.parse(rr.sheets, spec)
    except ValueError as e:
        sys.exit(f"parse failed: {e}")
    print(f"rows: {len(res.rows)}  skipped: {len(res.skipped)}  reversed: {res.reversed}  header row: {res.header_row}")
    for w in res.warnings:
        print(f"warning: {w}")
    credits = sum(r["amount"] for r in res.rows if r["amount"] > 0)
    debits = -sum(r["amount"] for r in res.rows if r["amount"] < 0)
    print(f"money in {fmt_inr(credits)}  money out {fmt_inr(debits)}  "
          f"dates {res.rows[0]['date'] if res.rows else '-'} .. {res.rows[-1]['date'] if res.rows else '-'}")
    meta = {k: v for k, v in res.meta.items() if k != "account_number"}
    print(f"meta: {meta}")
    print(f"summary: {res.summary}")

    eng = make_engine("sqlite://")
    from .main import init_db
    Session = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    init_db(eng, Session)
    with Session() as s:
        acc = Account(id=-1, name="lab", root_type="liability" if spec.get("account_kind") == "credit_card" else "asset")
        opening, closing = importer.statement_balances(res)
        print(f"opening {fmt_inr(opening)}  closing {fmt_inr(closing)}")
        for c in importer._checks(s, res, acc, res.rows, opening):
            print(f"check {c['status']:4s}  {c['label']}: {c['detail']}")
    if args.rows:
        print(f"\nfirst {args.rows} rows:")
        for r in res.rows[: args.rows]:
            print(f"  file row {r['row']:4d}  {r['date']}  {fmt_inr(r['amount']):>14}  bal {fmt_inr(r['balance']):>14}  "
                  f"{(r['type_code'] or '')[:10]:10s} {r['description'][:70]!r}")
    if args.skipped and res.skipped:
        print(f"\nskipped (first {args.skipped}):")
        for sk in res.skipped[: args.skipped]:
            print(f"  row {sk['row']}: {sk['reason']} · {' | '.join(sk['cells'])}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m kanak.lab", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in (("dump", dump), ("detect", detect), ("try", try_spec)):
        sp = sub.add_parser(name)
        sp.add_argument("file")
        if name == "try":
            sp.add_argument("spec")
            sp.add_argument("--rows", type=int, default=15, help="print this many parsed rows (0 for none)")
            sp.add_argument("--skipped", type=int, default=10, help="print this many skipped rows")
        if name == "dump":
            sp.add_argument("--limit", type=int, default=120)
            sp.add_argument("--from", dest="start", type=int, default=1, help="first row to print (1-based)")
            sp.add_argument("--text", action="store_true", help="PDF: also print each line as lines-mode regexes see it")
        sp.add_argument("--password-env", help="name of an environment variable holding the file's password")
        sp.set_defaults(fn=fn)
    args = p.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
