"""Переходы платежа. Каждая функция работает внутри транзакции вызывающего кода.

Порядок блокировок общий с модулем броней: общий замок сброса, место, бронь
(их берёт lock_booking), затем строки payments. Сети здесь нет.
"""
import logging
from uuid import UUID

from app.bookings import lock_booking, mark_paid, mark_refunded
from app.payments.client import Payment

log = logging.getLogger("payments")
PRICE = 100
ACTIVE = ("queued", "unknown", "processing")


class Mismatch(Exception):
    """Событие противоречит журналу: чужой заказ или другая сумма."""


async def start(db, booking_id: UUID):
    """None — брони нет, False — платить нельзя, True — попытка есть."""
    booking = await lock_booking(db, booking_id)
    if booking is None:
        return None
    if booking.status != "held":
        return False
    # Блокировка брони держит параллельные /pay в очереди, второй увидит попытку первого.
    if not await db.fetchval("""
        SELECT true FROM payments WHERE booking_id=$1 AND state=ANY($2::text[]) LIMIT 1
    """, booking_id, ACTIVE):
        await db.execute("INSERT INTO payments(booking_id,amount,state) VALUES ($1,$2,'queued')",
                         booking_id, PRICE)
    return True


async def begin_charge(db, job):
    """Фиксирует намерение ДО запроса. После сбоя такая попытка идёт на сверку."""
    booking = await lock_booking(db, job["booking_id"])
    if booking is None:
        return False
    state = "unknown" if booking.status == "held" else "failed"
    changed = await db.fetchval("""
        UPDATE payments SET state=$3, next_action_at=clock_timestamp()+interval '30 seconds'
        WHERE id=$1 AND state='queued' AND tries=$2 RETURNING true
    """, job["id"], job["tries"], state)
    return bool(changed) and state == "unknown"


async def charge_not_created(db, job, state):
    """Провайдер точно не создал платёж: queued повторит запрос, failed закроет попытку."""
    if await lock_booking(db, job["booking_id"]):
        await db.execute("""
            UPDATE payments SET state=$2 WHERE id=$1 AND state='unknown' AND payment_id IS NULL AND tries=$3
        """, job["id"], state, job["tries"])


async def record(db, booking_id: UUID, payment: Payment, attempt=None, from_webhook=False):
    """Учитывает сведения провайдера. Повтор и устаревшее событие ничего не меняют.

    Возвращает False, если брони нет.
    """
    if await lock_booking(db, booking_id) is None:
        return False
    rows = await db.fetch("SELECT * FROM payments WHERE booking_id=$1 ORDER BY id FOR UPDATE",
                          booking_id)
    row = next((r for r in rows if r["payment_id"] == payment.payment_id), None)
    if from_webhook and payment.amount != (row["amount"] if row else PRICE):
        raise Mismatch("amount")
    if row is None:
        if await db.fetchval("SELECT true FROM payments WHERE payment_id=$1", payment.payment_id):
            raise Mismatch("payment belongs to another order")
        # Webhook может обогнать ответ на POST, тогда у нашей попытки ещё нет номера.
        mine = next((r for r in rows if r["state"] == "unknown" and r["payment_id"] is None
                     and attempt in (None, r["id"])), None)
        if mine:
            row = await db.fetchrow("UPDATE payments SET payment_id=$2 WHERE id=$1 RETURNING *",
                                    mine["id"], payment.payment_id)
        else:
            log.warning("untracked payment %r for order %s", payment.payment_id, booking_id)
            row = await db.fetchrow("""
                INSERT INTO payments(booking_id,amount,state,payment_id,extra)
                VALUES ($1,$2,'processing',$3,true) RETURNING *
            """, booking_id, PRICE, payment.payment_id)
    elif attempt not in (None, row["id"]):
        # На новый запрос вернули уже известный платёж, отдельного списания нет.
        await db.execute("""
            UPDATE payments SET state='failed'
            WHERE id=$1 AND state='unknown' AND payment_id IS NULL
        """, attempt)
    await _apply(db, booking_id, row, payment)
    return True


async def _apply(db, booking_id, row, payment):
    before, new = row["state"], None
    if payment.status == "processing" and before == "unknown":
        new = "processing"
    elif payment.status == "failed" and before in ACTIVE:
        new = "failed"
    elif payment.status == "succeeded" and before in (*ACTIVE, "failed"):
        # mark_paid сам проверит владельца и срок по часам базы под блокировкой.
        # False: бронь истекла или уже оплачена другим платежом, деньги надо вернуть.
        sold = payment.amount == row["amount"] and await mark_paid(db, booking_id)
        new = "succeeded" if sold else "refund_pending"
    elif payment.status == "refunded" and before != "refunded":
        if before == "succeeded":
            log.error("provider refunded a sold booking %s", booking_id)
        new = "refunded"
    if new is None:
        return
    await db.execute("""
        UPDATE payments SET state=$2, tries=CASE WHEN $2='refund_pending' THEN 0 ELSE tries END,
            next_action_at=clock_timestamp()
                + CASE WHEN $2='processing' THEN interval '3 seconds' ELSE interval '0' END
        WHERE id=$1
    """, row["id"], new)
    log.info("payment %r order=%s %s -> %s", payment.payment_id, booking_id, before, new)
    if new == "refunded" and not await db.fetchval("""
        SELECT true FROM payments WHERE booking_id=$1 AND state='refund_pending' LIMIT 1
    """, booking_id):
        await mark_refunded(db, booking_id)  # меняет только истёкшую старую бронь
