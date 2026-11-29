# Adding a bank or card statement format

A **format** is a small recipe that tells Kanak how to read one bank's statement file: where the table starts, which column holds what, how amounts are signed, and which totals to check. Formats come in two kinds:

- **Built-in** formats ship with the app. They live as JSON files in `backend/kanak/formats/builtin/`.
- **Custom** formats are ones you make in the app. They're saved in your database.

Kanak reads CSV, XLS, XLSX and PDF. Scanned PDFs (pictures of paper) can't be read.

This guide is for doing it yourself. To have an AI agent do it, point the agent at [`docs/agents/import-formats.md`](agents/import-formats.md).

---

## Path 1 – in the app, no code (CSV, XLS, XLSX and table-style PDFs)

1. Go to **Import** and upload the statement. If it's password-protected, type the password. Tick *Remember* to save it for that account.
2. If no format matches, the **Map columns** step opens with Kanak's best guess.
3. Click the row number of the **header row**, the row with the column names. Everything above it is ignored.
4. Under each column, pick what it means: *Date*, *Description*, *Reference no.*, *Debit (money out)*, *Credit (money in)*, *Amount*, *Dr/Cr flag* or *Balance*. Leave the rest as *— ignore —*.
5. Set the remaining options:
   - **Date format**, as written in the file. For example, `DD/MM/YYYY` or `DD Mon 'YY`.
   - **Amount style**: see the table below.
   - **Signs → Flip signs**: tick this for files where spends are shown as positive numbers. Many card files do this.
   - **Stop reading at the row starting with**: text that marks the end of the table, such as `Statement Summary`.
   - **Duplicate check uses**: how Kanak recognises a row it has already imported. Use the reference number if every row has a unique one. Otherwise use date + amount + balance.
6. Watch the **parsed rows** preview. It updates as you change things. Check the dates, the amounts (money out should be negative), and that the row count looks right.
7. Give the format a name under **Save format as** and click **Save format & review**. You'll go straight on to the import preview with its checks.

From then on, a statement from that bank is detected automatically.

**Table-style PDFs** (a grid with a header row, like most bank and card PDFs) use the same steps. Each line of the PDF appears as a row and each separate piece of text as a cell, so the cells may not line up in the preview. That's expected. When the file is read:

- each piece of text goes under the header column it sits beneath
- a description that wraps onto a second line is joined back on
- the header repeated on every page is ignored

**Changing a format later:** open **Bank formats**, pick the format, and click **Edit as JSON**. Built-in formats are read-only, so use **Duplicate & edit** to get your own copy first.

### Amount styles

| Style | The file has… | Example |
|---|---|---|
| Debit / Credit columns | separate *Withdrawal* and *Deposit* columns | `Debit 500.00`, `Credit` empty |
| One signed amount | one column, minus means money out | `-500.00` |
| Amount + Dr/Cr column | an amount column and a separate *Dr/Cr* or *Type* column | `500.00` · `DR` |
| Amount with Dr/Cr suffix | the amount ends in Dr or Cr | `500.00 Dr`, `1,200.00Cr` |

Kanak's rule is that **positive means money into this account** and negative means money out. For a credit card, a purchase is negative (you owe more) and a payment to the card is positive.

---

## Path 2 – PDFs that aren't a table (phone-style statements)

Some statements, like the slice credit card PDF, list each transaction as a little block of lines instead of a table row:

```
Tea stall…                      ₹250      ← merchant + amount
S                                          ← avatar letter (noise)
12 Nov '26 • UPI                           ← date + channel
```

These need a **lines-mode** format, written as JSON. You can't make one in the wizard yet. The easiest way:

1. Copy `backend/kanak/formats/builtin/slice_credit_card_pdf.json` to a new file **outside the repo**, for example `D:\PersonalProjects\Kanak\work\mybank.json`.
2. Look at how Kanak sees your file:

   ```powershell
   cd backend
   .\.venv\Scripts\python -m kanak.lab dump "D:\path\to\statement.pdf" --text --limit 80
   ```

   Each line shows its text pieces with their x positions. The `text:` line is exactly what your patterns must match: the pieces joined by **two spaces**.
3. Edit the `pdf.record` patterns: one regular expression per line of a transaction (see the reference below).
4. Try it, and repeat until the rows and checks look right:

   ```powershell
   .\.venv\Scripts\python -m kanak.lab try "D:\path\to\statement.pdf" "D:\PersonalProjects\Kanak\work\mybank.json"
   ```

5. Then either paste the JSON into the app (**Bank formats → Duplicate & edit** any format, **Edit as JSON**, replace everything, **Save**), or make it built-in (below).

For a password-protected file, give the lab the password through an environment variable, so it isn't saved in your shell history:

```powershell
$env:STMT_PW = "the password"
.\.venv\Scripts\python -m kanak.lab dump "D:\path\to\statement.pdf" --password-env STMT_PW
```

---

## Making a format built-in

Built-in formats ship with Kanak, so every fresh install, including Docker, knows them.

1. Get the JSON: your file from Path 2, or **Bank formats → your custom format → Edit as JSON** and copy it.
2. Add these fields at the top:

   ```json
   "key": "hdfc_savings_xlsx",
   "version": 1,
   "name": "HDFC · Savings",
   "bank": "HDFC Bank",
   "account_kind": "bank",
   "notes": "One sentence on the layout and its quirks.",
   "detect": {"text_any": ["HDFC BANK"]},
   ```

   - `key`: lowercase and unique. Never change it once people use it.
   - `account_kind`: `bank`, `credit_card`, `wallet` or `loan`.
   - `detect.text_any`: text that only appears in this bank's files. It stops your format from matching other banks with similar columns.
3. Save it as `backend/kanak/formats/builtin/<key>.json`.
4. Restart the backend. With Docker, run `docker compose up -d --build`. Built-ins are loaded at start-up.
5. **Changing a built-in later:** raise `version` by one. The old version stays in the database, so accounts that used it still work, and the new one is added next to it.
6. If you're contributing it to the repo, add a test with a **made-up** statement in the same layout. See the agent guide. Never commit a real statement.

---

## Format reference

All fields go in one JSON object.

### Table formats (CSV, XLS, XLSX, table PDFs)

| Field | What it does |
|---|---|
| `header` | List of column names that must **all** appear in one row. That row is the header. Matching ignores upper/lower case and extra spaces. In PDFs, a name may be split over a few pieces of text. |
| `columns` | Maps each field to a header name. The fields are `date` (required), `description`, `ref`, `debit`, `credit`, `amount`, `drcr` and `balance`. When two columns have the same name (Kotak has two *Dr / Cr* columns), add `#1` or `#2` to pick the first or second, for example `"drcr": "Dr / Cr#1"`. |
| `amount_style` | `debit_credit`, `signed`, `amount_drcr_column` or `amount_drcr_suffix` (see the table above). |
| `invert_sign` | `true` flips every amount. Use it when money out is shown as positive. |
| `date_formats` | Python date patterns, tried in order. `%d` = day, `%m` = month number, `%b` = Jan/Feb, `%B` = January, `%y` = 26, `%Y` = 2026. For example, `"%d/%m/%Y"` or `"%d %b '%y"`. |
| `stop_at` | List of texts. Reading stops at the first row with a cell that starts with one of them. |
| `description.join_lines` | `"space"` (default) or `"nospace"`: how a description spread over several lines is joined. Use `nospace` when the bank breaks lines mid-word. |
| `description.type_code` | Regex with `(?P<code>…)` and `(?P<rest>…)` groups. Splits a leading type code such as `WDL TFR` off the description. |
| `description.strip` | List of regexes to remove from descriptions. |
| `meta` | Values read from the top of the file. Each entry is `"field": "Label"` (the value after a colon, in the same cell, or in the next cell). It can also be `"field": {"pattern": "regex with (?P<value>…)"}`, or `"field": {"below": "Label"}` when the value is printed under its label. The fields are `account_number` (its last 4 digits are checked against the account), `period` (two dates; a missing year is taken from the transactions) and `due_date`. |
| `summary` | Totals that the rows are checked against (below). |
| `dedupe` | `["ref"]`, or a combination such as `["date", "amount", "balance"]` or `["date", "amount", "description"]`. |
| `detect.text_any` | Texts, any one of which identifies this bank. Raises the match score from 70 to 100. |

### Summary checks

- **Block style.** A row of labels with the values in the row below:

  ```json
  "summary": {"anchor": "Brought Forward", "fields": {"opening": "Brought Forward", "debits": "Debits", "credits": "Credits", "closing": "Closing Balance", "debit_count": "Dr Count", "credit_count": "Cr Count"}}
  ```

- **Pairs style.** Each label has its value beside it, as most card statements do:

  ```json
  "summary": {"style": "pairs", "fields": {"debits": ["Spends", "Interest", "Fees"], "credits": "Payments & refunds", "due": "Total amount due", "previous_due": "Previous balance", "min_due": "Minimum amount due"}}
  ```

  A list of labels is added up. `due` and `previous_due` are what you owe, and are stored as the card's (negative) closing and opening balance.

- **Below style.** Each value is printed under its label, as on the Axis card statement:

  ```json
  "summary": {"style": "below", "fields": {"previous_due": "Opening Balance", "due": "Total Payment Due", "min_due": "Minimum Payment Due"}}
  ```

  The fields are the same as in pairs style. In a PDF, the value is the text on the next line that sits under the label. In a spreadsheet, it's the cell below.

The import then checks:

- that the money in and money out of the rows equal the statement's totals
- for a card statement, that it fits with the statements already imported before and after it: it opens where the previous one closed and closes where the next one opens. For cards that bill each cycle on its own, with no previous balance (like slice), it checks that the statement periods join up instead. This catches a missing statement, and you can import an older month later.
- that the card or account number matches the account

### Lines-mode PDFs

```json
"pdf": {
  "mode": "lines",
  "record": [
    "^(?P<description>.+?)  (?P<amount>[+-]?₹\\s?[\\d,]+(?:\\.\\d{1,2})?)$",
    "^(?P<date>\\d{1,2} [A-Za-z]{3} '\\d{2})(?:\\s*•\\s*(?P<type_code>.+))?$"
  ],
  "ignore": ["^[A-Za-z0-9]{1,2}$"],
  "sections": [{"match": "^Spends$", "sign": "debit"}, {"match": "^(?i:refunds|repayments)", "sign": "credit"}],
  "credit_if": "•\\s*(?i:refund|repayment)",
  "default_sign": "debit",
  "continuation": null
}
```

| Field | What it does |
|---|---|
| `record` | One regex per line of a transaction, in order. The named groups say what each part is: `date`, `amount` and `description` (needed), and `ref`, `type_code`, `balance` and `drcr` (optional). `records` (a list of such lists) allows several shapes. |
| `ignore` | Lines to skip wherever they appear, including between a transaction's lines. |
| `sections` | A line matching `match` starts a section. Amounts in it are money out (`debit`) or money in (`credit`). |
| `credit_if` / `debit_if` | Regex on the whole transaction text that decides the direction. |
| `default_sign` | Direction when nothing else says. Default `debit`. |
| `continuation` | Lines matching this, straight after a transaction, are added to its description. |

The direction is decided in this order:

1. a Cr/Dr suffix on the amount
2. the `drcr` group
3. `credit_if` / `debit_if`
4. a leading `+`
5. the section
6. `default_sign`

Any minus sign on the amount is ignored. Only a leading `+` or a Cr/Dr suffix counts.

Regex tips:

- Two spaces (`  `) separate pieces of text that were apart on the page.
- `\\d` in JSON means `\d`, a digit.
- `.+?` takes as little as possible.
- `(?i:…)` ignores case inside the brackets.
- `^` and `$` mean the start and end of the line.
- Test patterns with `python -m kanak.lab try`.

---

## When a check fails

- **Row-by-row balance:** usually a wrong amount style, or debit and credit swapped. It can also mean a row was missed: look at *skipped rows*.
- **Statement total:** rows are missing (a page didn't match the pattern, or `stop_at` stopped too early), or the summary fields point at the wrong labels.
- **Continuity:** a statement between this one and an imported one (before or after it) hasn't been imported yet. The check names the missing dates.
- **Account number:** you picked the wrong account for this file.

You can still import when a check fails. Fix the format and re-import instead: undo the import from *Import history*.

## Privacy

Real statements contain your name, account numbers and every payment you've made.

- Keep them **outside** the repo. `D:\PersonalProjects\Kanak\samples` is outside it.
- Never commit them. `*.pdf`, `*.xlsx` and `*.csv` are git-ignored as a safety net.
- Tests use made-up files built by `backend/tests/fakes.py`.
