"""API для сервиса билетов: ровно то, что ждёт app/payments/client.py."""
import logging
from secrets import compare_digest
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import ledger

log = logging.getLogger("wallet")


def team(request: Request, x_team_token: str = Header("")):
    if not compare_digest(x_team_token.encode(), request.app.state.token):
        raise HTTPException(401)


router = APIRouter(dependencies=[Depends(team)], tags=["Сервис билетов"])


class Order(BaseModel):
    order_id: UUID
    amount: int = Field(strict=True)


class Refund(BaseModel):
    payment_id: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")


class Payment(BaseModel):
    payment_id: str
    order_id: UUID
    amount: int
    status: str


@router.post("/payments", status_code=201, response_model=Payment)
async def create_payment(body: Order, request: Request):
    if body.amount != ledger.PRICE:
        raise HTTPException(422, f"amount must be {ledger.PRICE}")
    state = request.app.state
    async with state.pool.acquire() as db, db.transaction():
        payment = await ledger.create(db, body.order_id, body.amount, state.ttl)
    state.worker.wake.set()
    log.info("payment %s order=%s %s", payment["payment_id"], body.order_id, payment["status"])
    return dict(payment)


@router.get("/payments", response_model=list[Payment])
async def list_payments(order_id: UUID, request: Request, response: Response):
    # Wait out an in-flight create before reporting an empty ledger. A later
    # concurrent create will serialize on the same lock and reuse the live payment.
    async with request.app.state.pool.acquire() as db, db.transaction():
        await ledger.lock_order(db, order_id)
        rows = await db.fetch(
            "SELECT * FROM payments WHERE order_id=$1 ORDER BY id", order_id)
    response.headers["Cache-Control"] = "no-store"
    if not rows:
        response.headers["X-Ritm-Can-Retry-Order"] = str(order_id)
    return [dict(row) for row in rows]


@router.post("/refunds", status_code=201, response_model=Payment)
async def refund_payment(body: Refund, request: Request):
    state = request.app.state
    try:
        async with state.pool.acquire() as db, db.transaction():
            payment = await ledger.refund(db, body.payment_id)
    except ledger.Rejected as error:
        raise HTTPException(409, error.code) from None
    if payment is None:
        raise HTTPException(404)
    state.worker.wake.set()
    log.info("refund %s order=%s", payment["payment_id"], payment["order_id"])
    return dict(payment)
