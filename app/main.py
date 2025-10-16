import uuid
import logging
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING

from fastapi import FastAPI, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.logging_setup import setup_logging, TRACE_ID
from .db import init_db, get_session, AsyncSessionLocal
from . import crud, models
from .schemas import (
    UserCreate, Token, CreateOrder, OrderResponse, AccountOut,
    OrderOut, OrderPreviewIn, OrderPreviewOut, RateRow
)
from .utils_auth import create_access_token, verify_password, SECRET_KEY, ALGORITHM
from .crud import get_rate, resolve_account, convert_amount
from .settings import (
    DEFAULT_CURRENCIES, SEED_RATES,
    ADMIN_EMAIL, ADMIN_PASSWORD, ADMIN_FULL_NAME,
    FEE_PERCENT
)

setup_logging()
logger = logging.getLogger("api")

app = FastAPI()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl='token')


def _pack_order(o, ibans_by_id):
    return OrderOut(
        order_id=o.id,
        from_account=o.from_account,
        to_account=o.to_account,
        from_iban=ibans_by_id.get(o.from_account),
        to_iban=ibans_by_id.get(o.to_account),
        amount_from=o.amount_from,
        amount_to=o.amount_to,
        currency_from=o.currency_from,
        currency_to=o.currency_to,
        rate=float(o.rate),
        status=o.status,
        error=o.error,
        created_at=o.created_at,
        trace_id=getattr(o, "trace_id", None),
    )


@app.on_event('startup')
async def startup():
    await init_db()
    async with AsyncSessionLocal() as session:
        r = await session.execute(models.Rate.__table__.select().limit(1))
        if r.first() is None:
            now = datetime.now(timezone.utc)
            for base, quote, rate in SEED_RATES:
                await session.execute(models.Rate.__table__.insert().values(
                    base_currency=base,
                    quote_currency=quote,
                    rate=rate,
                    source='seed',
                    last_updated=now
                ))
            await session.commit()
            logger.info("seed: rates added")

        for c in DEFAULT_CURRENCIES:
            await crud.get_or_create_system_account(session, c)
        await session.commit()
        logger.info("seed: system accounts ensured")

        from sqlalchemy import select
        admin = (await session.execute(
            select(models.User).where(models.User.email == ADMIN_EMAIL)
        )).scalar_one_or_none()

        if admin:
            logger.info("seed: admin already exists", extra={"email": ADMIN_EMAIL})
        else:
            try:
                admin = await crud.create_user(session, ADMIN_EMAIL, ADMIN_PASSWORD, ADMIN_FULL_NAME, is_admin=True)
                await session.execute(
                    models.Account.__table__
                    .update()
                    .where(models.Account.user_id == admin.id)
                    .values(balance=1000000)
                )
                await session.commit()
                logger.info("seed: admin created", extra={"email": ADMIN_EMAIL, "id": str(admin.id)})
            except Exception as e:
                await session.rollback()
                logger.exception("seed: admin creation failed")
                raise


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    session: AsyncSession = Depends(get_session)
):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail='Could not validate credentials',
        headers={'WWW-Authenticate': 'Bearer'},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get('sub') or payload.get('user_id')
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
    user = await crud.get_user(session, user_id)
    if user is None:
        raise credentials_exception
    return user


@app.middleware("http")
async def add_trace_id(request: Request, call_next):
    incoming = request.headers.get("X-Request-ID") or request.headers.get("X-Trace-ID")
    trace_id = incoming or str(uuid.uuid4())
    token = TRACE_ID.set(trace_id)
    try:
        response = await call_next(request)
    finally:
        TRACE_ID.reset(token)
    response.headers["X-Request-ID"] = trace_id
    return response


@app.get("/me", response_model=dict)
async def me(current_user=Depends(get_current_user)):
    return {
        "id": str(current_user.id),
        "email": current_user.email,
        "full_name": current_user.full_name,
        "is_admin": current_user.is_admin,
    }


@app.post('/register', response_model=dict)
async def register(data: UserCreate, session: AsyncSession = Depends(get_session)):
    try:
        async with session.begin():
            user = await crud.create_user(session, data.email, data.password, data.full_name, data.is_admin)
    except IntegrityError:
        # уникальный индекс по email = конфликт
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='email already registered')
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail='internal error')
    return {'user_id': str(user.id)}


@app.post('/token', response_model=Token)
async def login_for_access_token(
    form_data: OAuth2PasswordRequestForm = Depends(),
    session: AsyncSession = Depends(get_session)
):
    user = await crud.get_user_by_email(session, form_data.username)
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Invalid credentials',
            headers={'WWW-Authenticate': 'Bearer'}
        )
    access_token = create_access_token({'sub': str(user.id)})
    return {'access_token': access_token, 'token_type': 'bearer'}


@app.get("/rates", response_model=list[RateRow])
async def get_rates(
    base: str | None = None,
    quote: str | None = None,
    session: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user)
):
    q = models.Rate.__table__.select()
    if base:
        q = q.where(models.Rate.base_currency == base)
    if quote:
        q = q.where(models.Rate.quote_currency == quote)
    res = await session.execute(q)
    rows = res.fetchall()
    return [
        RateRow(
            base_currency=r.base_currency,
            quote_currency=r.quote_currency,
            rate=float(r.rate),
            last_updated=r.last_updated
        ) for r in rows
    ]


@app.post("/orders/preview", response_model=OrderPreviewOut)
async def orders_preview(
    data: OrderPreviewIn,
    session: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user)
):
    from_acc = await resolve_account(session, data.from_account)
    if not from_acc or str(from_acc.user_id) != str(current_user.id):
        raise HTTPException(status_code=403, detail='from_account does not belong to you')

    to_acc = await resolve_account(session, data.to_account)
    if not to_acc:
        raise HTTPException(status_code=400, detail='to_account not found')

    currency_from, currency_to = from_acc.currency, to_acc.currency
    rate_row = await get_rate(session, currency_from, currency_to)
    if not rate_row:
        raise HTTPException(status_code=400, detail='rate not found for pair')

    rate_dec = Decimal(rate_row.rate)
    if data.amount_from and not data.amount_to:
        amount_from = int(data.amount_from)
        amount_to = convert_amount(amount_from, rate_dec, rounding='floor')
    elif data.amount_to and not data.amount_from:
        amount_to = int(data.amount_to)
        amount_from = int((Decimal(amount_to) / rate_dec).to_integral_value(rounding=ROUND_CEILING))
    else:
        raise HTTPException(status_code=400, detail='provide either amount_from or amount_to')

    fee_in_from = int((Decimal(amount_from) * FEE_PERCENT).to_integral_value(rounding=ROUND_CEILING))
    return OrderPreviewOut(
        amount_from=amount_from,
        amount_to=amount_to,
        fee_in_from=fee_in_from,
        currency_from=currency_from,
        currency_to=currency_to,
        rate=float(rate_row.rate),
        rate_last_updated=rate_row.last_updated
    )


@app.post('/orders', response_model=OrderResponse)
async def create_order(
    request: Request,
    payload: CreateOrder,
    session: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user)
):
    logger.info("create_order request received")

    # читаем идемпотентность из тела или заголовка
    idemp_key = payload.idempotency_key or request.headers.get("Idempotency-Key") or request.headers.get("X-Idempotency-Key")

    # если ключ передан — проверим существующий ордер и вернём его
    if idemp_key:
        existing = (await session.execute(
            select(models.Order).where(models.Order.idempotency_key == idemp_key)
        )).scalar_one_or_none()
        if existing:
            # проверка, что пользователь имеет отношение к ордеру
            my_acc_ids = set((await session.execute(
                select(models.Account.id).where(models.Account.user_id == current_user.id)
            )).scalars().all())
            if existing.from_account not in my_acc_ids and existing.to_account not in my_acc_ids and not current_user.is_admin:
                raise HTTPException(status_code=403, detail="forbidden")
            return {
                'order_id': existing.id,
                'status': existing.status,
                'error': existing.error,
                'trace_id': getattr(existing, "trace_id", None)
            }

    from_acc = await resolve_account(session, payload.from_account)
    if not from_acc or str(from_acc.user_id) != str(current_user.id):
        raise HTTPException(status_code=403, detail='from_account does not belong to you')

    to_acc = await resolve_account(session, payload.to_account)
    if not to_acc:
        raise HTTPException(status_code=400, detail='to_account not found')

    if payload.client_rate_ts is not None:
        rate_row = await crud.get_rate(session, from_acc.currency, to_acc.currency)
        if not rate_row:
            raise HTTPException(status_code=400, detail='rate not found for pair')
        if rate_row.last_updated != payload.client_rate_ts:
            raise HTTPException(status_code=409, detail='rate_changed')

    order_id = uuid.uuid4()
    try:
        order = await crud.create_order_with_hold_and_outbox(session, {
            'order_id': order_id,
            'idempotency_key': idemp_key,
            'trace_id': TRACE_ID.get("-"),
            'from_account': payload.from_account,
            'to_account': payload.to_account,
            'amount_from': payload.amount_from,
            'amount_to': payload.amount_to,
        })
        await session.commit()
    except ValueError as e:
        await session.rollback()
        logger.info("create_order business_error", extra={"error": str(e)})
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        # Если конфликт по уникальному idempotency_key, найдём и вернём существующий ордер
        await session.rollback()
        if "idempotency_key" in str(e).lower() or "unique" in str(e).lower():
            existing = (await session.execute(
                select(models.Order).where(models.Order.idempotency_key == idemp_key)
            )).scalar_one_or_none()
            if existing:
                return {
                    'order_id': existing.id,
                    'status': existing.status,
                    'error': existing.error,
                    'trace_id': getattr(existing, "trace_id", None)
                }
        logger.exception("create_order internal_error")
        raise HTTPException(status_code=500, detail=f'internal error: {e}')

    logger.info("create_order created", extra={"order_id": str(order.id)})
    return {
        'order_id': order.id,
        'status': order.status,
        'error': None,
        'trace_id': getattr(order, "trace_id", None)
    }


@app.get('/accounts', response_model=list[AccountOut])
async def list_accounts(
    session: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user),
):
    q = select(models.Account).where(models.Account.user_id == current_user.id)
    rows = (await session.execute(q)).scalars().all()
    return [
        AccountOut(
            id=r.id,
            user_id=r.user_id,
            currency=r.currency,
            balance=r.balance,
            iban=getattr(r, "iban", None)
        )
        for r in rows
    ]


@app.get("/orders", response_model=list[OrderOut])
async def list_my_orders(
    limit: int = 50, offset: int = 0,
    session: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user)
):
    my_accs = (await session.execute(
        select(models.Account.id).where(models.Account.user_id == current_user.id)
    )).scalars().all()
    if not my_accs:
        return []

    q = (select(models.Order)
         .where((models.Order.from_account.in_(my_accs)) | (models.Order.to_account.in_(my_accs)))
         .order_by(models.Order.created_at.desc())
         .limit(limit).offset(offset))
    orders = (await session.execute(q)).scalars().all()

    acc_ids = {o.from_account for o in orders} | {o.to_account for o in orders}
    if not acc_ids:
        return []
    acc_rows = (await session.execute(
        select(models.Account.id, models.Account.iban).where(models.Account.id.in_(acc_ids))
    )).all()
    ibans_by_id = {row.id: row.iban for row in acc_rows}

    return [_pack_order(o, ibans_by_id) for o in orders]


@app.get("/orders/{order_id}", response_model=OrderOut)
async def order_details(
    order_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user)
):
    o = (await session.execute(select(models.Order).where(models.Order.id == order_id))).scalar_one_or_none()
    if not o:
        raise HTTPException(status_code=404, detail="order not found")

    from_acc = await session.get(models.Account, o.from_account)
    to_acc = await session.get(models.Account, o.to_account)
    if not (
        (from_acc and str(from_acc.user_id) == str(current_user.id)) or
        (to_acc and str(to_acc.user_id) == str(current_user.id)) or
        current_user.is_admin
    ):
        raise HTTPException(status_code=403, detail="forbidden")

    ibans_by_id = {
        o.from_account: getattr(from_acc, "iban", None),
        o.to_account: getattr(to_acc, "iban", None),
    }
    return _pack_order(o, ibans_by_id)


@app.get("/admin/orders", response_model=list[OrderOut])
async def admin_orders(
    limit: int = 100, offset: int = 0,
    session: AsyncSession = Depends(get_session),
    current_user=Depends(get_current_user)
):
    if not current_user.is_admin:
        raise HTTPException(status_code=403, detail="admin only")

    q = (select(models.Order)
         .order_by(models.Order.created_at.desc())
         .limit(limit).offset(offset))
    orders = (await session.execute(q)).scalars().all()

    acc_ids = {o.from_account for o in orders} | {o.to_account for o in orders}
    if not acc_ids:
        return []
    acc_rows = (await session.execute(
        select(models.Account.id, models.Account.iban).where(models.Account.id.in_(acc_ids))
    )).all()
    ibans_by_id = {row.id: row.iban for row in acc_rows}

    return [_pack_order(o, ibans_by_id) for o in orders]