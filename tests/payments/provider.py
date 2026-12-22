"""Заглушка провайдера для локальных тестов. Настоящих денег здесь нет.

Формат ответов в ТЗ не описан, заглушка повторяет поля webhook. Поведение
меняет POST /_mode, полный список платежей отдаёт GET /_all.
"""
import asyncio
import itertools
import os
from random import random

import httpx
from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel

app = FastAPI()
TOKEN, WEBHOOK = os.environ["TEAM_TOKEN"], os.environ["WEBHOOK_URL"]
payments, numbers, background = {}, itertools.count(1), set()
requests = {"charges": 0, "refunds": 0}


class Mode(BaseModel):
    outcome: str = "succeeded"   # succeeded, failed или processing без завершения
    delay: float = 0.05          # пауза перед решением по платежу
    webhooks: int = 1            # сколько копий события доставить, 0 — потерять
    create: str = "ok"           # ok, lost (создан, ответ 500), reject, hang (создан, ответа нет)
    refund: str = "ok"           # ok или lost (возвращено, ответ 500)
    chaos: bool = False          # случайные сбои для нагрузочного теста


mode = Mode()


class Order(BaseModel):
    order_id: str
    amount: int


class Refund(BaseModel):
    payment_id: str


def check(token):
    if token != TOKEN:
        raise HTTPException(401)


async def settle(payment, rules):
    await asyncio.sleep(rules.delay * (3 * random() if rules.chaos else 1))
    if rules.outcome == "processing":
        return
    outcome = "failed" if rules.chaos and random() < 0.15 else rules.outcome
    payment["status"] = outcome
    event = dict(payment)
    copies = [0, 1, 1, 3][int(random() * 4)] if rules.chaos else rules.webhooks

    async def deliver(client):
        for _ in range(8):
            try:
                if (await client.post(WEBHOOK, json=event)).status_code < 500:
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)

    async with httpx.AsyncClient(headers={"X-Team-Token": TOKEN}, timeout=30) as client:
        await asyncio.gather(*(deliver(client) for _ in range(copies)))


@app.post("/_mode")
async def set_mode(body: Mode):
    global mode
    mode = body


@app.get("/_all")
async def everything():
    return {"payments": list(payments.values()), **requests}


@app.post("/payments", status_code=201)
async def create(body: Order, response: Response, x_team_token: str = Header("")):
    check(x_team_token)
    rules = mode
    requests["charges"] += 1
    if rules.create == "reject":
        raise HTTPException(400)
    payment = {"payment_id": f"p-{next(numbers)}", "order_id": body.order_id,
               "amount": body.amount, "status": "processing"}
    payments[payment["payment_id"]] = payment
    reply = dict(payment)
    task = asyncio.create_task(settle(payment, rules))
    background.add(task)
    task.add_done_callback(background.discard)
    if rules.create == "hang":
        await asyncio.sleep(60)
    if rules.create == "lost" or (rules.chaos and random() < 0.2):
        raise HTTPException(500)
    if rules.chaos:
        await asyncio.sleep(random() * 0.3)
    return reply


@app.get("/payments")
async def find(order_id: str, x_team_token: str = Header("")):
    check(x_team_token)
    return [p for p in payments.values() if p["order_id"] == order_id]


@app.post("/refunds", status_code=201)
async def refund(body: Refund, x_team_token: str = Header("")):
    check(x_team_token)
    requests["refunds"] += 1
    payment = payments.get(body.payment_id)
    if payment is None:
        raise HTTPException(404)
    if payment["status"] != "succeeded":
        raise HTTPException(409)
    payment["status"] = "refunded"
    if mode.refund == "lost" or (mode.chaos and random() < 0.2):
        raise HTTPException(500)
    return payment
