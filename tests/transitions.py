"""Run in the API container with PYTHONPATH=/srv. Roll back test data."""
import asyncio
import os

import asyncpg

from app.bookings import mark_paid, mark_refunded


async def check():
    db = await asyncpg.connect(os.environ["DATABASE_URL"])
    tx = db.transaction()
    await tx.start()
    try:
        await db.execute("SELECT pg_advisory_xact_lock_shared(74001)")
        await db.execute("INSERT INTO seats VALUES (-1)")
        old = await db.fetchval("""
            INSERT INTO bookings(seat_id,status,expires_at)
            VALUES (-1,'held',now()-interval '1 second') RETURNING id
        """)
        assert not await mark_paid(db, old)
        new = await db.fetchval("""
            INSERT INTO bookings(seat_id,status,expires_at)
            VALUES (-1,'held',now()+interval '5 minutes') RETURNING id
        """)
        assert await mark_paid(db, new)
        assert not await mark_paid(db, new)
        assert await mark_refunded(db, old)
        assert not await mark_refunded(db, new)
        assert await db.fetchval("SELECT status FROM bookings WHERE id=$1", new) == 'paid'
        print("Payment transitions passed")
    finally:
        await tx.rollback()
        await db.close()


asyncio.run(check())
