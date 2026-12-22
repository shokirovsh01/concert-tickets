"""API интерфейса кошелька: вход, баланс, пополнение, история и оплата брони."""
import asyncio
import hashlib
import hmac
from datetime import datetime, timezone
from secrets import token_bytes, token_urlsafe
from urllib.parse import parse_qs
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app import ledger
from app.tickets import Unavailable

SESSION_DAYS = 14
ORDER_COOKIE = "wallet_order"


def same_origin(request: Request):
    """Соседний поддомен считается same-site, поэтому одного SameSite мало."""
    if request.method != "GET" and request.headers.get("origin") != request.app.state.origin:
        raise HTTPException(403, "wrong_origin")


router = APIRouter(prefix="/api", dependencies=[Depends(same_origin)], tags=["Интерфейс"])
handoff = APIRouter(tags=["Интерфейс"])


class Credentials(BaseModel):
    login: str = Field(pattern=r"^[A-Za-z0-9_.\-]{3,32}$")
    password: str = Field(min_length=8, max_length=128)


class TopUp(BaseModel):
    amount: int = Field(strict=True, ge=1, le=10_000)
    request_id: UUID


class OrderRef(BaseModel):
    order_id: UUID


def scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)


def hash_password(password):
    salt = token_bytes(16)
    return salt.hex() + "$" + scrypt(password, salt).hex()


def verify(password, stored):
    salt, expected = stored.split("$")
    return hmac.compare_digest(scrypt(password, bytes.fromhex(salt)).hex(), expected)


DUMMY = hash_password("no such account")


def digest(token):
    return hashlib.sha256(token.encode()).digest()


def session_cookie(state):
    return "__Host-wallet" if state.secure else "wallet_session"


async def optional_account(request: Request):
    state = request.app.state
    token = request.cookies.get(session_cookie(state))
    return token and await state.pool.fetchrow("""
        SELECT a.id, a.login, a.balance FROM sessions s JOIN accounts a ON a.id=s.account_id
        WHERE s.token_hash=$1 AND s.expires_at>clock_timestamp()
    """, digest(token))


async def account(found=Depends(optional_account)):
    if not found:
        raise HTTPException(401, "login_required")
    return found


async def open_session(db, state, response, account_id):
    token = token_urlsafe(32)
    await db.execute("DELETE FROM sessions WHERE expires_at<=clock_timestamp()")
    await db.execute("""
        INSERT INTO sessions VALUES ($1,$2,clock_timestamp()+$3::int*interval '1 day')
    """, digest(token), account_id, SESSION_DAYS)
    response.set_cookie(session_cookie(state), token, max_age=SESSION_DAYS * 86400, path="/",
                        httponly=True, secure=state.secure, samesite="lax")


@router.post("/register", status_code=201)
async def register(body: Credentials, request: Request, response: Response):
    state = request.app.state
    password_hash = await asyncio.to_thread(hash_password, body.password)
    async with state.pool.acquire() as db, db.transaction():
        account_id = await db.fetchval("""
            INSERT INTO accounts(login,password_hash) VALUES ($1,$2)
            ON CONFLICT (login) DO NOTHING RETURNING id
        """, body.login.lower(), password_hash)
        if account_id is None:
            raise HTTPException(409, "login_taken")
        await open_session(db, state, response, account_id)
    return {"ok": True}


@router.post("/login")
async def login(body: Credentials, request: Request, response: Response):
    state = request.app.state
    row = await state.pool.fetchrow("""
        SELECT id, password_hash, locked_until>clock_timestamp() AS locked
        FROM accounts WHERE login=$1
    """, body.login.lower())
    if row and row["locked"]:
        raise HTTPException(429, "too_many_attempts")
    # Для неизвестного логина считаем такой же хеш, чтобы время ответа его не выдавало.
    valid = await asyncio.to_thread(verify, body.password, row["password_hash"] if row else DUMMY)
    if not row or not valid:
        if row:
            await state.pool.execute("""
                UPDATE accounts SET failed_logins=(failed_logins+1)%10, locked_until=
                    CASE WHEN failed_logins>=9 THEN clock_timestamp()+interval '5 minutes' END
                WHERE id=$1
            """, row["id"])
        raise HTTPException(401, "wrong_credentials")
    async with state.pool.acquire() as db, db.transaction():
        await db.execute("UPDATE accounts SET failed_logins=0, locked_until=NULL WHERE id=$1",
                         row["id"])
        await open_session(db, state, response, row["id"])
    return {"ok": True}


@router.post("/logout")
async def logout(request: Request, response: Response):
    state = request.app.state
    token = request.cookies.get(session_cookie(state))
    if token:
        await state.pool.execute("DELETE FROM sessions WHERE token_hash=$1", digest(token))
    response.delete_cookie(session_cookie(state), path="/", secure=state.secure, httponly=True)
    response.delete_cookie(ORDER_COOKIE, path="/")
    return {"ok": True}


def remember_order(state, response, order_id):
    response.set_cookie(ORDER_COOKIE, str(order_id), max_age=3600, path="/", httponly=True,
                        secure=state.secure, samesite="lax")


@router.get("/state")
async def wallet_state(request: Request, response: Response, me=Depends(optional_account)):
    """Всё для экрана одним запросом. Место и время берутся у сервиса билетов."""
    state, order = request.app.state, None
    try:
        order_id = UUID(request.cookies.get(ORDER_COOKIE, ""))
    except ValueError:
        order_id = None
    if order_id:
        try:
            order = await state.tickets.booking(order_id)
        except Unavailable:
            order = {"id": order_id, "status": "unavailable"}
        if order is None:
            response.delete_cookie(ORDER_COOKIE, path="/")
        else:
            payment = await state.pool.fetchrow("""
                SELECT payment_id, status, reason, account_id FROM payments
                WHERE order_id=$1 ORDER BY id DESC LIMIT 1
            """, order_id)
            order["payment"] = payment and {
                "payment_id": payment["payment_id"], "status": payment["status"],
                "reason": payment["reason"],
                "mine": bool(me) and payment["account_id"] == me["id"]}
    return {"account": me and {"login": me["login"], "balance": me["balance"],
                               "card": f"{me['id'].int % 10000:04d}"},
            "order": order, "price": ledger.PRICE, "tickets_url": state.tickets_url,
            "server_time": datetime.now(timezone.utc)}


@router.get("/transactions")
async def transactions(request: Request, before: int | None = Query(None, ge=1, lt=2 ** 63),
                       limit: int = Query(20, ge=1, le=100), me=Depends(account)):
    rows = await request.app.state.pool.fetch("""
        SELECT t.id, t.kind, t.amount, t.balance_after, t.created_at, p.seat_id
        FROM transactions t LEFT JOIN payments p USING (payment_id)
        WHERE t.account_id=$1 AND ($2::bigint IS NULL OR t.id<$2) ORDER BY t.id DESC LIMIT $3
    """, me["id"], before, limit)
    return [dict(row) for row in rows]


def rejected(error):
    return HTTPException(409, {"code": error.code, **error.details})


@router.post("/topups", status_code=201)
async def top_up(body: TopUp, request: Request, me=Depends(account)):
    try:
        async with request.app.state.pool.acquire() as db, db.transaction():
            balance = await ledger.top_up(db, me["id"], body.amount, body.request_id)
    except ledger.Rejected as error:
        raise rejected(error) from None
    return {"balance": balance}


async def find_booking(state, order_id):
    try:
        booking = await state.tickets.booking(order_id)
    except Unavailable:
        raise HTTPException(502, "tickets_unavailable") from None
    if booking is None:
        raise HTTPException(404, "booking_not_found")
    return booking


@router.put("/order")
async def choose_order(body: OrderRef, request: Request, response: Response):
    await find_booking(request.app.state, body.order_id)
    remember_order(request.app.state, response, body.order_id)
    return {"ok": True}


@router.delete("/order")
async def forget_order(response: Response):
    response.delete_cookie(ORDER_COOKIE, path="/")
    return {"ok": True}


@router.post("/pay", status_code=202)
async def pay(body: OrderRef, request: Request, me=Depends(account)):
    """Согласие владельца на одно списание за одну бронь.

    Если сервис билетов уже создал платёж, деньги списываются сразу. Иначе
    просим его начать оплату, и списание пройдёт внутри его POST /payments.
    """
    state = request.app.state
    booking = await find_booking(state, body.order_id)
    if booking["status"] == "paid":
        raise HTTPException(409, {"code": "already_paid"})
    if booking["status"] != "held":
        raise HTTPException(409, {"code": "booking_expired"})
    try:
        async with state.pool.acquire() as db, db.transaction():
            done = await ledger.approve(db, me["id"], body.order_id, booking["seat_id"],
                                        booking["expires_at"])
    except ledger.Rejected as error:
        raise rejected(error) from None
    state.worker.wake.set()
    if not done:
        try:
            code = await state.tickets.pay(body.order_id)
        except Unavailable:
            return {"status": "waiting"}  # запрос мог дойти, согласие остаётся в силе
        if code != 202:
            await state.pool.execute("""
                DELETE FROM approvals WHERE order_id=$1 AND account_id=$2
            """, body.order_id, me["id"])
            raise HTTPException(409, {"code": "payments_disabled" if code == 503
                                      else "booking_expired"})
    return {"status": "waiting"}


@handoff.post("/connect", status_code=303)
async def connect(request: Request):
    """Переход с сайта билетов формой: номер брони идёт в теле, а не в ссылке.

    Только показывает бронь. Деньги спишутся после кнопки владельца.
    """
    state = request.app.state
    if request.headers.get("origin") != state.tickets_origin:
        raise HTTPException(403, "wrong_origin")
    reply = RedirectResponse("/", 303)
    try:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > 1000:
                raise ValueError
        order_id = UUID(parse_qs(body.decode("ascii"))["order_id"][0])
    except (KeyError, ValueError):
        return reply
    remember_order(state, reply, order_id)
    return reply
