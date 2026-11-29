# Kanak

Upload bank, card and wallet statements (CSV / XLS / XLSX / PDF). Kanak turns each one into a double-entry ledger in ₹. You sort the transactions into your own accounts and groups, and you track money with people. Plain rules only, no AI.

## Run it with Docker (easiest)

```powershell
docker compose up -d --build
```

Open http://localhost:8080.

- Your data is kept in the Docker volume `kanak-data`, so it survives restarts and rebuilds.
- `docker compose down` stops the app and keeps your data.
- `docker compose down -v` stops the app and **deletes all your data**.
- After changing the code, run `docker compose up -d --build` again.
- To back up the database:

  ```powershell
  docker compose cp backend:/data/kanak.db .\kanak-backup.db
  docker compose cp backend:/data/kanak.key .\kanak-backup.key
  ```

How it fits together: nginx serves the built frontend on port 8080 and forwards `/api` to the backend container. The backend stores its SQLite database at `/data/kanak.db`.

## Run it for development

Use this when you're changing code and want live reload.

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
- Statement passwords are used to open a file during upload. If you tick *Remember*, the password is saved for that account, encrypted with a key kept in `kanak.key` next to the database (or the `KANAK_SECRET_KEY` setting). Back up the key along with the database, or you'll just be asked for the password again. You can forget a saved password from the account's Edit dialog.

## Tests

```powershell
cd backend
.\.venv\Scripts\python -m pytest -q tests
```

The tests build their own fake statements in `tests/fakes.py`. No real statements belong in this repo. `samples/`, `*.xlsx`, `*.csv` and `*.pdf` are git-ignored.

## How importing works

1. **Read.** The file type is detected from its contents: xlsx, xls, CSV/HTML, PDF, or a password-protected Office file or PDF. A PDF is read as lines of text with their positions. Scanned PDFs can't be read.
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

Built-in formats: SBI savings (e-mail XLSX statement), slice savings (XLSX), slice credit card (PDF), Kotak savings (CSV), Axis credit card (PDF) and SBM ZET credit card (PDF). For card statements, the dashboard shows the amount due, the due date and how much has been paid since.

## Adding a bank or card

- **In the app:** upload a statement and map its columns once. This works for CSV, XLS, XLSX and table-style PDFs. See [docs/formats.md](docs/formats.md), which also covers phone-style PDFs and how to make a format built-in.
- **With an AI agent:** point it at [docs/agents/import-formats.md](docs/agents/import-formats.md). Agents read [AGENTS.md](AGENTS.md) or [CLAUDE.md](CLAUDE.md) automatically.
- **From the command line:** look inside a statement, or test a format on it, without uploading anything:

  ```powershell
  cd backend
  .\.venv\Scripts\python -m kanak.lab dump "D:\path\statement.pdf" --text
  .\.venv\Scripts\python -m kanak.lab try "D:\path\statement.pdf" my-format.json
  ```
