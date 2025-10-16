import datetime, uuid
from datetime import timezone
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base
from sqlalchemy import (
    Column, Integer, BigInteger, String, ForeignKey, Numeric, Boolean, DateTime, Text, JSON, UniqueConstraint
)

Base = declarative_base()

class Account(Base):
    __tablename__ = 'accounts'
    id = Column(BigInteger, primary_key=True)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    currency = Column(String, nullable=False)
    balance = Column(BigInteger, nullable=False, default=0)
    version = Column(BigInteger, nullable=False, default=0)
    iban = Column(String, unique=True, nullable=True, index=True)

class Hold(Base):
    __tablename__ = 'holds'
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(BigInteger, ForeignKey('accounts.id'), nullable=False)
    amount = Column(BigInteger, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.datetime.now(timezone.utc))
    expires_at = Column(DateTime(timezone=True), nullable=True)
    order_id = Column(UUID(as_uuid=True), nullable=False)

class Order(Base):
    __tablename__ = 'orders'
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    idempotency_key = Column(String, unique=True, nullable=True)
    trace_id = Column(String, nullable=True, index=True)
    from_account = Column(BigInteger, nullable=False)
    to_account = Column(BigInteger, nullable=False)
    amount_from = Column(BigInteger, nullable=False)
    currency_from = Column(String, nullable=False)
    amount_to = Column(BigInteger, nullable=False)
    currency_to = Column(String, nullable=False)
    rate = Column(Numeric(18, 8), nullable=False)
    rate_updated_at = Column(DateTime(timezone=True), nullable=False)
    status = Column(String, nullable=False, default='created') # created|processing|completed|failed
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.datetime.now(timezone.utc))
    error = Column(Text, nullable=True)

class Outbox(Base):
    __tablename__ = 'outbox'
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    order_id = Column(UUID(as_uuid=True), nullable=True)
    payload = Column(JSON, nullable=True)
    published = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.datetime.now(timezone.utc))

class Inbox(Base):
    __tablename__ = 'inbox'
    message_id = Column(String, primary_key=True)
    processed_at = Column(DateTime(timezone=True), nullable=True)

class Ledger(Base):
    __tablename__ = 'ledger'
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    order_id = Column(UUID(as_uuid=True), nullable=True)
    account_id = Column(BigInteger, nullable=False)
    change = Column(BigInteger, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.datetime.now(timezone.utc))

class Rate(Base):
    __tablename__ = 'rates'
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    base_currency = Column(String, nullable=False)
    quote_currency = Column(String, nullable=False)
    rate = Column(Numeric(18, 8), nullable=False)
    source = Column(String, nullable=True)
    last_updated = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        # unique (base_currency, quote_currency) 
        UniqueConstraint('base_currency', 'quote_currency', name='uq_rates_base_quote'),
        {'sqlite_autoincrement': True},
    )

class User(Base):
    __tablename__ = 'users'
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String, unique=True, nullable=False, index=True)
    full_name = Column(String, nullable=False)
    is_admin = Column(Boolean, default=False, nullable=False)
    hashed_password = Column(String, nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.datetime.now(timezone.utc))