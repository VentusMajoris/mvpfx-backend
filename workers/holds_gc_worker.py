import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import delete
from app.db import AsyncSessionLocal
from app import models
from app.logging_setup import setup_logging
setup_logging()
logger = logging.getLogger("holds_gc")


async def sweep_once():
    """Удаляет протухшие холды"""
    async with AsyncSessionLocal() as session:
        now = datetime.now(timezone.utc)
        res = await session.execute(
            delete(models.Hold).where(
                models.Hold.expires_at != None,
                models.Hold.expires_at < now
            ).returning(models.Hold.id)
        )
        deleted = len(res.fetchall())
        if deleted:
            logger.info("holds_gc_deleted", extra={"count": deleted})
        await session.commit()


async def main():
    while True:
        try:
            await sweep_once()
        except Exception:
            logger.exception("holds_gc_error")
        await asyncio.sleep(10)


if __name__ == "__main__":
    asyncio.run(main())