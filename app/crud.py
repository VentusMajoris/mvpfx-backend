from sqlalchemy import select, func, update, delete
from sqlalchemy.ext.asyncio import AsyncSession
from . import models
from .models import User, Account
from .utils_auth import hash_password
from datetime import datetime, timezone, timedelta
from decimal import Decimal, ROUND_FLOOR, ROUND_CEILING, getcontext
import secrets
from .settings import (
    FEE_PERCENT, HOLD_TTL_SECONDS, RATE_MAX_AGE_SECONDS, DEFAULT_CURRENCIES
)

getcontext().prec = 28

def _random_digits(n: int) -> str:
    return ''.join(str(secrets.randbelow(10)) for _ in range(n))

async def generate_iban(session: AsyncSession, currency: str) -> str:
    """Возвращает уникальный IBAN вида USD1234567890123"""
    while True:
        candidate = f"{currency.upper()}{_random_digits(13)}"
        res = await session.execute(select(models.Account.id).where(models.Account.iban == candidate).limit(1))
        if res.first() is None:
            return candidate

async def resolve_account(session: AsyncSession, identifier):
    """Поиск счёта по id или IBAN"""
    try:
        aid = int(identifier)
    except Exception:
        aid = None
    if aid is not None:
        acc = await session.get(models.Account, aid)
        if acc:
            return acc
    res = await session.execute(select(models.Account).where(models.Account.iban == str(identifier)))
    return res.scalar_one_or_none()

async def get_or_create_system_account(session: AsyncSession, currency: str):
    """Создает системный счёт для комиссии в заданной валюте"""
    res = await session.execute(
        select(models.Account).where(models.Account.user_id == None, models.Account.currency == currency).limit(1)
    )
    acc = res.scalar_one_or_none()
    if acc:
        return acc
    iban = await generate_iban(session, currency)
    acc = models.Account(user_id=None, iban=iban, currency=currency, balance=0)
    session.add(acc)
    await session.flush()
    return acc

def _to_aware(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

async def get_active_holds_sum(session: AsyncSession, account_id: int):
    now = datetime.now(timezone.utc)
    q = select(func.coalesce(func.sum(models.Hold.amount), 0)).where(
        models.Hold.account_id == account_id,
        models.Hold.expires_at > now
    )
    res = await session.execute(q)
    return int(res.scalar_one() or 0)

async def get_rate(session: AsyncSession, base: str, quote: str):
    res = await session.execute(
        select(models.Rate).where(models.Rate.base_currency == base, models.Rate.quote_currency == quote)
    )
    return res.scalar_one_or_none()

def convert_amount(amount_minor: int, rate_decimal: Decimal, rounding='floor') -> int:
    """amount_to_minor = amount_from_minor * rate_decimal"""
    amt = Decimal(amount_minor) * rate_decimal
    return int(amt.to_integral_value(rounding=ROUND_FLOOR if rounding == 'floor' else ROUND_CEILING))

async def create_order_with_hold_and_outbox(session: AsyncSession, payload: dict):
    """Создаёт ордер, hold и запись в outbox. Комиссия 1% в валюте списания."""
    from_acc = await resolve_account(session, payload['from_account'])
    if not from_acc:
        raise ValueError('from_account not found')
    to_acc = await resolve_account(session, payload['to_account'])
    if not to_acc:
        raise ValueError('to_account not found')

    currency_from = from_acc.currency
    currency_to = to_acc.currency

    rate_row = await get_rate(session, currency_from, currency_to)
    if not rate_row:
        raise ValueError('rate not found for pair')

    now_utc = datetime.now(timezone.utc)
    rate_last = _to_aware(rate_row.last_updated)
    if (now_utc - rate_last).total_seconds() > RATE_MAX_AGE_SECONDS:
        raise ValueError('rate stale')

    rate_dec = Decimal(rate_row.rate)

    if payload.get('amount_from') and not payload.get('amount_to'):
        amount_from = int(payload['amount_from'])
        amount_to = convert_amount(amount_from, rate_dec, rounding='floor')
    elif payload.get('amount_to') and not payload.get('amount_from'):
        amount_to = int(payload['amount_to'])
        amount_from = int((Decimal(amount_to) / rate_dec).to_integral_value(rounding=ROUND_CEILING))
    else:
        amount_from = int(payload['amount_from'])
        amount_to = int(payload['amount_to'])
        calc_to = convert_amount(amount_from, rate_dec, rounding='floor')
        if abs(calc_to - amount_to) > 1:
            raise ValueError('amount_from and amount_to mismatch with current rate')

    fee_in_from = int((Decimal(amount_from) * FEE_PERCENT).to_integral_value(rounding=ROUND_CEILING))

    active_holds = await get_active_holds_sum(session, from_acc.id)
    available = from_acc.balance - active_holds
    total_debit = amount_from + fee_in_from
    if available < total_debit:
        raise ValueError('insufficient funds (including fee)')

    order = models.Order(
        id=payload.get('order_id'),
        idempotency_key=payload.get('idempotency_key'),
        trace_id=payload.get('trace_id'),
        from_account=from_acc.id,
        to_account=to_acc.id,
        amount_from=amount_from,
        currency_from=currency_from,
        amount_to=amount_to,
        currency_to=currency_to,
        rate=rate_row.rate,
        rate_updated_at=rate_row.last_updated,
        status='created'
    )
    session.add(order)
    await session.flush()

    hold = models.Hold(
        account_id=from_acc.id,
        amount=total_debit,
        expires_at=now_utc + timedelta(seconds=HOLD_TTL_SECONDS),
        order_id=order.id
    )
    session.add(hold)
    await session.flush()

    out_payload = {
        'order_id': str(order.id),
        'trace_id': payload.get('trace_id'),
        'amount_from': amount_from,
        'amount_to': amount_to,
        'fee_in_from': fee_in_from,
        'currency_from': currency_from,
        'currency_to': currency_to
    }
    out = models.Outbox(order_id=order.id, payload=out_payload)
    session.add(out)
    await session.flush()
    return order

async def create_user(session: AsyncSession, email: str, password: str, full_name: str, is_admin: bool = False):
    """Создаёт пользователя и счета"""
    user = User(email=email, hashed_password=hash_password(password), full_name=full_name, is_admin=is_admin)
    session.add(user)
    await session.flush()
    accounts = []
    for c in DEFAULT_CURRENCIES:
        iban = await generate_iban(session, c)
        accounts.append(Account(user_id=user.id, currency=c, balance=0, iban=iban))
    session.add_all(accounts)
    await session.flush()
    return user

async def get_user_by_email(session: AsyncSession, email: str):
    res = await session.execute(select(User).where(User.email == email))
    return res.scalar_one_or_none()

async def get_user(session: AsyncSession, user_id):
    res = await session.execute(select(User).where(User.id == user_id))
    return res.scalar_one_or_none()
