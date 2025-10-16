import os
import json
import asyncio
import logging

from aio_pika import connect_robust, Message
from sqlalchemy import select, update

from app.db import AsyncSessionLocal
from app import models
from app.logging_setup import setup_logging, TRACE_ID

setup_logging()
logger = logging.getLogger("outbox_pusher")

# настройки с дефолтами
try:
    from app import settings as _s
    RABBIT_URL = getattr(_s, "RABBIT_URL", os.getenv("RABBIT_URL", "amqp://guest:guest@localhost/"))
except Exception:
    RABBIT_URL = os.getenv("RABBIT_URL", "amqp://guest:guest@localhost/")


async def push_once() -> int:
    """Публикует непросланные записи outbox в RabbitMQ и помечает их как published."""
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(models.Outbox)
            .where(models.Outbox.published == False)
            .order_by(models.Outbox.id)
            .limit(100)
        )
        rows = res.scalars().all()
        if not rows:
            return 0

        conn = await connect_robust(RABBIT_URL)
        async with conn:
            ch = await conn.channel()
            exch = await ch.declare_exchange("mvpfx", durable=True)

            for row in rows:
                body = row.payload or {"order_id": str(row.order_id)}
                if "order_id" not in body and row.order_id:
                    body["order_id"] = str(row.order_id)
                trace_id = body.get("trace_id") or f"outbox-{row.id}"

                msg = Message(
                    body=json.dumps(body).encode("utf-8"),
                    message_id=f"outbox-{row.id}",
                    headers={"trace_id": trace_id},
                    content_type="application/json",
                    delivery_mode=2,
                )

                token = TRACE_ID.set(trace_id)
                try:
                    await exch.publish(msg, routing_key="orders")
                    logger.info(
                        "outbox_published",
                        extra={"order_id": body.get("order_id"), "outbox_id": row.id},
                    )
                finally:
                    TRACE_ID.reset(token)

                await session.execute(
                    update(models.Outbox).where(models.Outbox.id == row.id).values(published=True)
                )

            await session.commit()

        logger.info("outbox_pushed", extra={"count": len(rows)})
        return len(rows)


async def main():
    """Запускает поллинг Outbox с backoff по активности."""
    while True:
        try:
            pushed = await push_once()
        except Exception:
            logger.exception("outbox_pusher_error")
            pushed = 0
        await asyncio.sleep(0.5 if pushed else 1.5)


if __name__ == "__main__":
    asyncio.run(main())