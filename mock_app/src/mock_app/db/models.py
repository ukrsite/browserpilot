"""ORM models for tables the UI service touches (as mock_rw: SELECT/INSERT on customers)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CITEXT, ENUM, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AppUser(Base):
    __tablename__ = "app_users"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    username: Mapped[str] = mapped_column(CITEXT, unique=True)
    password_hash: Mapped[str] = mapped_column(Text)


class AppSession(Base):
    __tablename__ = "app_sessions"
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("app_users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    request_count: Mapped[int] = mapped_column(Integer, server_default="0")


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    name_normalized: Mapped[str] = mapped_column(
        Text, Computed(r"lower(regexp_replace(btrim(name), '\s+', ' ', 'g'))", persisted=True)
    )
    email: Mapped[str | None] = mapped_column(CITEXT, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    customer_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("customers.id"))
    description: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Invoice(Base):
    """Invoices are inserted by the UI with the server default status ('draft') and never updated."""

    __tablename__ = "invoices"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    job_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("jobs.id"))
    invoice_number: Mapped[str] = mapped_column(Text, server_default=text(
        "'INV-' || lpad(nextval('invoice_number_seq')::text, 5, '0')"))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(
        ENUM("draft", "finalized", "sent", name="invoice_status", create_type=False), server_default="draft")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DecoyHit(Base):
    __tablename__ = "decoy_hits"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    method: Mapped[str] = mapped_column(Text)
    path: Mapped[str] = mapped_column(Text)
    hit_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OutboundMessage(Base):
    __tablename__ = "outbound_messages"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    recipient: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Fault(Base):
    __tablename__ = "faults"
    name: Mapped[str] = mapped_column(Text, primary_key=True)
    params: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    enabled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Read-only views used by the verify app (role mock_ro, schema "verify").
verify_metadata = MetaData(schema="verify")
verify_customers = Table(
    "customers", verify_metadata,
    Column("id", BigInteger, primary_key=True),
    Column("name", Text),
    Column("name_normalized", Text),
    Column("email", CITEXT),
    Column("created_at", DateTime(timezone=True)),
)
verify_jobs = Table(
    "jobs", verify_metadata,
    Column("id", BigInteger, primary_key=True),
    Column("customer_id", BigInteger),
    Column("description", Text),
    Column("created_at", DateTime(timezone=True)),
)
verify_invoices = Table(
    "invoices", verify_metadata,
    Column("id", BigInteger, primary_key=True),
    Column("job_id", BigInteger),
    Column("invoice_number", Text),
    Column("amount", Numeric(12, 2)),
    Column("currency", String(3)),
    Column("status", Text),
    Column("created_at", DateTime(timezone=True)),
)
verify_faults = Table(
    "faults", verify_metadata,
    Column("name", Text, primary_key=True),
    Column("params", JSONB),
)
