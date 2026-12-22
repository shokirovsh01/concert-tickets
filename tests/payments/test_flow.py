"""Сквозные тесты: настоящие API и PostgreSQL, заглушка вместо провайдера.

Запускать только через tests/payments/run.sh, тесты сбрасывают данные.
"""
import os
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from random import randint
from uuid import uuid4

import httpx
import pytest

TOKEN = {"X-Team-Token": os.environ["TEAM_TOKEN"]}
api = httpx.Client(base_url="http://api:8000", timeout=30, limits=httpx.Limits(max_connections=100))
bank = httpx.Client(base_url="http://provider:9000", timeout=30, headers=TOKEN)


def reset(seats=5, hold=60, **mode):
    bank.post("/_mode", json=mode).raise_for_status()
    body = {"seats": seats, "hold_seconds": hold}
    assert api.post("/test/reset", json=body, headers=TOKEN).status_code == 200


def book(seat=1):
    reply = api.post("/bookings", json={"seat_id": seat})
    assert reply.status_code == 201, reply.text
    return reply.json()


def pay(booking, code=202):
    reply = api.post(f"/bookings/{booking['id']}/pay")
    assert reply.status_code == code, reply.text
    return reply


def status(booking):
    return api.get(f"/bookings/{booking['id']}").json()["status"]


def seat(number=1):
    return api.get("/seats").json()[number - 1]["status"]


def charges(booking):
    return bank.get("/payments", params={"order_id": booking["id"]}).json()


def wait(check, expected, seconds=25):
    until = time.monotonic() + seconds
    while (value := check()) != expected:
        assert time.monotonic() < until, f"{value!r} != {expected!r}"
        time.sleep(0.05)


def hook(booking, payment_id, state="succeeded", amount=100, headers=TOKEN):
    return api.post("/webhooks/payment", headers=headers, json={
        "payment_id": payment_id, "order_id": booking["id"], "amount": amount,
        "status": state}).status_code


def test_purchase_and_response_format():
    reset()
    booking = book()
    body = pay(booking).json()
    assert body == booking
    wait(lambda: status(booking), "paid")
    assert seat() == "sold"
    pay(booking, 409)
    pay({"id": str(uuid4())}, 404)
    assert [p["status"] for p in charges(booking)] == ["succeeded"]


def test_parallel_pay_charges_once():
    reset(delay=1)
    booking = book()
    with ThreadPoolExecutor(50) as pool:
        codes = Counter(pool.map(
            lambda _: api.post(f"/bookings/{booking['id']}/pay").status_code, range(50)))
    assert codes == {202: 50}
    wait(lambda: status(booking), "paid")
    assert len(charges(booking)) == 1


def test_webhook_answers():
    reset(outcome="processing")
    booking = book()
    pay(booking)
    wait(lambda: len(charges(booking)), 1)
    number = charges(booking)[0]["payment_id"]
    assert hook(booking, number, headers={}) == 401
    assert hook(booking, number, headers={"X-Team-Token": "wrong"}) == 401
    assert api.post("/webhooks/payment", json={}).status_code == 401
    assert hook({"id": str(uuid4())}, number) == 404
    assert hook({"id": "not-a-uuid"}, number) == 404
    assert hook(booking, number, amount=1) == 409
    assert status(booking) == "held"
    with ThreadPoolExecutor(20) as pool:
        assert set(pool.map(lambda _: hook(booking, number), range(20))) == {200}
    assert status(booking) == "paid"
    # Перестановка: старые события после успеха ничего не отменяют.
    assert hook(booking, number, "failed") == 200
    assert hook(booking, number, "processing") == 200
    assert status(booking) == "paid"
    other = book(2)
    assert hook(other, number) == 409
    assert status(other) == "held"


def test_failed_allows_retry_and_old_event_is_harmless():
    reset(outcome="failed")
    booking = book()
    pay(booking)
    wait(lambda: [p["status"] for p in charges(booking)], ["failed"])
    first = charges(booking)[0]["payment_id"]
    assert hook(booking, first, "failed") == 200
    assert status(booking) == "held"
    bank.post("/_mode", json={"outcome": "processing"})
    pay(booking)
    wait(lambda: len(charges(booking)), 2)
    assert hook(booking, first, "failed") == 200  # опоздавший дубль первой попытки
    pay(booking)
    time.sleep(1)
    assert len(charges(booking)) == 2  # вторая попытка всё ещё активна
    assert hook(booking, charges(booking)[1]["payment_id"]) == 200
    assert status(booking) == "paid"


def test_refused_payment_can_be_retried():
    reset(create="reject")
    booking = book()
    pay(booking)
    time.sleep(1)
    bank.post("/_mode", json={})
    pay(booking)
    wait(lambda: status(booking), "paid")
    assert len(charges(booking)) == 1


@pytest.mark.parametrize("create", ["lost", "hang"])
def test_unknown_result_is_reconciled_without_second_charge(create):
    """Ответа нет и webhook потерян: помогает только GET /payments."""
    reset(create=create, webhooks=0)
    booking = book()
    pay(booking)
    wait(lambda: status(booking), "paid", 30)
    assert len(charges(booking)) == 1


def test_missed_webhook():
    reset(webhooks=0)
    booking = book()
    pay(booking)
    wait(lambda: status(booking), "paid")


@pytest.mark.parametrize("refund", ["ok", "lost"])
def test_late_money_is_refunded_and_next_buyer_is_safe(refund):
    reset(hold=2, delay=3, refund=refund)
    old = book()
    pay(old)
    wait(lambda: status(old), "expired")
    pay(old, 409)
    new = book()  # то же место купил другой человек
    wait(lambda: status(old), "refunded")
    assert [p["status"] for p in charges(old)] == ["refunded"]
    assert charges(new) == []
    assert status(new) in ("held", "expired")


def test_late_money_is_refunded_even_if_seat_is_free():
    reset(hold=1, delay=2)
    booking = book()
    pay(booking)
    wait(lambda: status(booking), "refunded")
    assert seat() == "free"


def test_second_charge_for_sold_booking_is_refunded():
    """Провайдер списал дважды: лишнее возвращаем, билет остаётся."""
    reset()
    booking = book()
    pay(booking)
    wait(lambda: status(booking), "paid")
    extra = bank.post("/payments", json={"order_id": booking["id"], "amount": 100}).json()
    wait(lambda: sorted(p["status"] for p in charges(booking)), ["refunded", "succeeded"])
    assert next(p for p in charges(booking) if p["status"] == "refunded") \
        ["payment_id"] == extra["payment_id"]
    assert status(booking) == "paid"


def test_reset_during_payment():
    reset(delay=1)
    old = book()
    pay(old)
    wait(lambda: len(charges(old)), 1)
    reset()
    new = book()
    assert hook(old, charges(old)[0]["payment_id"]) == 404
    time.sleep(1.5)
    assert status(new) == "held" and new["id"] != old["id"]


def test_chaos_converges():
    """100 мест, гонка за бронь, сбои сети, потери и дубли webhook."""
    reset(seats=100, hold=6, chaos=True, delay=1)

    def customer(_):
        reply = api.post("/bookings", json={"seat_id": randint(1, 100)})
        assert reply.status_code in (201, 409)
        if reply.status_code == 409:
            return None
        booking = reply.json()
        for _ in range(3):
            assert api.post(f"/bookings/{booking['id']}/pay").status_code in (202, 409)
        return booking

    with ThreadPoolExecutor(60) as pool:
        mine = [b for b in pool.map(customer, range(400)) if b]
    assert len(mine) > 50

    def broken():
        live = Counter(p["order_id"] for p in bank.get("/_all").json()["payments"]
                       if p["status"] == "succeeded")
        states = {b["id"]: status(b) for b in mine}
        return [i for i, s in states.items() if s == "held" or live[i] != (s == "paid")]

    wait(broken, [], 60)
    print(Counter(status(b) for b in mine))
