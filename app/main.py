import os
from contextlib import asynccontextmanager
from pathlib import Path
from secrets import compare_digest
from uuid import UUID

import asyncpg
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, PositiveInt


class Seat(BaseModel):
    seat_id: int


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
                CREATE UNIQUE INDEX IF NOT EXISTS seat_owner ON bookings(seat_id)
                    WHERE status IN ('held','paid');
            """)
            if not await db.fetchval("SELECT seconds FROM settings"):
                await seed(db, 100, int(os.getenv("HOLD_SECONDS","300")))
        app.state.pool = pool
        yield


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")


@app.get("/", include_in_schema=False)
async def concert_page():
    return FileResponse(
        Path(__file__).with_name("index.html"),
        media_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )


def serialize(row):
    return {**dict(row), "id": str(row["id"]),
            "expires_at": row["expires_at"].isoformat().replace("+00:00","Z")}


@app.get("/seats")
async def seats():
    rows = await app.state.pool.fetch("""
        SELECT s.id, CASE WHEN b.status='paid' THEN 'sold'
            WHEN b.expires_at>statement_timestamp() THEN 'held' ELSE 'free' END AS status
        FROM seats s LEFT JOIN bookings b ON b.seat_id=s.id AND b.status IN ('held','paid')
        ORDER BY s.id
    """)
    return [dict(row) for row in rows]


@app.post("/bookings", status_code=201)
async def reserve(body: Seat):
    async with app.state.pool.acquire() as db, db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock_shared(74001)")
        if not 1 <= body.seat_id <= 2147483647 or not await db.fetchval(
            "SELECT true FROM seats WHERE id=$1 FOR UPDATE", body.seat_id
        ):
            raise HTTPException(404)
        await db.execute("""
            UPDATE bookings SET status='expired'
            WHERE seat_id=$1 AND status='held' AND expires_at<=clock_timestamp()
        """, body.seat_id)
        row = await db.fetchrow("""
            INSERT INTO bookings(seat_id,status,expires_at)
            SELECT $1::int,'held',clock_timestamp()+seconds*interval '1 second' FROM settings
            ON CONFLICT (seat_id) WHERE status IN ('held','paid') DO NOTHING
            RETURNING id,seat_id,status,expires_at
        """, body.seat_id)
        if row is None:
            raise HTTPException(409)
        return serialize(row)


@app.get("/bookings/{id}")
async def booking(id: UUID):
    row = await app.state.pool.fetchrow("""
        SELECT id,seat_id,expires_at,
            CASE WHEN status='held' AND expires_at<=statement_timestamp()
                 THEN 'expired' ELSE status END AS status
        FROM bookings WHERE id=$1
    """, id)
    if not row:
        raise HTTPException(404)
    return serialize(row)


@app.post("/test/reset")
async def reset(body: Reset, x_team_token: str = Header("")):
    if not compare_digest(x_team_token.encode(), app.state.token):
        raise HTTPException(401)
    async with app.state.pool.acquire() as db, db.transaction():
        await db.execute("SELECT pg_advisory_xact_lock(74001)")
        await db.execute("DELETE FROM bookings; DELETE FROM seats; DELETE FROM settings")
        await seed(db, body.seats, body.hold_seconds)
    return {"ok": True}
