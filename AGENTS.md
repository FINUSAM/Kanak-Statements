# Notes for coding agents

Kanak reads bank, card and wallet statements (CSV, XLS, XLSX, PDF) into a double-entry ledger in ₹ (amounts in integer paise). It uses plain rules only, no AI.

- Backend: FastAPI + SQLAlchemy + SQLite in `backend/kanak/`.
- Frontend: React + Vite + TypeScript in `frontend/src/`.
- Docker: `docker compose up -d --build` serves the app on http://localhost:8080. Data is kept in the `kanak-data` volume.

## Privacy

- Real statements and passwords never go into the repo, tests, docs, commit messages or memory.
- Samples live outside the repo.
- Tests build made-up files in `backend/tests/fakes.py`.

## Commands

- Tests: `cd backend; .\.venv\Scripts\python -m pytest -q tests`
- Frontend type-check: `cd frontend; npx tsc --noEmit -p .`
- Look inside a statement or try a format locally: `cd backend; .\.venv\Scripts\python -m kanak.lab --help`

## Adding support for a new bank or card statement

Follow [`docs/agents/import-formats.md`](docs/agents/import-formats.md). The human version is [`docs/formats.md`](docs/formats.md).

## Conventions

- Ledger sign: positive means money into the account. Liabilities, such as cards, are negative when you owe.
- Double entry everywhere: every balance comes from lines, and every entry's lines add up to zero. Nothing adds to a balance from anywhere else. An account's opening balance is an entry against Equity › Opening balances (`ledger.set_opening`, marked by `Transaction.opening_for`). The Health list shows "Books are off by ₹X" if anything stops balancing.
- Schema changes: add columns through `db.ADDED_COLUMNS`. Existing databases are migrated at start-up.
- Built-in formats are versioned by `key` + `version`. Change behaviour by adding a new version, never by editing the old one in place.
- Endpoints that change transactions, rules, payees or aliases run inside `activity.tracked(s, response, "Title")`. That records the change for the Activity page and the Undo pop-up (`backend/kanak/activity.py`). Add it to any new endpoint of that kind.
