"""FastAPI application entry point.  Run:  uvicorn kanak.main:app --reload"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import accounts, formats, imports, reports, rules, transactions
from .api import activity as activity_api
from .db import Base, SessionLocal, add_missing_columns, engine
from .formats import sync_builtin_formats
from .importer import ImportError_
from .ledger import LedgerError, move_openings_to_entries
from .readers import ReadError
from .seed import seed_defaults, sync_builtin_templates


def init_db(eng=None, session_factory=None) -> None:
    Base.metadata.create_all(eng or engine)
    add_missing_columns(eng or engine)
    with (session_factory or SessionLocal)() as s:
        seed_defaults(s)
        sync_builtin_formats(s)
        sync_builtin_templates(s)
        move_openings_to_entries(s)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="Kanak", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Activity"])


@app.exception_handler(LedgerError)
async def _ledger_err(_: Request, e: LedgerError):
    return JSONResponse(status_code=400, content={"detail": str(e)})


@app.exception_handler(ImportError_)
async def _import_err(_: Request, e: ImportError_):
    return JSONResponse(status_code=400, content={"detail": str(e)})


@app.exception_handler(ReadError)
async def _read_err(_: Request, e: ReadError):
    return JSONResponse(status_code=422, content={"detail": str(e), "code": e.code})


for r in (accounts.router, formats.router, imports.router, transactions.router, rules.router, reports.router,
          activity_api.router):
    app.include_router(r, prefix="/api")


@app.get("/api/health")
def health():
    return {"ok": True}
