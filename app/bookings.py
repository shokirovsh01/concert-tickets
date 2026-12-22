"""Booking transitions, all run in the caller's PostgreSQL transaction."""
import os
from dataclasses import dataclass
from uuid import UUID

import asyncpg

RENTAL_SECONDS = int(os.getenv("RENTAL_SECONDS", "300"))
if not 0 <= RENTAL_SECONDS <= 2_147_483_647:
    raise ValueError("RENTAL_SECONDS must be a non-negative PostgreSQL integer")


@dataclass(frozen=True)
class LockedBooking:
    id: UUID
    seat_id: int
    status: str


async def release_elapsed(db, seat_id: int):
    """Caller holds the seat lock. Preserve the financial status of prior purchases."""
    await db.execute("""
        UPDATE bookings
        SET status = CASE WHEN status = 'held' THEN 'expired' ELSE status END,
            released_at = CASE WHEN status = 'paid' THEN rental_ends_at ELSE expires_at END
        WHERE seat_id = $1 AND released_at IS NULL AND status IN ('held','paid')
          AND ((status = 'held' AND expires_at <= clock_timestamp())
            OR (status = 'paid' AND rental_ends_at <= clock_timestamp()))
    """, seat_id)


async def lock_booking(db: asyncpg.Connection, booking_id: UUID):
    if not db.is_in_transaction():
        raise RuntimeError("Use async with db.transaction()")
    await db.execute("SELECT pg_advisory_xact_lock_shared(74001)")
    seat = await db.fetchval("""
        SELECT id FROM seats WHERE id=(SELECT seat_id FROM bookings WHERE id=$1)
        FOR UPDATE
    """, booking_id)
    if seat is None:
        return None
    await db.fetchrow("SELECT id FROM bookings WHERE id=$1 FOR UPDATE", booking_id)
    await release_elapsed(db, seat)
    status = await db.fetchval("SELECT status FROM bookings WHERE id=$1", booking_id)
    return LockedBooking(booking_id, seat, status)


async def mark_paid(db, booking_id: UUID):
    """True only for a new sale. Check payment identity separately on replays."""
    booking = await lock_booking(db, booking_id)
    if not booking or booking.status != 'held':
        return False
    return bool(await db.fetchval("""
        WITH confirmation AS (SELECT clock_timestamp() AS ts)
        UPDATE bookings
        SET status='paid', paid_at=confirmation.ts,
            rental_ends_at=confirmation.ts + NULLIF($2::int,0)*interval '1 second'
        FROM confirmation
        WHERE id=$1 AND status='held' AND expires_at>confirmation.ts
        RETURNING true
    """, booking_id, RENTAL_SECONDS))


async def mark_refunded(db, booking_id: UUID):
    """Only after provider confirms a full refund for an expired booking."""
    booking = await lock_booking(db, booking_id)
    if not booking or booking.status != 'expired':
        return False
    return bool(await db.fetchval("""
        UPDATE bookings SET status='refunded'
        WHERE id=$1 AND status='expired' RETURNING true
    """, booking_id))
