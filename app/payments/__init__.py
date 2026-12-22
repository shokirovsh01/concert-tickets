"""Модуль оплаты. Напарнику нужны только router и payments_lifespan."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from app.payments.client import ProviderClient
from app.payments.routes import router
from app.payments.worker import Worker

__all__ = ["router", "payments_lifespan"]


@asynccontextmanager
async def payments_lifespan(app):
    """Войти после создания app.state.pool и таблицы bookings."""
    log = logging.getLogger("payments")
    log.setLevel(logging.INFO)
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
    async with app.state.pool.acquire() as db, db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(74001)")
        await db.execute(Path(__file__).with_name("schema.sql").read_text("utf-8"))
    app.state.payments = None
    url = os.getenv("PAYMENT_URL", "").strip()
    if not url:
        log.warning("PAYMENT_URL is empty, payments are disabled")
        yield
        return
    provider = ProviderClient(url, app.state.token.decode())
    app.state.payments = worker = Worker(app.state.pool, provider)
    task = asyncio.create_task(worker.run())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await provider.close()
