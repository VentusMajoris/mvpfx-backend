# workers/order_worker.py
import os
import json
import asyncio
import logging
from datetime import datetime, timezone

from aio_pika import connect_robust, IncomingMessage, Message, Exchange
from sqlalchemy import select, update, delete

from app.db import AsyncSessionLocal
from app import models
from app.crud import _to_aware, get_or_create_system_account
from app.logging_setup import setup_logging

setup_logging()
logger = logging.getLogger("order_worker")


try:
    from app import settings as _s
    RABBIT_URL = getattr(_s, "RABBIT_URL", os.getenv("RABBIT_URL", "amqp://guest:guest@localhost/"))
    RATE_MAX_AGE_SECONDS = getattr(_s, "RATE_MAX_AGE_SECONDS", 60 * 100)
    MAX_RETRIES = getattr(_s, "MAX_RETRIES", 5)
    RETRY_SHORT_MS = getattr(_s, "RETRY_SHORT_MS", 5000)
    RETRY_LONG_MS = getattr(_s, "RETRY_LONG_MS", 30000)
except Exception:
    RABBIT_URL = os.getenv("RABBIT_URL", "amqp://guest:guest@localhost/")
    RATE_MAX_AGE_SECONDS = 60 * 100
    MAX_RETRIES = 5
    RETRY_SHORT_MS = 5000
    RETRY_LONG_MS = 30000

NOTIFICATIONS_EXCH: Exchange | None = None


def _with_trace(logger_: logging.Logger, trace_id: str) -> logging.LoggerAdapter:
    return logging.LoggerAdapter(logger_, {"trace_id": trace_id})


async def _republish_for_retry(channel, body: dict, headers: dict, retry: int):
    rk = "orders.retry.5s" if retry < 3 else "orders.retry.30s"
    msg = Message(
        body=json.dumps(body).encode("utf-8"),
        headers={**(headers or {}), "retry": retry},
        delivery_mode=2,
        content_type="application/json",
    )
    await channel.default_exchange.publish(msg, routing_key=rk)


async def handle_order(msg: IncomingMessage):
    """Consume order message, apply ledger updates, publish notification, handle retries."""
    async with msg.process(ignore_processed=True):
        try:
            payload = json.loads(msg.body)
        except Exception:
            payload = {}
        headers = msg.headers or {}
        trace_id = headers.get("trace_id") or payload.get("trace_id") or f"msg-{msg.delivery_tag}"
        log = _with_trace(logger, trace_id)

        retry = int(headers.get("retry") or 0)
        order_id = payload.get("order_id")
        message_id = msg.message_id or f"rabbit-{msg.delivery_tag}"

        async with AsyncSessionLocal() as session:
            # inbox dedupe
            try:
                await session.execute(models.Inbox.__table__.insert().values(message_id=message_id))
                await session.commit()
            except Exception:
                return

            async with session.begin():
                q = select(models.Order).where(models.Order.id == order_id).with_for_update()
                res = await session.execute(q)
                order = res.scalar_one_or_none()
                if not order:
                    log.info("order_not_found", extra={"order_id": order_id})
                    return
                if order.status not in ("created", "processing"):
                    return

                await session.execute(
                    update(models.Order).where(models.Order.id == order.id).values(status="processing")
                )

                now_utc = datetime.now(timezone.utc)
                if (now_utc - _to_aware(order.rate_updated_at)).total_seconds() > RATE_MAX_AGE_SECONDS:
                    if retry < MAX_RETRIES:
                        await session.execute(
                            update(models.Order)
                            .where(models.Order.id == order.id)
                            .values(error="rate stale - retrying")
                        )
                        await session.commit()
                        await _republish_for_retry(msg.channel, payload, {**headers, "trace_id": trace_id}, retry + 1)
                        log.info("order_retry_rate", extra={"order_id": str(order.id), "retry": retry + 1})
                        return
                    await session.execute(
                        update(models.Order)
                        .where(models.Order.id == order.id)
                        .values(status="failed", error="rate stale - max retries")
                    )
                    await session.execute(delete(models.Hold).where(models.Hold.order_id == order.id))
                    log.info("order_failed_rate", extra={"order_id": str(order.id)})
                    return

                fee_in_from = int(payload.get("fee_in_from") or 0)

                # ledger entries
                await session.execute(
                    models.Ledger.__table__.insert().values(
                        order_id=order.id,
                        account_id=order.from_account,
                        change=-(order.amount_from + fee_in_from),
                    )
                )
                await session.execute(
                    models.Ledger.__table__.insert().values(
                        order_id=order.id,
                        account_id=order.to_account,
                        change=order.amount_to,
                    )
                )
                fee_acc = await get_or_create_system_account(session, order.currency_from)
                await session.execute(
                    models.Ledger.__table__.insert().values(
                        order_id=order.id, account_id=fee_acc.id, change=fee_in_from
                    )
                )

                # balances
                await session.execute(
                    update(models.Account)
                    .where(models.Account.id == order.from_account)
                    .values(balance=models.Account.balance - (order.amount_from + fee_in_from))
                )
                await session.execute(
                    update(models.Account)
                    .where(models.Account.id == order.to_account)
                    .values(balance=models.Account.balance + order.amount_to)
                )
                await session.execute(
                    update(models.Account)
                    .where(models.Account.id == fee_acc.id)
                    .values(balance=models.Account.balance + fee_in_from)
                )

                await session.execute(delete(models.Hold).where(models.Hold.order_id == order.id))
                await session.execute(
                    update(models.Order).where(models.Order.id == order.id).values(status="completed", error=None)
                )
                log.info("order_completed", extra={"order_id": str(order.id)})


                notif = {
                    "type": "order_completed",
                    "order_id": str(order.id),
                    "to_account": order.to_account,
                    "amount_to": order.amount_to,
                    "currency_to": order.currency_to,
                    "trace_id": trace_id,
                }

                if NOTIFICATIONS_EXCH is not None:
                    await NOTIFICATIONS_EXCH.publish(
                        Message(
                            body=json.dumps(notif).encode("utf-8"),
                            content_type="application/json",
                            delivery_mode=2,
                            headers={"trace_id": trace_id},
                        ),
                        routing_key="notifications.email",
                    )
                else:
                    log.warning("notifications_exchange_not_initialized")


async def main():
    """Declare topology and run consumer with DLQ + retry queues."""
    global NOTIFICATIONS_EXCH

    conn = await connect_robust(RABBIT_URL)
    ch = await conn.channel()

    # main and DLX exchanges
    exch = await ch.declare_exchange("mvpfx", durable=True)
    dlx = await ch.declare_exchange("mvpfx.dlx", durable=True)

    # orders queue + binding
    q_orders = await ch.declare_queue(
        "orders",
        durable=True,
        arguments={
            "x-dead-letter-exchange": "mvpfx.dlx",
            "x-dead-letter-routing-key": "orders.dead",
        },
    )
    await q_orders.bind(exch, routing_key="orders")

    # retry queues
    await ch.declare_queue(
        "orders.retry.5s",
        durable=True,
        arguments={
            "x-message-ttl": RETRY_SHORT_MS,
            "x-dead-letter-exchange": "mvpfx",
            "x-dead-letter-routing-key": "orders",
        },
    )
    await ch.declare_queue(
        "orders.retry.30s",
        durable=True,
        arguments={
            "x-message-ttl": RETRY_LONG_MS,
            "x-dead-letter-exchange": "mvpfx",
            "x-dead-letter-routing-key": "orders",
        },
    )

    # DLQ
    q_dlq = await ch.declare_queue("orders.dlq", durable=True)
    await q_dlq.bind(dlx, routing_key="orders.dead")

    NOTIFICATIONS_EXCH = await ch.declare_exchange("notifications", durable=True)
    q_notif = await ch.declare_queue("notifications.email", durable=True)
    await q_notif.bind(NOTIFICATIONS_EXCH, routing_key="notifications.email")

    await q_orders.consume(handle_order)
    await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
