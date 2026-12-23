import os
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from urllib.parse import urlsplit
from uuid import UUID

import asyncpg
from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, PositiveInt

from app.bookings import RENTAL_SECONDS, release_elapsed
from app.payments import payments_lifespan, router as payments_router


class Seat(BaseModel):
    seat_id: int
    guest_id: UUID | None = None


class Reset(BaseModel):
    seats: PositiveInt
    hold_seconds: PositiveInt


async def seed(db, count, seconds):
    await db.execute("INSERT INTO settings(seconds) VALUES ($1)", seconds)
    await db.execute("INSERT INTO seats SELECT generate_series(1,$1::int)", count)


@asynccontextmanager
async def lifespan(app):
    app.state.token = os.environ["TEAM_TOKEN"].encode()
    if not app.state.token.strip():
        raise RuntimeError("Missing TEAM_TOKEN")
    app.state.wallet_url = os.getenv("WALLET_URL", "").strip()
    if app.state.wallet_url:
        target = urlsplit(app.state.wallet_url)
        local = target.hostname in ("localhost", "127.0.0.1", "::1")
        if not target.hostname or target.username is not None or not (
            target.scheme == "https" or (local and target.scheme == "http")
        ):
            raise ValueError("WALLET_URL requires HTTPS or a local development URL")
    async with asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2,
                                   max_size=20, server_settings={"timezone":"UTC"}) as pool:
        async with pool.acquire() as db, db.transaction():
            await db.execute("SELECT pg_advisory_xact_lock(74001)")
            await db.execute("""
                CREATE TABLE IF NOT EXISTS settings (
                    singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
                    seconds integer NOT NULL CHECK(seconds>0));
                CREATE TABLE IF NOT EXISTS seats(id integer PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS bookings(
                    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                    seat_id integer NOT NULL REFERENCES seats(id),
                    status text NOT NULL CHECK(status IN ('held','paid','expired','refunded')),
                    expires_at timestamptz NOT NULL);
                ALTER TABLE bookings
                    ADD COLUMN IF NOT EXISTS guest_id uuid,
                    ADD COLUMN IF NOT EXISTS paid_at timestamptz,
                    ADD COLUMN IF NOT EXISTS rental_ends_at timestamptz,
                    ADD COLUMN IF NOT EXISTS released_at timestamptz;
                CREATE UNIQUE INDEX IF NOT EXISTS seat_owner_active ON bookings(seat_id)
                    WHERE released_at IS NULL AND status IN ('held','paid');
                CREATE INDEX IF NOT EXISTS guest_bookings ON bookings(guest_id, status)
                    WHERE guest_id IS NOT NULL;
                DROP INDEX IF EXISTS seat_owner;
            """)
            if not await db.fetchval("SELECT seconds FROM settings"):
                await seed(db, 100, int(os.getenv("HOLD_SECONDS","300")))
        app.state.pool = pool
        async with payments_lifespan(app):
            yield


app = FastAPI(lifespan=lifespan)
app.include_router(payments_router)
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")


@app.get("/", include_in_schema=False)
async def concert_page():
    return FileResponse(
        Path(__file__).with_name("index.html"),
        media_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/payment-status", include_in_schema=False)
async def payment_status():
    return {"enabled": app.state.payments is not None,
            "wallet": app.state.wallet_url.rstrip("/")}


@app.get("/wallet", include_in_schema=False)
async def wallet():
    # Only the operator can configure a destination. Never forward booking IDs.
    if app.state.wallet_url:
        return RedirectResponse(
            app.state.wallet_url, status_code=302,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
    return await concert_page()


def serialize(row):
    return {**dict(row), "id": str(row["id"]),
            "expires_at": row["expires_at"].isoformat().replace("+00:00","Z")}


def booking_response(row, response):
    # HTTP Date is rounded to whole seconds. Use the database's clock for the timer.
    data = serialize(row)
    now = data.pop("server_time")
    if response is not None:
        response.headers["X-Server-Time"] = now.isoformat()
        response.headers["Cache-Control"] = "no-store"
    return data


@app.get("/seats")
async def seats(response: Response):
    response.headers["X-Rental-Seconds"] = str(RENTAL_SECONDS)
    response.headers["Cache-Control"] = "no-store"
    rows = await app.state.pool.fetch("""
        SELECT s.id, CASE
            WHEN b.status='paid' AND (b.rental_ends_at IS NULL
                OR b.rental_ends_at>statement_timestamp()) THEN 'sold'
            WHEN b.status='held' AND b.expires_at>statement_timestamp() THEN 'held'
            ELSE 'free' END AS status
        FROM seats s LEFT JOIN bookings b ON b.seat_id=s.id AND b.status IN ('held','paid')
            AND b.released_at IS NULL
        ORDER BY s.id
    """)
    return [dict(row) for row in rows]


@app.post("/bookings", status_code=201)
async def reserve(body: Seat, response: Response = None):
    async with app.state.pool.acquire() as db, db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock_shared(74001)")
        if body.guest_id:
            # Serialize reservations from different tabs even for different seats.
            await db.execute("SELECT pg_advisory_xact_lock(hashtextextended($1::uuid::text, 1))",
                             body.guest_id)
            if await db.fetchval("""
                SELECT EXISTS(SELECT FROM bookings WHERE guest_id=$1 AND status='held'
                              AND expires_at>clock_timestamp())
            """, body.guest_id):
                raise HTTPException(409, "active_booking")
        if not 1 <= body.seat_id <= 2147483647 or not await db.fetchval(
            "SELECT true FROM seats WHERE id=$1 FOR UPDATE", body.seat_id
        ):
            raise HTTPException(404)
        await release_elapsed(db, body.seat_id)
        row = await db.fetchrow("""
            INSERT INTO bookings(seat_id,status,expires_at,guest_id)
            SELECT $1::int,'held',clock_timestamp()+seconds*interval '1 second',$2::uuid FROM settings
            ON CONFLICT (seat_id) WHERE released_at IS NULL AND status IN ('held','paid')
            DO NOTHING
            RETURNING id,seat_id,status,expires_at,clock_timestamp() AS server_time
        """, body.seat_id, body.guest_id)
        if row is None:
            raise HTTPException(409)
        return booking_response(row, response)


@app.get("/my-bookings")
async def my_bookings(response: Response, x_guest_id: UUID = Header()):
    response.headers["Cache-Control"] = "no-store"
    return [serialize(row) for row in await app.state.pool.fetch("""
        SELECT id,seat_id,status,expires_at,rental_ends_at AS valid_until
        FROM bookings WHERE guest_id=$1 AND released_at IS NULL AND
            ((status='held' AND expires_at>statement_timestamp()) OR
             (status='paid' AND (rental_ends_at IS NULL OR rental_ends_at>statement_timestamp())))
        ORDER BY paid_at, id
    """, x_guest_id)]


@app.get("/bookings/{id}")
async def booking(id: UUID, response: Response = None):
    row = await app.state.pool.fetchrow("""
        SELECT id,seat_id,expires_at,statement_timestamp() AS server_time,
            CASE WHEN status='held' AND expires_at<=statement_timestamp()
                 THEN 'expired' ELSE status END AS status
        FROM bookings WHERE id=$1
    """, id)
    if not row:
        raise HTTPException(404)
    return booking_response(row, response)


@app.get("/bookings/{id}/ticket")
async def ticket(id: UUID):
    """A paid booking remains paid even after the ticket stops granting access."""
    row = await app.state.pool.fetchrow("""
        SELECT seat_id, paid_at, rental_ends_at AS valid_until,
               statement_timestamp() AS server_time,
               CASE WHEN rental_ends_at <= statement_timestamp() THEN 'ended'
                    ELSE 'active' END AS status
        FROM bookings WHERE id=$1 AND status='paid'
    """, id)
    if not row:
        raise HTTPException(404)
    return dict(row)


@app.post("/test/reset")
async def reset(body: Reset, x_team_token: str = Header("")):
    if not compare_digest(x_team_token.encode(), app.state.token):
        raise HTTPException(401)
    async with app.state.pool.acquire() as db, db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(74001)")
        await db.execute("DELETE FROM bookings; DELETE FROM seats; DELETE FROM settings")
        await seed(db, body.seats, body.hold_seconds)
    return {"ok": True}
