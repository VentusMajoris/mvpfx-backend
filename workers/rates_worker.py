import os
import asyncio
import logging
import httpx
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert
from app.db import AsyncSessionLocal
from app import models
from app.logging_setup import setup_logging
setup_logging()
log = logging.getLogger("rates_worker")

try:
    from app import settings as _s
    RATES_API = getattr(_s, "RATES_API", os.getenv("RATES_API", "https://open.er-api.com/v6/latest/{base}"))
    RATES_INTERVAL_SECONDS = getattr(_s, "RATES_INTERVAL_SECONDS", int(os.getenv("RATES_INTERVAL_SECONDS", "3600")))
    PAIRS = getattr(_s, "PAIRS", None)
except Exception:
    RATES_API = os.getenv("RATES_API", "https://open.er-api.com/v6/latest/{base}")
    RATES_INTERVAL_SECONDS = int(os.getenv("RATES_INTERVAL_SECONDS", "3600"))
    PAIRS = None

# пары по дефолту, если нет в settings
if not PAIRS:
    PAIRS = [
        ("KZT", "KZT"), ("KZT", "USD"), ("KZT", "EUR"), ("KZT", "RUB"),
        ("USD", "KZT"), ("USD", "USD"), ("USD", "EUR"), ("USD", "RUB"),
        ("EUR", "KZT"), ("EUR", "USD"), ("EUR", "EUR"), ("EUR", "RUB"),
        ("RUB", "KZT"), ("RUB", "USD"), ("RUB", "EUR"), ("RUB", "RUB"),
    ]

BASES = sorted({b for b, _ in PAIRS})


async def _fetch_base_rates(client: httpx.AsyncClient, base: str, symbols: list[str]) -> dict[str, float]:
    url = RATES_API.format(base=base)
    r = await client.get(url, timeout=20.0)
    r.raise_for_status()
    data = r.json()
    if data.get("result") != "success":
        raise RuntimeError(data)
    rates = data.get("rates", {})
    return {s: float(rates[s]) for s in symbols if s in rates}


async def fetch_and_upsert():
    """Fetch rates for configured pairs and upsert them into DB."""
    async with AsyncSessionLocal() as session, httpx.AsyncClient() as client:
        now = datetime.now(timezone.utc)

        need_by_base: dict[str, set[str]] = {}
        for b, q in PAIRS:
            need_by_base.setdefault(b, set()).add(q)

        got: dict[tuple[str, str], float] = {}
        for base, quotes in need_by_base.items():
            rates = await _fetch_base_rates(client, base, sorted(quotes))
            for q in quotes:
                if q in rates:
                    got[(base, q)] = float(rates[q])

        def _inv(p: tuple[str, str]) -> tuple[str, str]:
            return p[1], p[0]

        for b, q in list(got.keys()):
            ib, iq = _inv((b, q))
            if (ib, iq) in {(p[0], p[1]) for p in PAIRS} and (ib, iq) not in got and got[(b, q)]:
                got[(ib, iq)] = 1.0 / got[(b, q)]

        table = models.Rate.__table__
        rows = [
            dict(
                base_currency=b,
                quote_currency=q,
                rate=rate,
                last_updated=now,
                source="er-api",
            )
            for (b, q), rate in got.items()
        ]
        if rows:
            stmt = pg_insert(table).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=[table.c.base_currency, table.c.quote_currency],
                set_={
                    "rate": stmt.excluded.rate,
                    "last_updated": stmt.excluded.last_updated,
                    "source": stmt.excluded.source,
                },
            )
            await session.execute(stmt)
            await session.commit()
            log.info("rates_upserted", extra={"count": len(rows)})


async def loop():
    """Periodic rates updater loop."""
    while True:
        try:
            await fetch_and_upsert()
        except Exception:
            log.exception("rates_update_failed")
        await asyncio.sleep(RATES_INTERVAL_SECONDS)


if __name__ == "__main__":
    asyncio.run(loop())