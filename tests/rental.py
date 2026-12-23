"""Run in the isolated Compose test project. No external payment requests."""

import asyncio
import os
from uuid import UUID

import asyncpg
from fastapi import HTTPException, Response

import app.bookings as transitions
from app.main import Seat, app, booking, reserve, seats, ticket


async def check():
    transitions.RENTAL_SECONDS = 300  # Explicitly test optional rental mode.
    # A temporary schema keeps simulated payments out of the application tables.
    async with asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=1, max_size=1) as pool:
        app.state.pool = pool
        async with pool.acquire() as db:
            for name in ("seats", "settings", "bookings"):
                await db.execute(
                    f"CREATE TEMP TABLE {name} (LIKE public.{name} INCLUDING ALL)"
                )
            await db.execute("INSERT INTO seats VALUES (1); INSERT INTO settings(seconds) VALUES (300)")

        place = Seat(seat_id=1)
        initial = await reserve(place)
        first = UUID(initial["id"])
        async with pool.acquire() as db, db.transaction():
            assert await transitions.mark_paid(db, first)
            assert not await transitions.mark_paid(db, first)

        access = await ticket(first)
        assert access["status"] == "active"
        assert (access["valid_until"] - access["paid_at"]).total_seconds() == 300
        assert (await booking(first))["expires_at"] == initial["expires_at"]
        assert (await seats(Response()))[0]["status"] == "sold"
        try:
            await reserve(place)
        except HTTPException as error:
            assert error.status_code == 409
        else:
            raise AssertionError("An active rental was sold again")

        # Move only the test record into the past, then check the exact same seat.
        await pool.execute("""
            UPDATE bookings SET paid_at=now()-interval '301 seconds',
                                rental_ends_at=now()-interval '1 second'
            WHERE id=$1
        """, first)
        assert (await seats(Response()))[0]["status"] == "free"
        assert (await ticket(first))["status"] == "ended"
        assert (await booking(first))["status"] == "paid"
        again = await reserve(place)
        second = UUID(again["id"])
        assert second != first
        previous = transitions.RENTAL_SECONDS
        try:
            transitions.RENTAL_SECONDS = 0
            async with pool.acquire() as db, db.transaction():
                assert not await transitions.mark_paid(db, first)
                assert await transitions.mark_paid(db, second)
        finally:
            transitions.RENTAL_SECONDS = previous
        assert (await ticket(second))["valid_until"] is None
        assert (await seats(Response())) == [{"id": 1, "status": "sold"}]
        assert (await ticket(first))["status"] == "ended"
        print("Rental deadline, resale, duplicate callback and unlimited ticket passed")


asyncio.run(check())
