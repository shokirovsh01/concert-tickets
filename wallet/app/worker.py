"""Доставка webhook и закрытие неподтверждённых платежей.

Очередь лежит в PostgreSQL, поэтому после docker kill доставка продолжается.
"""
import asyncio
import logging

import httpx

from app import ledger

log = logging.getLogger("wallet")


class Worker:
    def __init__(self, pool, url, token):
        self.pool, self.url = pool, url
        self.wake = asyncio.Event()
        self.http = httpx.AsyncClient(headers={"X-Team-Token": token}, timeout=10)

    async def run(self):
        try:
            while True:
                self.wake.clear()
                try:
                    await self.expire()
                    await asyncio.gather(*(self.deliver(job) for job in await self.claim()))
                except Exception:
                    log.exception("worker iteration failed")
                try:
                    await asyncio.wait_for(self.wake.wait(), 1)
                except TimeoutError:
                    pass
        finally:
            await self.http.aclose()

    async def expire(self):
        for row in await self.pool.fetch("""
            SELECT payment_id, order_id FROM payments
            WHERE status='processing' AND expires_at<=clock_timestamp() LIMIT 100
        """):
            async with self.pool.acquire() as db, db.transaction():
                await ledger.expire(db, row["payment_id"], row["order_id"])

    async def claim(self):
        """Аренда на 30 секунд дольше таймаута запроса, повтор возможен только после сбоя."""
        return await self.pool.fetch("""
            UPDATE webhooks w SET tries=w.tries+1, next_at=clock_timestamp()+interval '30 seconds'
            FROM payments p
            WHERE p.payment_id=w.payment_id AND w.id IN (
                SELECT id FROM webhooks WHERE done_at IS NULL AND next_at<=clock_timestamp()
                ORDER BY next_at LIMIT 32 FOR UPDATE SKIP LOCKED)
            RETURNING w.id, w.tries, w.status, w.payment_id, p.order_id, p.amount,
                w.created_at<clock_timestamp()-interval '24 hours' AS old
        """)

    async def deliver(self, job):
        try:
            async with asyncio.timeout(10):
                reply = await self.http.post(self.url, json={
                    "payment_id": job["payment_id"], "order_id": str(job["order_id"]),
                    "amount": job["amount"], "status": job["status"]})
            code = reply.status_code
            result = str(code)
            # 404: брони больше нет. 409 и 422: получатель сверится через GET /payments.
            done = 200 <= code < 300 or code in (404, 409, 422)
        except (httpx.HTTPError, TimeoutError) as error:
            result, done = type(error).__name__, False
        log.info("webhook %s order=%s %s -> %s", job["payment_id"], job["order_id"],
                 job["status"], result)
        if job["old"] and not done:
            log.error("webhook %s is given up after 24 hours", job["payment_id"])
            done = True
        await self.pool.execute("""
            UPDATE webhooks SET last_result=$3, done_at=CASE WHEN $4 THEN clock_timestamp() END,
                next_at=clock_timestamp()+$5::int*interval '1 second'
            WHERE id=$1 AND tries=$2
        """, job["id"], job["tries"], result, done, min(60, 2 ** min(job["tries"], 6)))
