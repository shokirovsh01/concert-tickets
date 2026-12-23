"""Run with PYTHONPATH=. against local PostgreSQL. Only uses a temporary schema."""
import asyncio
import os
from datetime import datetime
from uuid import UUID, uuid4

import asyncpg
from fastapi import HTTPException, Response

from app.bookings import mark_paid
from app.main import Seat, app, booking, my_bookings, reserve, seats, ticket


async def check():
    schema = "checkout_" + uuid4().hex
    admin = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        await admin.execute(f"CREATE SCHEMA {schema}")
        async with asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2,
                                       server_settings={"search_path": schema}) as pool:
            app.state.pool = pool
            for table in ("seats", "settings", "bookings"):
                await pool.execute(f"CREATE TABLE {table} (LIKE public.{table} INCLUDING ALL)")
            await pool.execute("INSERT INTO seats VALUES (1),(2),(3); INSERT INTO settings(seconds) VALUES (300)")
            guest, other = uuid4(), uuid4()

            async def attempt(owner, seat):
                try:
                    response = Response()
                    row = await reserve(Seat(guest_id=owner, seat_id=seat), response)
                    assert "server_time" not in row
                    deadline = datetime.fromisoformat(row["expires_at"])
                    created = datetime.fromisoformat(response.headers["X-Server-Time"])
                    assert 295 < (deadline - created).total_seconds() <= 300
                    assert await booking(UUID(row["id"]), response) == row
                    assert datetime.fromisoformat(response.headers["X-Server-Time"]) >= created
                    return UUID(row["id"])
                except HTTPException as error:
                    assert error.status_code == 409
                    return None

            results = await asyncio.gather(attempt(guest, 1), attempt(guest, 2))
            assert results.count(None) == 1
            first = next(filter(None, results))
            place = results.index(first) + 1
            assert await attempt(other, place) is None
            assert await pool.fetchval("""
                SELECT expires_at BETWEEN now()+interval '295 seconds' AND now()+interval '300 seconds'
                FROM bookings WHERE id=$1
            """, first)
            await pool.execute("UPDATE bookings SET expires_at=now()-interval '1 second' WHERE id=$1", first)
            assert (await seats(Response()))[place-1]["status"] == "free"
            assert await attempt(other, place)
            async with pool.acquire() as db, db.transaction():
                assert not await mark_paid(db, first)
            for seat in (3-place, 3):
                order = await attempt(guest, seat)
                async with pool.acquire() as db, db.transaction():
                    assert await mark_paid(db, order)
                assert (await ticket(order))["valid_until"] is None
                assert await attempt(guest, seat) is None
            mine = await my_bookings(Response(), guest)
            assert sorted(row["seat_id"] for row in mine if row["status"] == "paid") == [3-place, 3]
            assert len(await my_bookings(Response(), other)) == 1
            print("Guest concurrency, expiry, isolation and two permanent purchases passed")
    finally:
        await admin.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        await admin.close()


asyncio.run(check())
