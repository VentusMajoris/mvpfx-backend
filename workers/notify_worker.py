import os
import json
import asyncio
import logging

from aio_pika import connect_robust, IncomingMessage
from app.logging_setup import setup_logging
setup_logging()
log = logging.getLogger("notify_worker")

try:
    from app import settings as _s
    RABBIT_URL = getattr(_s, "RABBIT_URL", os.getenv("RABBIT_URL", "amqp://guest:guest@localhost/"))
except Exception:
    RABBIT_URL = os.getenv("RABBIT_URL", "amqp://guest:guest@localhost/")


async def handle(msg: IncomingMessage):
    """Mock отправки email: просто выводит payload"""
    async with msg.process(ignore_processed=True):
        try:
            payload = json.loads(msg.body)
        except Exception:
            payload = {"raw": msg.body.decode("utf-8", "ignore")}
        log.info("mock_email_sent", extra={"payload": str(payload)})


async def main():
    conn = await connect_robust(RABBIT_URL)
    ch = await conn.channel()
    exch = await ch.declare_exchange("notifications", durable=True)
    q = await ch.declare_queue("notifications.email", durable=True)
    await q.bind(exch, routing_key="notifications.email")
    await q.consume(handle)
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())