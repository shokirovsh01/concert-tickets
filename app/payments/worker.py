"""Фоновая отправка, сверка и возвраты.

Очередь лежит в PostgreSQL, поэтому после docker kill работа продолжается с того
же места. Запросы в сеть идут между транзакциями, без удержания блокировок.
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.payments import store
from app.payments.client import NotSent, OutcomeUnknown, Payment, Refused

log = logging.getLogger("payments")
SLOTS = 16


def backoff(job):
    if datetime.now(timezone.utc) - job["created_at"] > timedelta(minutes=10):
        return 60
    return min(15, 2 ** min(job["tries"], 4))


class Worker:
    def __init__(self, pool, provider):
        self.pool, self.provider = pool, provider
        self.wake = asyncio.Event()

    async def claim(self, limit):
        """Берёт задачи в аренду на 30 секунд, это больше таймаута одного запроса."""
        async with self.pool.acquire() as db, db.transaction():
            await db.execute("SELECT pg_advisory_xact_lock_shared(74001)")
            return await db.fetch("""
                UPDATE payments SET tries=tries+1,
                    next_action_at=clock_timestamp()+interval '30 seconds'
                WHERE id IN (
                    SELECT id FROM payments
                    WHERE state IN ('queued','unknown','processing','refund_pending')
                      AND next_action_at<=clock_timestamp()
                    ORDER BY next_action_at LIMIT $1 FOR UPDATE SKIP LOCKED)
                RETURNING *
            """, limit)

    async def run(self):
        tasks = set()

        def finished(task):
            tasks.discard(task)
            self.wake.set()

        try:
            while True:
                self.wake.clear()
                free, jobs = SLOTS - len(tasks), []
                try:
                    if free:
                        jobs = await self.claim(free)
                except Exception:
                    log.exception("cannot read the payment queue")
                for job in jobs:
                    task = asyncio.create_task(self.handle(job))
                    tasks.add(task)
                    task.add_done_callback(finished)
                try:
                    await asyncio.wait_for(self.wake.wait(), 1)
                except TimeoutError:
                    pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def handle(self, job):
        try:
            if job["state"] == "queued":
                await self.charge(job)
            elif job["state"] == "refund_pending":
                await self.refund(job)
            else:
                await self.reconcile(job)
        except (NotSent, OutcomeUnknown, Refused) as error:
            log.warning("payment job %s: %s %s", job["id"], type(error).__name__, error)
        except Exception:
            log.exception("payment job %s failed", job["id"])
        try:
            # tries защищает от устаревшего исполнителя: новую аренду он не тронет.
            await self.pool.execute("""
                UPDATE payments SET next_action_at=clock_timestamp()+$3::int*interval '1 second'
                WHERE id=$1 AND tries=$2
            """, job["id"], job["tries"], backoff(job))
        except Exception:
            log.exception("payment job %s keeps its lease", job["id"])

    async def save(self, booking_id, payment, attempt=None):
        async with self.pool.acquire() as db, db.transaction():
            await store.record(db, booking_id, payment, attempt)

    async def charge(self, job):
        async with self.pool.acquire() as db, db.transaction():
            if not await store.begin_charge(db, job):
                return
        try:
            payment_id = await self.provider.create(job["booking_id"], job["amount"])
        except (NotSent, Refused) as error:
            state = "queued" if isinstance(error, NotSent) else "failed"
            async with self.pool.acquire() as db, db.transaction():
                await store.charge_not_created(db, job, state)
            raise
        await self.save(job["booking_id"], Payment(
            payment_id, job["booking_id"], job["amount"], "processing"), job["id"])

    async def reconcile(self, job):
        """Пустой список сам по себе не разрешает повторное списание."""
        payments, retry = await self.provider.lookup(job["booking_id"])
        if retry and job["state"] == "unknown" and job["payment_id"] is None:
            # Reuse the original attempt. begin_charge checks the hold again.
            async with self.pool.acquire() as db, db.transaction():
                await store.charge_not_created(db, job, "queued")
        for payment in payments:
            await self.save(job["booking_id"], payment)

    async def refund(self, job):
        if job["tries"] > 1:  # прошлый запрос мог сработать, сначала узнаём факт
            await self.reconcile(job)
        if not await self.pool.fetchval("""
            UPDATE payments SET next_action_at=clock_timestamp()+interval '30 seconds'
            WHERE id=$1 AND tries=$2 AND state='refund_pending' RETURNING true
        """, job["id"], job["tries"]):
            return
        await self.provider.refund(job["payment_id"])
        await self.save(job["booking_id"], Payment(
            job["payment_id"], job["booking_id"], job["amount"], "refunded"))
