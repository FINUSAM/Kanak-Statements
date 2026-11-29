"""Default chart of accounts, payee templates and rules.

Runs once on an empty database. Built-in statement formats are re-synced from
kanak/formats/builtin/*.json on every start (see formats.sync_builtin_formats), and new built-in
payee templates are added on start (sync_builtin_templates).
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Account, PayeeTemplate, Rule

# (name, kind, children)  kind "group" means a folder
DEFAULT_TREE = {
    "asset": ("Assets", [
        ("Bank accounts", "group", []),
        ("Cash & wallets", "group", [("Cash in hand", "cash", [])]),
        ("People", "group", []),
        ("Investments", "group", [("Mutual funds", "category", []), ("Stocks", "category", [])]),
    ]),
    "liability": ("Liabilities", [
        ("Credit cards", "group", []),
        ("Loans", "group", []),
    ]),
    "income": ("Income", [
        ("Salary", "category", []),
        ("Interest", "category", []),
        ("Dividends", "category", []),
        ("Cashback & rewards", "category", []),
        ("Refunds", "category", []),
        ("Other income", "category", []),
    ]),
    "expense": ("Expenses", [
        ("Food", "group", [("Groceries", "category", []), ("Eating out", "category", [])]),
        ("Housing", "group", [("Rent", "category", []), ("Maintenance", "category", [])]),
        ("Transport", "group", [("Fuel", "category", []), ("Cab & auto", "category", []), ("Tolls & parking", "category", [])]),
        ("Bills & utilities", "group", [("Mobile & internet", "category", []), ("Electricity", "category", []), ("Subscriptions", "category", [])]),
        ("Shopping", "group", [("Online", "category", []), ("Clothing", "category", [])]),
        ("Health", "category", []),
        ("Entertainment", "category", []),
        ("Gifts & donations", "category", []),
        ("Taxes & govt fees", "category", []),
        ("Bank charges", "category", []),
        ("Misc", "category", []),
    ]),
    "equity": ("Equity", [
        ("Opening balances", "system", []),
        ("Uncategorized", "system", []),
    ]),
}

DEFAULT_TEMPLATES = [
    # name, pattern, payee_override, example
    ("Interest credit", r"^(?:Interest Cr\b|INTEREST CREDIT)", "Interest", "Interest Cr. for 16-Aug-2026"),
    ("UPI (SBI style)", r"^UPI/(?:DR|CR)/(?P<ref>\d+)/(?P<payee>[^/]+)/(?P<bank>[^/]*)/(?P<upi>[^/]*)", None,
     "UPI/DR/123456789012/SHOP NAME/SBIN/shopname@o/Payment"),
    ("UPI (dash style)", r"^UPI-(?:Debit|Credit)-(?P<ref>\d+)-(?P<payee>.+?)-(?P<bank>[A-Z]{4}0[A-Z0-9]{6})-(?P<upi>[^-\s]+)", None,
     "UPI-Debit-123456789012-SHOP NAME-YESB0YBLUPI-shop@ybl"),
    ("UPI (HDFC style)", r"^UPI-(?P<payee>[^-]+)-(?P<upi>[^-\s]+@[^-\s]+)", None, "UPI-SHOP NAME-shop@ybl-YESB0YBLUPI-123-PAYMENT"),
    ("UPI (slash style)", r"^UPI/(?P<ref>\d+)/(?P<payee>[^/]+)/(?P<upi>[^/]*)", None, "UPI/123456789012/SHOP NAME/shop@icici/Payment"),
    ("NEFT (star style)", r"^NEFT\*(?P<bank>[A-Z]{4}0[A-Z0-9]{6})\*(?P<ref>[A-Z0-9]+)\*(?P<payee>[^*]+)", None,
     "NEFT*HDFC0000001*HDFCH0000000001*COMPANY NAME"),
    ("NEFT (dash style)", r"^NEFT (?:CR|DR)-(?P<bank>[A-Z]{4}0[A-Z0-9]{6})-(?P<payee>[^-]+)", None, "NEFT CR-CITI0000002-COMPANY NAME-SALARY"),
    ("IMPS", r"^IMPS/(?P<ref>\d+)/(?P<payee>[^/]+)/", None, "IMPS/123456789012/SENDER NAME/remark"),
    ("ACH credit", r"^ACHCr\s+(?P<ref>[A-Z0-9]+)\s+(?P<payee>.+)$", None, "ACHCr NACH00000000000001 COMPANY NAME"),
    ("ACH debit", r"^ACH D-\s*(?P<payee>[^-]+)", None, "ACH D- LANDLORD NAME-REF123"),
    ("Fund / account transfer", r"^(?:Fund|Account) Transfer-(?:Credit|Debit)-REF (?P<ref>\d+)-(?P<payee>[^-]+)", None,
     "Fund Transfer-Credit-REF 123456789012-bank name-..."),
    ("Card POS", r"^POS\s+\S+\s+(?P<payee>.+)$", None, "POS 4xxxxx1234 SHOP NAME"),
    # Kotak: name first, then the payer's bank code (sometimes missing), then the reference; no UPI ID
    ("UPI (Kotak style)", r"^(?:REV-)?UPI/(?!(?:DR|CR)/)(?P<payee>[^/\d][^/]*)/(?:(?P<bank>[A-Z]{4})/)?(?P<ref>\d{9,})(?:/|$)", None,
     "UPI/SHOP NAME/SBIN/123456789012/Payment from"),
    ("Interest paid (Kotak)", r"^Int\.Pd:", "Interest", "Int.Pd:0000001234:01-04-2026 to 30-06-2026"),
]

# Rules reference accounts by path; resolved at seed time.
DEFAULT_RULES = [
    ("Interest credits", "any", [
        {"field": "description", "op": "regex", "value": r"^(interest cr\b|interest credit)"}],
     {"type": "category", "account": "Income/Interest"}),
    ("Dividends (SBI CEMTEX credits)", "all", [
        {"field": "type_code", "op": "equals", "value": "CEMTEX DEP"},
        {"field": "direction", "op": "equals", "value": "in"}],
     {"type": "category", "account": "Income/Dividends"}),
    ("Dividends (text)", "all", [
        {"field": "description", "op": "regex", "value": r"dividend|intdiv|fnldiv"},
        {"field": "direction", "op": "equals", "value": "in"}],
     {"type": "category", "account": "Income/Dividends"}),
    ("Credit card bill payments", "any", [
        {"field": "description", "op": "regex", "value": r"cred club|cred\.club|ccrepaymen|credit card|cc payment|billpay"}],
     {"type": "transfer", "account": None}),
    ("Bank charges", "any", [
        {"field": "type_code", "op": "regex", "value": r"RET CH|CHRG|CHARGES"},
        {"field": "description", "op": "regex", "value": r"\b(sms chrg|chrgs|charges|nach fail)\b"}],
     {"type": "category", "account": "Expenses/Bank charges"}),
    ("Mobile recharges", "any", [
        {"field": "payee", "op": "regex", "value": r"airtel|vodafone|\bvi\b|jio|bsnl"}],
     {"type": "category", "account": "Expenses/Bills & utilities/Mobile & internet"}),
    ("Mutual fund SIPs", "any", [
        {"field": "description", "op": "regex", "value": r"groww|mutual f|zerodha|kuvera|coin by"}],
     {"type": "category", "account": "Assets/Investments/Mutual funds"}),
    ("Govt payments", "any", [
        {"field": "description", "op": "regex", "value": r"etreasury|incometax|gst|passport|parivahan"}],
     {"type": "category", "account": "Expenses/Taxes & govt fees"}),
]


def _make(s: Session, name, root_type, kind, parent, order):
    acc = Account(
        name=name, root_type=root_type, parent=parent, sort_order=order,
        kind="group" if kind == "group" else kind,
        is_group=kind == "group",
        system=kind == "system",
    )
    s.add(acc)
    return acc


def find_account_by_path(s: Session, path: str) -> Account | None:
    parts = path.split("/")
    parent_id = None
    acc = None
    for p in parts:
        q = select(Account).where(Account.name == p)
        q = q.where(Account.parent_id.is_(None)) if parent_id is None else q.where(Account.parent_id == parent_id)
        acc = s.scalars(q).first()
        if not acc:
            return None
        parent_id = acc.id
    return acc


def seed_defaults(s: Session) -> None:
    if s.scalars(select(Account).limit(1)).first():
        return
    for i, (root_type, (root_name, children)) in enumerate(DEFAULT_TREE.items()):
        root = Account(name=root_name, root_type=root_type, kind="group", is_group=True, system=True, sort_order=i)
        s.add(root)

        def add(nodes, parent):
            for j, (name, kind, kids) in enumerate(nodes):
                acc = _make(s, name, root_type, kind, parent, j)
                add(kids, acc)
        add(children, root)
    s.flush()

    for i, (name, pattern, override, example) in enumerate(DEFAULT_TEMPLATES):
        s.add(PayeeTemplate(name=name, pattern=pattern, payee_override=override, example=example,
                            priority=(i + 1) * 10, builtin=True))

    for i, (name, match, conds, action) in enumerate(DEFAULT_RULES):
        act = dict(action)
        path = act.pop("account")
        if path:
            acc = find_account_by_path(s, path)
            act["account_id"] = acc.id if acc else None
        else:
            act["account_id"] = None
        s.add(Rule(name=name, priority=(i + 1) * 10, match=match, conditions=conds, action=act))
    s.commit()


def sync_builtin_templates(s: Session) -> None:
    """Add built-in payee templates that came with a newer Kanak to an existing database.

    Matched by name; a template the user already has (even if they edited it) is left alone."""
    have = set(s.scalars(select(PayeeTemplate.name).where(PayeeTemplate.builtin.is_(True))))
    added = False
    for i, (name, pattern, override, example) in enumerate(DEFAULT_TEMPLATES):
        if name not in have:
            s.add(PayeeTemplate(name=name, pattern=pattern, payee_override=override, example=example,
                                priority=(i + 1) * 10, builtin=True))
            added = True
    if added:
        s.commit()


def system_account(s: Session, name: str) -> Account:
    acc = find_account_by_path(s, f"Equity/{name}")
    if acc is None:
        raise RuntimeError(f"System account Equity/{name} missing")
    return acc
