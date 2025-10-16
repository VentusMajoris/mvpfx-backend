from pathlib import Path
from dotenv import load_dotenv
import os
from decimal import Decimal

# загружаем .env, если он есть рядом с корнем проекта
ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

APP_NAME = os.getenv("APP_NAME", "mvpfx-api")

# БД и Rabbit
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://dev:dev@localhost:5432/mvpfx")
RABBIT_URL   = os.getenv("RABBIT_URL", "amqp://guest:guest@localhost/")

# очереди
EXCHANGE_ORDERS = os.getenv("EXCHANGE_ORDERS", "mvpfx")
EXCHANGE_DLX    = os.getenv("EXCHANGE_DLX", "mvpfx.dlx")
QUEUE_ORDERS    = os.getenv("QUEUE_ORDERS", "orders")
QUEUE_RETRY_5S  = os.getenv("QUEUE_RETRY_5S", "orders.retry.5s")
QUEUE_RETRY_30S = os.getenv("QUEUE_RETRY_30S", "orders.retry.30s")
QUEUE_DLQ       = os.getenv("QUEUE_DLQ", "orders.dlq")
RK_DEAD         = os.getenv("RK_DEAD", "orders.dead")

# Ретрaи
RETRY_MAX = int(os.getenv("RETRY_MAX", "5"))
RETRY_TTL_5S_MS = int(os.getenv("RETRY_TTL_5S_MS", "5000"))
RETRY_TTL_30S_MS = int(os.getenv("RETRY_TTL_30S_MS", "30000"))

# Бизнес-параметры
FEE_PERCENT = Decimal(os.getenv("FEE_PERCENT", "0.01"))                 # 1%
HOLD_TTL_SECONDS = int(os.getenv("HOLD_TTL_SECONDS", "300"))            # 5 минут
RATE_MAX_AGE_SECONDS = int(os.getenv("RATE_MAX_AGE_SECONDS", "60000")) 

# Сидинг
DEFAULT_CURRENCIES = os.getenv("DEFAULT_CURRENCIES", "KZT,USD,EUR,RUB").split(",")
SEED_RATES = [
    # base, quote, rate
    ("USD", "KZT", float(os.getenv("SEED_RATE_USD_KZT", "520.0"))),
    ("EUR", "KZT", float(os.getenv("SEED_RATE_EUR_KZT", "540.0"))),
    ("RUB", "KZT", float(os.getenv("SEED_RATE_RUB_KZT", "5.5"))),
    ("USD", "EUR", float(os.getenv("SEED_RATE_USD_EUR", "0.94"))),
    ("EUR", "USD", float(os.getenv("SEED_RATE_EUR_USD", "1.06"))),
]

# Суперпользователь для демо
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@ex.com")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "123")
ADMIN_FULL_NAME = os.getenv("ADMIN_FULL_NAME", "Админ Админович")