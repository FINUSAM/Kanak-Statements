"""Turn any supported upload into a list of sheets (rows of cell values).

The file type is decided by the file's first bytes, never by its extension:
banks happily send encrypted or HTML files named .xlsx / .xls.
"""
import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser

import msoffcrypto
import openpyxl
import xlrd

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
ZIP_MAGIC = b"PK\x03\x04"


class ReadError(Exception):
    code = "unreadable"


class PasswordRequired(ReadError):
    code = "password_required"


class WrongPassword(ReadError):
    code = "wrong_password"


class UnsupportedFile(ReadError):
    code = "unsupported"


@dataclass
class Sheet:
    name: str
    rows: list[list] = field(default_factory=list)
    # PDF only: [x0, x1] of every cell, in points from the page's left edge
    xs: list[list[list[float]]] | None = None


@dataclass
class ReadResult:
    kind: str  # xlsx | xls | csv | html | pdf
    encrypted: bool
    sheets: list[Sheet]


def _cell(v):
    """JSON-safe cell value: keep numbers, ISO-format dates, strip nothing else."""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == datetime.min.time() else v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return v  # keep as float; amounts parser handles it
    return v


def _trim(rows: list[list]) -> list[list]:
    out = []
    for r in rows:
        r = list(r)
        while r and (r[-1] is None or r[-1] == ""):
            r.pop()
        out.append(r)
    while out and not out[-1]:
        out.pop()
    return out


def _read_xlsx(data: bytes) -> list[Sheet]:
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # "Workbook contains no default style"
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    return [Sheet(ws.title, _trim([[_cell(c) for c in r] for r in ws.iter_rows(values_only=True)])) for ws in wb.worksheets]


def _read_xls(data: bytes) -> list[Sheet]:
    wb = xlrd.open_workbook(file_contents=data)
    sheets = []
    for sh in wb.sheets():
        rows = []
        for i in range(sh.nrows):
            row = []
            for j in range(sh.ncols):
                c = sh.cell(i, j)
                if c.ctype == xlrd.XL_CELL_EMPTY or c.ctype == xlrd.XL_CELL_BLANK:
                    row.append(None)
                elif c.ctype == xlrd.XL_CELL_DATE:
                    row.append(_cell(xlrd.xldate_as_datetime(c.value, wb.datemode)))
                else:
                    row.append(c.value)
            rows.append(row)
        sheets.append(Sheet(sh.name, _trim(rows)))
    return sheets


class _TableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows, self._row, self._cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append("\n")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            txt = "".join(self._cell).strip()
            self._row.append(txt or None)
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, d):
        if self._cell is not None:
            self._cell.append(d)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise UnsupportedFile("Could not decode text file")


def _read_text(data: bytes) -> tuple[str, list[Sheet]]:
    text = _decode(data)
    head = text[:2000].lower()
    if "<table" in head or "<html" in head:
        p = _TableParser()
        p.feed(text)
        return "html", [Sheet("table", _trim(p.rows))]
    try:
        dialect = csv.Sniffer().sniff(text[:5000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [[c if c.strip() else None for c in r] for r in csv.reader(io.StringIO(text), dialect)]
    return "csv", [Sheet("csv", _trim(rows))]


PDF_LAYOUT = {"char_margin": 1.0, "word_margin": 0.1, "line_margin": 0.3}


def _read_pdf(data: bytes, password: str | None) -> tuple[bool, list[Sheet]]:
    """A PDF becomes one sheet: each visual line is a row, each separate run of text on it a cell
    (left to right), with the cell's x position kept so table columns can be lined up later."""
    import logging

    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextLine
    from pdfminer.pdfdocument import PDFDocument, PDFPasswordIncorrect
    from pdfminer.pdfparser import PDFParser

    logging.getLogger("pdfminer").setLevel(logging.ERROR)  # font warnings are noise
    encrypted = False
    try:
        PDFDocument(PDFParser(io.BytesIO(data)), password="")
    except PDFPasswordIncorrect:
        encrypted = True
    except Exception as e:
        raise UnsupportedFile(f"Could not read this PDF: {e}") from e
    if encrypted and not password:
        raise PasswordRequired("This file is password-protected")
    use = password if encrypted else ""
    rows, xs = [], []
    try:
        for page in extract_pages(io.BytesIO(data), password=use, laparams=LAParams(**PDF_LAYOUT)):
            lines = []

            def walk(o):
                if isinstance(o, LTTextLine):
                    txt = o.get_text().strip()
                    if txt:
                        lines.append((o.y0, o.x0, o.x1, txt))
                elif hasattr(o, "__iter__"):
                    for c in o:
                        walk(c)

            walk(page)
            lines.sort(key=lambda l: (-l[0], l[1]))
            cur_y, row = None, []
            for y, x0, x1, txt in lines:
                if cur_y is None or abs(cur_y - y) > 3:
                    if row:
                        row.sort(key=lambda c: c[0])
                        rows.append([c[2] for c in row])
                        xs.append([[round(c[0], 1), round(c[1], 1)] for c in row])
                    cur_y, row = y, []
                row.append((x0, x1, txt))
            if row:
                row.sort(key=lambda c: c[0])
                rows.append([c[2] for c in row])
                xs.append([[round(c[0], 1), round(c[1], 1)] for c in row])
    except PDFPasswordIncorrect as e:
        raise WrongPassword("The password did not open this file") from e
    except ReadError:
        raise
    except Exception as e:
        raise UnsupportedFile(f"Could not read this PDF: {e}") from e
    if not rows:
        raise UnsupportedFile("This PDF has no text to read. It may be a scanned image; scanned statements are not supported.")
    return encrypted, [Sheet("pdf", rows, xs)]


def read_file(data: bytes, password: str | None = None) -> ReadResult:
    if not data:
        raise UnsupportedFile("The file is empty")
    if data.startswith(OLE_MAGIC):
        office = msoffcrypto.OfficeFile(io.BytesIO(data))
        encrypted = False
        try:
            encrypted = office.is_encrypted()
        except Exception:
            encrypted = False
        if encrypted:
            if not password:
                raise PasswordRequired("This file is password-protected")
            out = io.BytesIO()
            try:
                office.load_key(password=password)
                office.decrypt(out)
            except Exception as e:  # msoffcrypto raises several types for a bad key
                raise WrongPassword("The password did not open this file") from e
            inner = read_file(out.getvalue())
            inner.encrypted = True
            return inner
        try:
            return ReadResult("xls", False, _read_xls(data))
        except Exception as e:
            raise UnsupportedFile(f"Could not read this Excel file: {e}") from e
    if data.startswith(ZIP_MAGIC):
        try:
            return ReadResult("xlsx", False, _read_xlsx(data))
        except Exception as e:
            raise UnsupportedFile(f"Could not read this Excel file: {e}") from e
    if data[:1024].lstrip().startswith(b"%PDF"):
        encrypted, sheets = _read_pdf(data, password)
        return ReadResult("pdf", encrypted, sheets)
    kind, sheets = _read_text(data)
    return ReadResult(kind, False, sheets)
