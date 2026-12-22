import json
import logging
from secrets import compare_digest
from uuid import UUID

from asyncpg import UniqueViolationError
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from typing import Literal

from app.payments import store
from app.payments.client import Payment

log = logging.getLogger("payments")
router = APIRouter()


class PaymentEvent(BaseModel):
    payment_id: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00]+$")
    order_id: str
    amount: int = Field(strict=True)
    status: Literal["processing", "succeeded", "failed", "refunded"]


@router.post("/bookings/{id}/pay", status_code=202)
async def pay(id: UUID, request: Request):
    from app.main import booking  # формат брони задаёт модуль напарника

    state = request.app.state
    if state.payments is None:
        raise HTTPException(503, "PAYMENT_URL is not configured")
    async with state.pool.acquire() as db, db.transaction():
        started = await store.start(db, id)
    if started is None:
        raise HTTPException(404)
    if not started:
        raise HTTPException(409)
    state.payments.wake.set()
    return await booking(id)


@router.post("/webhooks/payment", openapi_extra={"requestBody": {"required": True, "content": {
    "application/json": {"schema": PaymentEvent.model_json_schema()}}}})
async def payment_webhook(request: Request):
    # Токен проверяем раньше тела, чтобы чужой запрос всегда получал 401.
    state = request.app.state
    if not compare_digest(request.headers.get("X-Team-Token", "").encode(), state.token):
        log.warning("webhook -> 401")
        raise HTTPException(401)
    try:
        event = PaymentEvent.model_validate(await request.json())
    except (ValueError, ValidationError):
        log.warning("webhook -> 422")
        raise HTTPException(422, "Invalid payment event") from None
    code = await _accept(state, event)
    log.info("webhook %s -> %s", json.dumps(event.model_dump())[:500], code)
    if code != 200:
        raise HTTPException(code)
    return {"ok": True}


async def _accept(state, event):
    try:
        order_id = UUID(event.order_id)
    except ValueError:
        return 404
    payment = Payment(event.payment_id, order_id, event.amount, event.status)
    try:
        async with state.pool.acquire() as db, db.transaction():
            if not await store.record(db, order_id, payment, from_webhook=True):
                return 404
    except (store.Mismatch, UniqueViolationError):
        return 409  # расхождение разберёт сверка с GET /payments
    if state.payments is not None:
        state.payments.wake.set()
    return 200
