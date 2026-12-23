"""Сквозные тесты кошелька с настоящим сервисом билетов. Запуск: wallet/tests/run.sh."""
import asyncio
import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from app.payments.client import OutcomeUnknown, Payment, ProviderClient, Refused

WALLET, TICKETS = "http://wallet:8000", "http://tickets:8000"
TOKEN = {"X-Team-Token": os.environ["TEAM_TOKEN"]}
team = httpx.Client(base_url=WALLET, headers=TOKEN, timeout=30,
                    limits=httpx.Limits(max_connections=100))
tickets = httpx.Client(base_url=TICKETS, timeout=30, limits=httpx.Limits(max_connections=100))


class User:
    def __init__(self, balance=0):
        self.http = httpx.Client(base_url=WALLET, headers={"Origin": WALLET}, timeout=30,
                                 limits=httpx.Limits(max_connections=100))
        reply = self.http.post("/api/guest")
        assert reply.status_code == 200, reply.text
        self.login = self.state()["account"]["login"]
        if balance:
            assert self.top_up(balance).status_code == 201

    def top_up(self, amount, request_id=None):
        return self.http.post("/api/topups", json={
            "amount": amount, "request_id": str(request_id or uuid4())})

    def state(self):
        return self.http.get("/api/state").json()

    @property
    def balance(self):
        return self.state()["account"]["balance"]

    def history(self):
        return [(t["kind"], t["amount"]) for t in self.http.get("/api/transactions?limit=100").json()]

    def pay(self, booking):
        return self.http.post("/api/pay", json={"order_id": booking["id"]})


def reset(hold=60, seats=60):
    assert tickets.post("/test/reset", json={"seats": seats, "hold_seconds": hold},
                        headers=TOKEN).status_code == 200


def book(seat=1):
    reply = tickets.post("/bookings", json={"seat_id": seat})
    assert reply.status_code == 201, reply.text
    return reply.json()


def status(booking):
    return tickets.get(f"/bookings/{booking['id']}").json()["status"]


def payments(booking):
    return team.get("/payments", params={"order_id": booking["id"]}).json()


def statuses(booking):
    return [p["status"] for p in payments(booking)]


def wait(check, expected, seconds=25):
    until = time.monotonic() + seconds
    while (value := check()) != expected:
        assert time.monotonic() < until, f"{value!r} != {expected!r}"
        time.sleep(0.05)


# Пополнение и баланс

def test_top_up_and_history():
    user = User()
    assert user.balance == 0
    assert user.top_up(150).json() == {"balance": 150}
    assert user.top_up(50).json() == {"balance": 200}
    assert user.history() == [("topup", 50), ("topup", 150)]


@pytest.mark.parametrize("amount", [0, -5, 10_001, 1.5, "100", None])
def test_bad_top_up_is_rejected(amount):
    user = User()
    assert user.top_up(amount).status_code == 422
    assert user.balance == 0


def test_repeated_top_up_request_counts_once():
    user, request_id = User(), uuid4()
    with ThreadPoolExecutor(20) as pool:
        replies = list(pool.map(lambda _: user.top_up(70, request_id), range(20)))
    assert {r.status_code for r in replies} == {201}
    assert user.balance == 70 and user.history() == [("topup", 70)]
    assert user.top_up(71, request_id).status_code == 409


def test_parallel_top_ups_are_all_counted():
    user = User()
    with ThreadPoolExecutor(40) as pool:
        codes = Counter(pool.map(lambda _: user.top_up(3).status_code, range(100)))
    assert codes == {201: 100} and user.balance == 300


# Покупка через сервис билетов

def test_purchase_from_wallet():
    reset()
    user, booking = User(250), book(15)
    assert user.http.put("/api/order", json={"order_id": booking["id"]}).status_code == 200
    order = user.state()["order"]
    assert (order["seat_id"], order["status"]) == (15, "held")
    assert order["expires_at"][:19] == booking["expires_at"][:19]
    assert user.pay(booking).status_code == 202
    wait(lambda: status(booking), "paid")
    assert user.balance == 150 and statuses(booking) == ["succeeded"]
    assert user.history()[0] == ("charge", -100)
    order = user.state()["order"]
    assert order["status"] == "paid" and order["payment"]["mine"] and order["valid_until"]
    ticket = tickets.get(f"/bookings/{booking['id']}/ticket").json()
    assert ticket["status"] == "active"


def test_purchase_started_on_tickets_site():
    reset()
    user, booking = User(100), book()
    assert tickets.post(f"/bookings/{booking['id']}/pay").status_code == 202
    wait(lambda: statuses(booking), ["processing"])
    assert user.balance == 100, "без согласия владельца деньги не списываются"
    assert user.pay(booking).status_code == 202
    wait(lambda: status(booking), "paid")
    assert user.balance == 0 and statuses(booking) == ["succeeded"]


def test_unconfirmed_payment_fails_and_can_be_repeated():
    reset()
    user, booking = User(100), book()
    tickets.post(f"/bookings/{booking['id']}/pay")
    wait(lambda: statuses(booking), ["failed"])  # PAYMENT_TTL_SECONDS=6
    assert user.balance == 100 and status(booking) == "held"

    def retry():  # сервис билетов примет новую попытку после webhook failed
        user.pay(booking)
        return status(booking)
    wait(retry, "paid")
    assert user.balance == 0 and statuses(booking) == ["failed", "succeeded"]


def test_insufficient_balance_then_top_up():
    reset()
    user, booking = User(60), book()
    reply = user.pay(booking)
    assert reply.status_code == 409
    assert reply.json()["detail"] == {"code": "insufficient_funds", "missing": 40}
    assert user.balance == 60 and payments(booking) == [] and status(booking) == "held"
    user.top_up(40)
    assert user.pay(booking).status_code == 202
    wait(lambda: status(booking), "paid")
    assert user.balance == 0


def test_repeated_and_parallel_pay_charges_once():
    reset()
    user, booking = User(1000), book()
    with ThreadPoolExecutor(50) as pool:
        codes = Counter(pool.map(lambda _: user.pay(booking).status_code, range(50)))
    assert set(codes) <= {202, 409}, codes
    wait(lambda: status(booking), "paid")
    assert user.pay(booking).status_code == 409
    assert user.balance == 900 and statuses(booking) == ["succeeded"]


def test_two_wallets_pay_one_booking():
    reset()
    users, booking = [User(100), User(100)], book()
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(lambda n: users[n % 2].pay(booking), range(20)))
    wait(lambda: status(booking), "paid")
    assert sorted(u.balance for u in users) == [0, 100]
    assert statuses(booking) == ["succeeded"]


def test_parallel_bookings_never_overdraw():
    reset()
    user = User(500)
    bookings = [book(n) for n in range(1, 21)]
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(user.pay, bookings))
    wait(lambda: Counter(status(b) for b in bookings)["paid"], 5)
    time.sleep(2)
    assert Counter(status(b) for b in bookings) == {"paid": 5, "held": 15}
    assert user.balance == 0
    assert Counter(s for b in bookings for s in statuses(b))["succeeded"] == 5


def test_late_payment_is_refunded_by_tickets():
    """Списание прошло после конца брони: сервис билетов сам требует возврат."""
    reset(hold=1)
    user, booking = User(100), book()
    wait(lambda: status(booking), "expired")

    # Кошелёк такого согласия не примет, поэтому задержку имитируем записью в базу.
    async def allow_late():
        db = await asyncpg.connect(os.environ["WALLET_DB"])
        await db.execute("""
            INSERT INTO approvals SELECT $1,id,1,clock_timestamp()+interval '1 minute'
            FROM accounts WHERE login=$2
        """, UUID(booking["id"]), user.login)
        await db.close()
    asyncio.run(allow_late())
    order = {"order_id": booking["id"], "amount": 100}
    assert team.post("/payments", json=order).status_code == 201
    wait(lambda: status(booking), "refunded")
    assert user.balance == 100 and statuses(booking) == ["refunded"]
    assert user.history() == [("refund", 100), ("charge", -100), ("topup", 100)]


def test_expired_booking_is_not_charged():
    reset(hold=1)
    user, booking = User(100), book()
    wait(lambda: status(booking), "expired")
    reply = user.pay(booking)
    assert reply.status_code == 409 and reply.json()["detail"]["code"] == "booking_expired"
    assert user.balance == 100 and payments(booking) == []


# Возвраты

def test_refund_returns_money_once():
    reset()
    user, booking = User(100), book()
    user.pay(booking)
    wait(lambda: status(booking), "paid")
    body = {"payment_id": payments(booking)[0]["payment_id"]}
    with ThreadPoolExecutor(20) as pool:
        replies = list(pool.map(lambda _: team.post("/refunds", json=body), range(20)))
    assert {(r.status_code, r.json()["status"]) for r in replies} == {(201, "refunded")}
    assert user.balance == 100
    assert user.history() == [("refund", 100), ("charge", -100), ("topup", 100)]


def test_refund_errors():
    order = {"order_id": str(uuid4()), "amount": 100}
    payment = team.post("/payments", json=order).json()
    assert team.post("/refunds", json={"payment_id": payment["payment_id"]}).status_code == 409
    assert team.post("/refunds", json={"payment_id": "w-unknown"}).status_code == 404


# Совместимость с app/payments/client.py без изменений

def test_existing_client_understands_wallet():
    async def scenario():
        client = ProviderClient(WALLET, os.environ["TEAM_TOKEN"])
        order = uuid4()
        try:
            assert await client.list(order) == []
            ids = {await client.create(order, 100) for _ in range(3)}
            assert len(ids) == 1, "повторный запрос возвращает тот же платёж"
            assert await client.list(order) == [Payment(ids.pop(), order, 100, "processing")]
            with pytest.raises(Refused):
                await client.create(uuid4(), 99)
            with pytest.raises(Refused):
                await client.refund("w-unknown")
        finally:
            await client.close()
        stranger = ProviderClient(WALLET, "wrong")
        with pytest.raises(Refused):
            await stranger.create(uuid4(), 100)
        await stranger.close()
    asyncio.run(scenario())


def test_create_response_format():
    order = {"order_id": str(uuid4()), "amount": 100}
    reply = team.post("/payments", json=order)
    assert reply.status_code == 201
    body = reply.json()
    assert set(body) == {"payment_id", "order_id", "amount", "status"}
    assert body["order_id"] == order["order_id"] and body["status"] == "processing"
    assert payments({"id": order["order_id"]}) == [body]


def test_parallel_create_makes_one_payment():
    order = {"order_id": str(uuid4()), "amount": 100}
    with ThreadPoolExecutor(30) as pool:
        replies = list(pool.map(lambda _: team.post("/payments", json=order), range(60)))
    assert {r.status_code for r in replies} == {201}
    assert len({r.json()["payment_id"] for r in replies}) == 1


# Доступ

@pytest.mark.parametrize("method,path,kwargs", [
    ("POST", "/payments", {"json": {"order_id": str(uuid4()), "amount": 100}}),
    ("GET", "/payments", {"params": {"order_id": str(uuid4())}}),
    ("POST", "/refunds", {"json": {"payment_id": "x"}}),
])
def test_team_token_is_required(method, path, kwargs):
    for headers in ({}, {"X-Team-Token": "wrong"}):
        assert httpx.request(method, WALLET + path, headers=headers, **kwargs).status_code == 401


def test_account_access():
    user = User(100)
    stranger = httpx.Client(base_url=WALLET, headers={"Origin": WALLET})
    assert stranger.get("/api/transactions").status_code == 401
    assert stranger.post("/api/pay", json={"order_id": str(uuid4())}).status_code == 401
    # Чужой сайт, в том числе соседний поддомен, не может действовать от имени владельца.
    for origin in ("http://tickets:8000", "null", ""):
        assert user.http.post("/api/topups", headers={"Origin": origin}, json={
            "amount": 1, "request_id": str(uuid4())}).status_code == 403
    assert user.balance == 100
    stranger.cookies.set("wallet_session", "invalid")
    assert stranger.get("/api/transactions").status_code == 401


def test_guest_isolation_and_resume():
    first, second = User(125), User(10)
    assert first.login != second.login
    assert first.http.post("/api/guest").status_code == 200
    assert first.balance == 125 and second.balance == 10
    for path in ("login", "logout", "register"):
        assert first.http.post("/api/" + path).status_code == 404


def test_handoff_from_tickets_site():
    reset()
    booking = book(7)
    browser = httpx.Client(base_url=WALLET)
    body = {"order_id": booking["id"]}
    assert browser.post("/connect", data=body, headers={"Origin": "http://evil"}).status_code == 403
    reply = browser.post("/connect", data=body, headers={"Origin": TICKETS})
    assert reply.status_code == 303 and reply.headers["location"] == "/"
    assert booking["id"] not in str(reply.headers["location"])
    order = browser.get("/api/state").json()["order"]
    assert order["seat_id"] == 7 and UUID(order["id"]) == UUID(booking["id"])


def test_page_and_static():
    page = httpx.get(WALLET + "/")
    assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]
    for path in re.findall(r'(?:href|src)="(/static/[^"]+)"', page.text):
        assert httpx.get(WALLET + path).status_code == 200, path


def test_wallet_crash_before_create_commit():
    """Ticket API sent a request, but the wallet died before persisting it."""
    reset()
    user, booking = User(200), book()

    async def interrupted():
        db = await asyncpg.connect(os.environ["TICKETS_DB"])
        try:
            await db.execute("""
                INSERT INTO payments(booking_id,amount,state,tries,next_action_at)
                VALUES ($1,100,'unknown',1,now()+interval '1 second')
            """, UUID(booking["id"]))
        finally:
            await db.close()

    asyncio.run(interrupted())
    assert user.pay(booking).status_code == 202
    wait(lambda: status(booking), "paid")
    assert statuses(booking) == ["succeeded"]
    assert user.balance == 100
