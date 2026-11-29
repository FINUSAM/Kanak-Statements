# Agent guide: add a built-in statement format from a sample

You are adding support for a new bank, card or wallet statement to Kanak. You'll be given a sample file. The deliverable is a **built-in format**: a JSON recipe in `backend/kanak/formats/builtin/`, plus a synthetic test that proves it works. The human guide is [`docs/formats.md`](../formats.md). It has the full field reference, so read it once before you start.

## Hard rules: privacy first

The sample is the user's real financial data: names, account and card numbers, UPI IDs, and every payment.

1. **Never copy the sample into the repo** or anywhere under it. Samples live outside it, for example `D:\PersonalProjects\Kanak\samples\`. `*.pdf`, `*.xlsx`, `*.xls` and `*.csv` are git-ignored as a safety net. Don't rely on that, and never `git add -f` them.
2. **Never put real data in code, tests, docs, JSON specs or commit messages.** That includes real names, merchants the user paid, amounts, account or card digits, UPI IDs and reference numbers. Tests use made-up values: `Test Person`, `Tea stall`, `00000001234`, `4321`.
3. `detect.text_any` should be **bank** text, such as the bank's name or its IFSC prefix (`SBIN0`, `NESF0`), never the customer's details.
4. When you report back, describe structure and totals ("24 rows, money out matches the statement's ₹12,345.00 total"). Don't quote rows. The user can see their own file.
5. **Passwords:** if the file is protected, ask the user for an unlocked copy or the password.
   - Pass a password only through an environment variable (`--password-env`).
   - Never write it to a file, a test, a memory or a commit.
   - Don't repeat it back.
6. Don't commit or push unless the user asks.

## Tools

Run these from `backend/` with the venv's Python. On Windows that's `.\.venv\Scripts\python`. In Git Bash, set `PYTHONIOENCODING=utf-8` so ₹ prints.

```bash
python -m kanak.lab dump   <file> [--limit 120] [--from N] [--text] [--password-env VAR]
python -m kanak.lab detect <file>              # scores every built-in format against the file
python -m kanak.lab try    <file> <spec.json>  # parse + the same checks the import preview runs
python -m pytest -q tests                      # must stay green
```

- `dump` shows the file the way the engine sees it: rows of cells. For a PDF, every cell gets its `[x0-x1]` position, and `--text` adds each line as lines-mode regexes see it (cells joined by two spaces).
- `try` prints the row count, money in and out, meta, summary, opening and closing balance, and every check with pass, fail, warn or skip. Everything stays local.

Keep work-in-progress specs **outside the repo** while iterating, or in the builtin folder if you'll commit them. They contain no personal data if you follow rule 2.

## Workflow

### 1. Look at the file

- `python -m kanak.lab dump <file> --limit 80`. For a PDF, add `--text` and page through with `--from`.
- Identify:
  - the info rows above the transactions (account number, period)
  - the header row, if any
  - how amounts are signed
  - whether there's a running balance
  - the summary or totals block, and its labels
  - what follows the table (where to stop)
  - noise lines (page footers, avatars, repeated headers)
- `python -m kanak.lab detect <file>`. If an existing format already scores 100 and parses it correctly, stop and tell the user. If a format for the same bank exists but is wrong, the fix is a **new version** of it (step 6).

### 2. Choose the layout

| File | Spec style |
|---|---|
| XLSX / XLS / CSV / HTML-as-XLS | table: `header` + `columns` |
| PDF with a header row and columns | table, the same spec. The engine lines PDF text up under the header columns, joins wrapped descriptions and drops repeated headers (`engine.pdf_table`). |
| PDF where each transaction is a block of lines, not a row | lines mode: `"pdf": {"mode": "lines", ...}` (`engine.parse_lines`) |

Start from the closest built-in:

- `sbi_savings_email_xlsx.json`: table, wrapped descriptions, a summary block, a type-code split.
- `slice_savings_xlsx.json`: table, label/value meta.
- `slice_credit_card_pdf.json`: lines mode, sections, a pairs summary, year-less dates, an avatar `ignore`.
- `kotak_savings_csv.json`: CSV, one amount plus a Dr/Cr column, two columns with the same name (`#1`).
- `axis_credit_card_pdf.json`: table PDF, password-protected, a Debit/Credit column, a summary with each value below its label (`"style": "below"`, meta `{"below": ...}`), `stop_at` before a second table.

### 3. Write the spec

Required top-level fields for a built-in:

- `key`: lowercase, `<bank>_<product>_<filetype>`, for example `axis_credit_card_pdf`. It must be stable.
- `version`: start at 1.
- `name`: `"<Bank> · <Product>"`, plus `" (PDF)"` when the same product also has an Excel format.
- `bank`
- `account_kind`: `bank`, `credit_card`, `wallet` or `loan`.
- `notes`: one or two sentences on the layout and its quirks. No personal data.
- `detect.text_any`
- the parsing fields

Points that are easy to get wrong:

- **Signs.** Positive means money **into this account**.
  - Savings: a withdrawal is negative.
  - Credit card: a purchase or fee is negative, and a payment or refund is positive.
  - Use `invert_sign` if the file shows purchases as positive numbers.
  - With `amount_drcr_suffix`, an amount without a suffix counts as money in.
- **Header names** must match after lower-casing and collapsing whitespace. List every column in `header`, including ignored ones, so detection is specific. Every `columns` value must be in `header`. When two columns share a name, list it once in `header` and add `#1`/`#2` in `columns` (see `kotak_savings_csv.json`).
- **Dates**: `date_formats` are `strptime` patterns tried in order. `'` and `’` are treated the same. A trailing time is dropped. For a period or due date with no year (`13 OCT - 12 NOV`, `Due on 28 Nov`), the year comes from the transactions.
- **Meta**: `account_number` gives `account_last4`, which is checked against the account. `period` gives `period_from`/`period_to`. `due_date` is for cards. Use `{"pattern": "...(?P<value>...)..."}` when there's no label, for example a masked card number line, and `{"below": "Label"}` when the value is printed under the label.
- **Summary**: prefer what the statement itself prints. For cards, use `"style": "pairs"` (value beside the label) or `"style": "below"` (value under it) with:
  - `debits`: purchases + interest + fees, as a list of labels
  - `credits`: payments + refunds
  - `due`: total amount due
  - `previous_due`, if printed
  - `min_due`

  With `due` and no running balance, the importer derives the opening balance as closing − sum(rows). Continuity (`importer._statement_continuity`) finds the committed statements just before and after this one by period:
  - if the summary prints where the statement starts (`previous_due` or `opening`), it checks this opening against the previous closing, and this closing against the next opening;
  - otherwise (each statement bills only its own cycle, like slice), it checks that the printed `period`s join up, so `meta.period` matters.

  Either way a missing month is caught, and an older month can be imported later.
- **dedupe**: `["ref"]` only if every row has a unique ref. Otherwise use `["date", "amount", "balance"]` when there's a running balance, or `["date", "amount", "description"]` when there isn't. The same key within one file is counted, so two identical rows survive.
- **stop_at**: always set it when text after the table could look like rows (rewards tables, GST, glossary).
- **Lines mode**:
  - One regex per line in `record`.
  - Named groups `date`, `amount` and `description` are required.
  - Put noise in `ignore` (it's skipped between a record's lines too).
  - Put the money direction in `sections` / `credit_if` / `default_sign`.
  - Anchor patterns with `^…$`, so summary lines like `Spends  ₹12,345.00` can't be taken as transactions.
  - Rows are sorted by date at the end.

### 4. Iterate until the real file is right

`python -m kanak.lab try <file> <spec.json> --rows 20 --skipped 20` and check:

- [ ] `detect score: 100`.
- [ ] `rows` equals the number of transactions in the file. Count them in the dump, or use the statement's own count if it prints one.
- [ ] Money in and money out equal the statement's totals. The **Statement total** check is `pass`. If the statement has no totals, say so in `notes`.
- [ ] **Row-by-row balance** is `pass` when the file has a balance column.
- [ ] The first and last rows have the right dates, signs and descriptions. Descriptions are clean (no stray codes or "…").
- [ ] `skipped` lists only non-transactions (footers, headers), never a real row.
- [ ] Meta has `account_last4`, plus `period_from`/`period_to` where the file has them (and `due_date` for cards).
- [ ] Run `detect` on the other samples you have. Your format must **not** score above 0 on other banks' files, and the existing built-ins must not score on yours.

### 5. Add a synthetic fake and a test

In `backend/tests/fakes.py`, add a generator that reproduces the **layout** with made-up data:

- **XLSX**: build it with `openpyxl`, the same way as `sbi_like` and `slice_like`. Copy the info rows' labels and shape, the exact header names, the wrapped cells, the text-vs-number amounts and the summary block.
- **CSV**: plain text, like `generic_csv`.
- **PDF**: use `make_pdf(pages=[[(x, y, text), ...], ...], size=(w, h), password=None)`.
  - Put text at the real file's x positions (from `dump`) and the same line order and spacing.
  - y counts from the bottom of the page.
  - ₹ • … ’ are supported.
  - For a protected sample, pass `password=` to test the password flow.
  - See `slice_card_pdf` and `table_card_pdf`.

Then add a test in `backend/tests/` (see `test_pdf.py::test_slice_card_pdf_is_detected_parsed_and_checked`) that:

- uploads the fake through the API and asserts the new format is the top detection with score 100
- previews it and asserts the row count, the sum of amounts, the signs, a cleaned description, meta (`account_last4`, period) and that `summary` / `row_balance` checks are `pass`
- commits it and re-uploads: every row is a duplicate
- for cards: asserts the dashboard `card` status and that a second statement's `continuity` check passes

Run the whole suite: `python -m pytest -q tests`.

### 6. Versioning and engine changes

- Built-ins are upserted at start-up by **key + version** (`formats.sync_builtin_formats`).
- **Changing parsing behaviour** of an existing built-in: add a new file with the same `key`, `version + 1`. Rename the old file to `<key>_v<N>.json` if both need to stay. Accounts that saved the old version keep working.
- **Wording-only** fixes (`name`, `notes`) can stay on the same version.
- If the engine can't express the layout:
  - extend `backend/kanak/formats/engine.py` in a backwards-compatible way (a new optional field)
  - accept the field in `formats.validate_spec`
  - add a unit test
  - document the field in **both** guides and the engine's module docstring
  - existing built-ins and tests must not change behaviour

### 7. Finish

- Update the "Built-in formats" sentence in `README.md`.
- Rebuild and check if the user runs Docker:
  - back up the volume first with `docker compose cp backend:/data/kanak.db <backup outside the repo>`
  - run `docker compose up -d --build`
  - confirm the user's data is still there
- Report what you verified, using counts and totals only. Report anything you couldn't check, for example no summary in the file, or no second statement to test continuity.

## Where things are

| What | Where |
|---|---|
| File readers (xlsx/xls/csv/html/pdf, passwords) | `backend/kanak/readers.py` |
| Detection, table parsing, PDF alignment, lines mode, meta, summary | `backend/kanak/formats/engine.py` |
| Spec validation, built-in sync | `backend/kanak/formats/__init__.py` |
| Built-in specs | `backend/kanak/formats/builtin/*.json` |
| Checks, preview, commit | `backend/kanak/importer.py` (`_checks`, `statement_balances`) |
| Card status on the dashboard, health | `backend/kanak/reports.py` (`card_status`, `health`) |
| Command-line lab | `backend/kanak/lab.py` |
| Synthetic statements | `backend/tests/fakes.py` |
