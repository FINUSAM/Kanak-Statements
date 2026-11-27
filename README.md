# Kanak

Upload bank, card and wallet statements (CSV / XLS / XLSX). Kanak turns each one into a double-entry ledger in ₹. You sort the transactions into your own accounts and groups, and you track money with people. Plain rules only, no AI.

## Run it locally

Backend (Python 3.12+):

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn kanak.main:app --port 8000
```

Frontend (Node 18+):

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The dev server forwards `/api` to the backend on port 8000.

- The data lives in `backend/kanak.db`, a SQLite file. Set `KANAK_DB_URL` to use a different database, for example `sqlite:///C:/temp/test.db`.
- Statement passwords are only used to open a file during upload. They are never saved.

## Tests

```powershell
cd backend
.\.venv\Scripts\python -m pytest -q tests
```

The tests build their own fake statements in `tests/fakes.py`. No real statements belong in this repo. `samples/`, `*.xlsx`, `*.csv` and `*.pdf` are git-ignored.

## How importing works

1. **Read.** The file type is detected from its contents: xlsx, xls, CSV/HTML, or a password-protected Office file.
2. **Detect.** Each saved *bank format* is scored against the file. A format finds its header row by the column names, so info rows above the header are skipped.
3. **Map.** If no format fits, the wizard guesses the header row, columns, date format and amount style. You adjust them and see the parsed rows live, then save it as a new format.
4. **Check.**
   - Running balance, row by row.
   - The statement's own summary totals, where the bank provides them.
   - Continuity with the last import.
   - Account number.
   - Rows already imported from overlapping statements are skipped.
5. **Categorize.**
   - Payee templates pull a clean payee name out of the bank text.
   - Aliases map raw names and UPI IDs to one payee.
   - Rules run first match wins, then the payee's default account applies. Anything left goes to *To review*.
   - Your manual choices are never overwritten.
6. **Undo.** Any import can be undone in full.

Built-in formats: SBI savings (e-mail XLSX statement) and slice savings (XLSX). To support a new bank, upload one of its statements and map it once.
