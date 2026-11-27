"""Parsing amounts and dates the way Indian bank statements write them."""
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_SUFFIX = re.compile(r"\s*(CR|DR|Cr|Dr|cr|dr)\.?\s*$")
_STRIP = re.compile(r"(₹|INR|Rs\.?|,|\s)", re.I)


def parse_amount(value) -> tuple[int | None, str | None]:
    """Return (paise, suffix) where suffix is 'C' / 'D' if the text ended in Cr/Dr.

    Handles 1,23,456.78 / ₹ / Rs. / (123.00) / -123 / 1,126.12CR / numeric cells.
    Blank, '-' and non-numbers give (None, None).
    """
    if value is None or isinstance(value, bool):
        return None, None
    if isinstance(value, (int, float, Decimal)):
        d = Decimal(str(value))
        return int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP)), None
    s = str(value).strip()
    if s in ("", "-", "--", "—"):
        return None, None
    suffix = None
    m = _SUFFIX.search(s)
    if m:
        suffix = m.group(1)[0].upper()
        s = s[: m.start()]
    neg = False
    s = s.strip()
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = _STRIP.sub("", s)
    if s.startswith("-"):
        neg, s = not neg, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if not s or not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s):
        return None, None
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None, None
    p = int((d * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return (-p if neg else p), suffix


def to_paise(value) -> int | None:
    return parse_amount(value)[0]


def balance_paise(value) -> int | None:
    """A balance; a Dr suffix means overdrawn / owed, so negative."""
    p, suffix = parse_amount(value)
    if p is not None and suffix == "D":
        p = -abs(p)
    return p


# Order matters only for ambiguous strings; each is tried until one parses.
COMMON_DATE_FORMATS = [
    "%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y", "%d-%m-%y", "%d.%m.%Y",
    "%d %b '%y", "%d %b %Y", "%d %b %y", "%d-%b-%Y", "%d-%b-%y", "%d %B %Y",
    "%Y-%m-%d", "%Y/%m/%d", "%d/%b/%Y",
]


def _clean_date_text(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").strip()
    s = re.sub(r"\s+", " ", s)
    # Excel sometimes appends a time
    s = re.sub(r"\s\d{1,2}:\d{2}(:\d{2})?(\s?[AP]M)?$", "", s, flags=re.I)
    return s


def parse_date(value, formats: list[str] | None = None) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = _clean_date_text(str(value))
    if not s or not re.search(r"\d", s):
        return None
    for fmt in formats or COMMON_DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def guess_date_format(values: list) -> str | None:
    """Pick the format that parses the most of the given sample values."""
    best, best_n = None, 0
    texts = [v for v in values if isinstance(v, str) and v.strip()]
    if not texts:
        return None
    for fmt in COMMON_DATE_FORMATS:
        n = sum(1 for v in texts if parse_date(v, [fmt]))
        if n > best_n:
            best, best_n = fmt, n
    return best


def fmt_inr(paise: int | None) -> str:
    """₹1,23,456.78 style, for messages."""
    if paise is None:
        return "—"
    neg = paise < 0
    rupees, ps = divmod(abs(paise), 100)
    s = str(rupees)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = head + "," + tail
    return ("−" if neg else "") + f"₹{s}.{ps:02d}"
