"""Call from a payment transaction before locking any payment rows."""
from dataclasses import dataclass
from uuid import UUID

import asyncpg


@dataclass(frozen=True)
class LockedBooking:
    id: UUID
    seat_id: int
    status: str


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
    await db.execute("""
        UPDATE bookings SET status='expired'
        WHERE id=$1 AND status='held' AND expires_at<=clock_timestamp()
    """, booking_id)
    status = await db.fetchval("SELECT status FROM bookings WHERE id=$1", booking_id)
    return LockedBooking(booking_id, seat, status)


async def mark_paid(db, booking_id: UUID):
    """True only for a new sale. Check payment identity separately on replays."""
    booking = await lock_booking(db, booking_id)
    if not booking or booking.status != 'held':
        return False
    return bool(await db.fetchval("""
        UPDATE bookings SET status='paid'
        WHERE id=$1 AND status='held' AND expires_at>clock_timestamp()
        RETURNING true
    """, booking_id))


async def mark_refunded(db, booking_id: UUID):
    """Only after provider confirms a full refund for an expired booking."""
    booking = await lock_booking(db, booking_id)
    if not booking or booking.status != 'expired':
        return False
    return bool(await db.fetchval("""
        UPDATE bookings SET status='refunded'
        WHERE id=$1 AND status='expired' RETURNING true
    """, booking_id))
