"""ORM models.

Money is always stored as integer paise. Every transaction is a set of lines that
sum to zero. Sign convention for a line: positive = money flows INTO that account
(a debit). So assets/expenses grow with +, liabilities/income grow with -.
A person account with a positive balance owes you; negative means you owe them.
"""
from datetime import UTC, date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

ROOT_TYPES = ("asset", "liability", "income", "expense", "equity")
ACCOUNT_KINDS = ("group", "category", "bank", "credit_card", "wallet", "cash", "person", "loan", "system")
STATEMENT_KINDS = ("bank", "credit_card", "wallet", "loan")

DEFAULT_USER = 1


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    root_type: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16), default="category")
    is_group: Mapped[bool] = mapped_column(Boolean, default=False)
    system: Mapped[bool] = mapped_column(Boolean, default=False)  # fixed roots + internal accounts
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    last4: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # Old, one-sided opening balance: only read at start-up to turn it into an entry (an account's opening
    # balance is now a transaction with opening_for set; see ledger.set_opening). Always 0 / None after that.
    opening_balance: Mapped[int] = mapped_column(Integer, default=0)
    opening_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    default_format_id: Mapped[int | None] = mapped_column(ForeignKey("statement_formats.id"), nullable=True)
    file_password: Mapped[str | None] = mapped_column(Text, nullable=True)  # statement password, encrypted (vault.py)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)

    parent: Mapped["Account | None"] = relationship(remote_side=[id], back_populates="children")
    children: Mapped[list["Account"]] = relationship(back_populates="parent")


class StatementFormat(Base):
    __tablename__ = "statement_formats"
    __table_args__ = (UniqueConstraint("user_id", "key", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    key: Mapped[str] = mapped_column(String(80))
    version: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(120))
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    spec: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft | preview | committed | undone
    filename: Mapped[str] = mapped_column(String(255))
    file_kind: Mapped[str] = mapped_column(String(16))
    file_sha256: Mapped[str] = mapped_column(String(64))
    file_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # original upload, kept for re-runs
    grid: Mapped[list | None] = mapped_column(JSON, nullable=True)  # decoded sheets, so a password is never needed again
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    format_id: Mapped[int | None] = mapped_column(ForeignKey("statement_formats.id"), nullable=True)
    period_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    rows_found: Mapped[int] = mapped_column(Integer, default=0)
    rows_new: Mapped[int] = mapped_column(Integer, default=0)
    rows_duplicate: Mapped[int] = mapped_column(Integer, default=0)
    opening_balance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closing_balance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    checks: Mapped[list | None] = mapped_column(JSON, nullable=True)
    preview: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Payee(Base):
    __tablename__ = "payees"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    name: Mapped[str] = mapped_column(String(120))
    # Optional default destination, e.g. a person's account for their UPI ID.
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    aliases: Mapped[list["PayeeAlias"]] = relationship(back_populates="payee", cascade="all, delete-orphan")


class PayeeAlias(Base):
    __tablename__ = "payee_aliases"
    __table_args__ = (UniqueConstraint("user_id", "key"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    payee_id: Mapped[int] = mapped_column(ForeignKey("payees.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(160))  # normalised raw name or UPI ID
    kind: Mapped[str] = mapped_column(String(8), default="name")  # "name" | "upi"
    manual: Mapped[bool] = mapped_column(Boolean, default=False)  # added by the user, not by an import
    payee: Mapped[Payee] = relationship(back_populates="aliases")


class PayeeTemplate(Base):
    """Regex that pulls the payee out of a bank narration."""
    __tablename__ = "payee_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    name: Mapped[str] = mapped_column(String(120))
    pattern: Mapped[str] = mapped_column(Text)
    payee_override: Mapped[str | None] = mapped_column(String(120), nullable=True)
    example: Mapped[str | None] = mapped_column(Text, nullable=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    builtin: Mapped[bool] = mapped_column(Boolean, default=False)


class Rule(Base):
    __tablename__ = "rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    name: Mapped[str] = mapped_column(String(120))
    priority: Mapped[int] = mapped_column(Integer, default=100)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    match: Mapped[str] = mapped_column(String(4), default="all")  # all | any
    conditions: Mapped[list] = mapped_column(JSON, default=list)
    action: Mapped[dict] = mapped_column(JSON, default=dict)
    hit_count: Mapped[int] = mapped_column(Integer, default=0)


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    date: Mapped[date] = mapped_column(Date, index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)  # order within the statement
    # Statement side (null for manual entries)
    source_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True, index=True)
    source_amount: Mapped[int] = mapped_column(Integer, default=0)  # + money in, - money out
    statement_balance: Mapped[int | None] = mapped_column(Integer, nullable=True)
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("import_batches.id"), nullable=True, index=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    raw_description: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    type_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    upi: Mapped[str | None] = mapped_column(String(120), nullable=True)
    payee_id: Mapped[int | None] = mapped_column(ForeignKey("payees.id"), nullable=True)
    # uncategorized | categorized | transfer_pending | linked
    status: Mapped[str] = mapped_column(String(20), default="uncategorized", index=True)
    categorized_by: Mapped[str | None] = mapped_column(String(10), nullable=True)  # rule | manual | payee
    rule_id: Mapped[int | None] = mapped_column(ForeignKey("rules.id", ondelete="SET NULL"), nullable=True)
    linked_to_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # set on an account's opening balance entry (the account vs Equity › Opening balances); one per account
    opening_for: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    lines: Mapped[list["Line"]] = relationship(back_populates="txn", cascade="all, delete-orphan", order_by="Line.id")
    payee: Mapped[Payee | None] = relationship()


class Line(Base):
    __tablename__ = "lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    is_source: Mapped[bool] = mapped_column(Boolean, default=False)
    memo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # When this line was set: lines are rewritten whenever you (or a rule) assign the transaction,
    # so this is "when it was assigned here", not the transaction's own date
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=utcnow, nullable=True)
    txn: Mapped[Transaction] = relationship(back_populates="lines")


class TransferRejection(Base):
    __tablename__ = "transfer_rejections"
    __table_args__ = (UniqueConstraint("a_id", "b_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    a_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"))
    b_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"))


class Activity(Base):
    """One thing you did, with what it changed (see activity.py), so it can be shown and undone."""
    __tablename__ = "activity"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(Integer, default=DEFAULT_USER, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="edit")  # edit | import | import_undo
    title: Mapped[str] = mapped_column(String(200))
    details: Mapped[list] = mapped_column(JSON, default=list)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
