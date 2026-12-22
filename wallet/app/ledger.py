"""Движение денег. Каждая функция работает внутри транзакции вызывающего кода.

Порядок блокировок один для всех: сначала заказ, затем счёт. Сети здесь нет.
"""
from uuid import UUID

PRICE = 100
MAX_BALANCE = 1_000_000


class Rejected(Exception):
    """Операция невозможна, ничего не изменилось. Код уходит в интерфейс."""

    def __init__(self, code, **details):
        super().__init__(code)
        self.code, self.details = code, details


async def lock_order(db, order_id: UUID):
    await db.execute("SELECT pg_advisory_xact_lock(hashtextextended($1::uuid::text, 0))", order_id)


async def move(db, account_id, kind, amount, payment_id=None, request_id=None):
    """Меняет баланс и пишет историю. None, если денег не хватает."""
    balance = await db.fetchval("""
        UPDATE accounts SET balance=balance+$2::bigint WHERE id=$1 AND balance+$2::bigint>=0
        RETURNING balance
    """, account_id, amount)
    if balance is None:
        return None
    await db.execute("""
        INSERT INTO transactions(account_id,kind,amount,balance_after,payment_id,request_id)
        VALUES ($1,$2,$3,$4,$5,$6)
    """, account_id, kind, amount, balance, payment_id, request_id)
    return balance


async def finish(db, payment_id, status, reason=None):
    await db.execute("UPDATE payments SET status=$2, reason=$3 WHERE payment_id=$1",
                     payment_id, status, reason)
    await db.execute("INSERT INTO webhooks(payment_id,status) VALUES ($1,$2)", payment_id, status)


async def top_up(db, account_id, amount, request_id):
    """Повтор с тем же request_id возвращает прежний результат."""
    balance = await db.fetchval("SELECT balance FROM accounts WHERE id=$1 FOR UPDATE", account_id)
    known = await db.fetchrow(
        "SELECT amount FROM transactions WHERE account_id=$1 AND request_id=$2",
        account_id, request_id)
    if known:
        if known["amount"] != amount:
            raise Rejected("request_reused")
        return balance
    if balance + amount > MAX_BALANCE:
        raise Rejected("balance_limit")
    return await move(db, account_id, "topup", amount, request_id=request_id)


async def charge(db, payment, approval):
    """Списывает по согласию владельца. Не хватило денег — платёж failed."""
    payment_id = payment["payment_id"]
    await db.execute("UPDATE payments SET account_id=$2, seat_id=$3 WHERE payment_id=$1",
                     payment_id, approval["account_id"], approval["seat_id"])
    paid = await move(db, approval["account_id"], "charge", -payment["amount"], payment_id)
    if paid is None:
        await finish(db, payment_id, "failed", "insufficient_funds")
    else:
        await finish(db, payment_id, "succeeded")


async def live_payment(db, order_id):
    return await db.fetchrow("""
        SELECT * FROM payments WHERE order_id=$1 AND status IN ('processing','succeeded')
    """, order_id)


async def create(db, order_id: UUID, amount: int, ttl: int):
    """Повторный запрос за ту же бронь возвращает тот же платёж."""
    await lock_order(db, order_id)
    payment = await live_payment(db, order_id)
    if payment:
        return payment
    payment = await db.fetchrow("""
        INSERT INTO payments(order_id,amount,expires_at)
        VALUES ($1,$2,clock_timestamp()+$3::int*interval '1 second') RETURNING *
    """, order_id, amount, ttl)
    approval = await db.fetchrow(
        "SELECT * FROM approvals WHERE order_id=$1 AND expires_at>clock_timestamp()", order_id)
    if approval:
        await charge(db, payment, approval)
    return payment  # как в ТЗ: ответ на создание всегда processing, итог придёт webhook


async def approve(db, account_id, order_id: UUID, seat_id: int, until):
    """Владелец согласился оплатить бронь. True, если платёж уже завершён."""
    await lock_order(db, order_id)
    payment = await live_payment(db, order_id)
    if payment and payment["status"] == "succeeded":
        if payment["account_id"] != account_id:
            raise Rejected("paid_by_other")
        return True
    balance = await db.fetchval("SELECT balance FROM accounts WHERE id=$1 FOR UPDATE", account_id)
    if balance < PRICE:
        raise Rejected("insufficient_funds", missing=PRICE - balance)
    approval = await db.fetchrow("""
        INSERT INTO approvals(order_id,account_id,seat_id,expires_at)
        SELECT $1::uuid,$2::uuid,$3::int,$4::timestamptz WHERE $4::timestamptz>clock_timestamp()
        ON CONFLICT (order_id) DO UPDATE SET account_id=excluded.account_id,
            seat_id=excluded.seat_id, expires_at=excluded.expires_at
        RETURNING *
    """, order_id, account_id, seat_id, until)
    if approval is None:
        raise Rejected("booking_expired")
    if payment:
        await charge(db, payment, approval)
    return bool(payment)


async def refund(db, payment_id: str):
    """Полный возврат. None — платежа нет, повтор возвращает тот же результат."""
    order_id = await db.fetchval("SELECT order_id FROM payments WHERE payment_id=$1", payment_id)
    if order_id is None:
        return None
    await lock_order(db, order_id)
    payment = await db.fetchrow("SELECT * FROM payments WHERE payment_id=$1", payment_id)
    if payment["status"] == "refunded":
        return payment
    if payment["status"] != "succeeded":
        raise Rejected("not_refundable")
    await move(db, payment["account_id"], "refund", payment["amount"], payment_id)
    await finish(db, payment_id, "refunded")
    # Новое списание за эту бронь потребует нового согласия.
    await db.execute("DELETE FROM approvals WHERE order_id=$1", order_id)
    return await db.fetchrow("SELECT * FROM payments WHERE payment_id=$1", payment_id)


async def expire(db, payment_id: str, order_id: UUID):
    """Владелец так и не подтвердил платёж. Денег не списывали."""
    await lock_order(db, order_id)
    if await db.fetchval("""
        SELECT true FROM payments
        WHERE payment_id=$1 AND status='processing' AND expires_at<=clock_timestamp()
    """, payment_id):
        await finish(db, payment_id, "failed", "not_confirmed")
