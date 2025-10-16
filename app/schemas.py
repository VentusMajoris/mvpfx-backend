from pydantic import BaseModel, root_validator
from typing import Optional, Union
from uuid import UUID
import datetime

class CreateOrder(BaseModel):
    from_account: Union[int, str]
    to_account: Union[int, str]
    amount_from: Optional[int] = None
    amount_to: Optional[int] = None
    idempotency_key: Optional[str] = None
    client_rate_ts: Optional[datetime.datetime] = None

    @root_validator
    def must_have_one_amount(cls, values):
        a_from = values.get('amount_from')
        a_to = values.get('amount_to')
        if not a_from and not a_to:
            raise ValueError('either amount_from or amount_to must be provided')
        return values

class OrderResponse(BaseModel):
    order_id: UUID
    status: str
    error: Optional[str] = None
    trace_id: Optional[str] = None

class OrderOut(BaseModel):
    order_id: UUID
    from_account: int
    to_account: int
    from_iban: Optional[str] = None
    to_iban: Optional[str] = None
    amount_from: int
    amount_to: int
    currency_from: str
    currency_to: str
    rate: float
    status: str
    error: Optional[str] = None
    created_at: datetime.datetime
    trace_id: Optional[str] = None

class OrderPreviewIn(BaseModel):
    from_account: str
    to_account: str
    amount_from: Optional[int] = None
    amount_to:   Optional[int] = None


class OrderPreviewOut(BaseModel):
    amount_from: int
    amount_to: int
    fee_in_from: int
    currency_from: str
    currency_to: str
    rate: float
    rate_last_updated: datetime.datetime


class RateRow(BaseModel):
    base_currency: str
    quote_currency: str
    rate: float
    last_updated: datetime.datetime

class AccountOut(BaseModel):
    id: int
    user_id: UUID
    currency: str
    balance: int
    iban: Optional[str] = None

class UserCreate(BaseModel):
    email: str
    password: str
    full_name: str        
    is_admin: bool = False

class Token(BaseModel):
    access_token: str
    token_type: str = 'bearer'

class TokenData(BaseModel):
    user_id: Optional[str] = None