"""Run with sh tests/check.sh 300 in a disposable API container and database."""
import asyncio
import json
import os
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from uuid import UUID, uuid4

import asyncpg
import httpx

CLIENTS = 300
SEATS = 100
HOST, PORT = "127.0.0.1", 8000
TIMEOUT = 30


def reserve(gate, seat, guest):
    # Open all 300 connections before releasing any POST. Each request uses
    # the same JSON contract as the site's guest checkout.
    payload = json.dumps({"seat_id": seat, "guest_id": str(guest)})
    conn = HTTPConnection(HOST, PORT, timeout=TIMEOUT)
    try:
        try:
            conn.connect()
        except OSError:
            gate.abort()
            raise
        gate.wait()
        start = time.monotonic()
        conn.request("POST", "/bookings", payload, {"Content-Type": "application/json"})
        reply = conn.getresponse()
        body = reply.read()
        duration = time.monotonic() - start
        return reply.status, duration, body
    finally:
        conn.close()


def wave(pool, name, requests, expected):
    assert len(requests) == CLIENTS
    gate = threading.Barrier(CLIENTS, timeout=TIMEOUT)
    pending = [pool.submit(reserve, gate, seat, guest) for seat, guest in requests]
    results = [future.result() for future in pending]
    codes = Counter(status for status, _, _ in results)
    times = sorted(seconds * 1000 for _, seconds, _ in results)
    print(f"{name}: {CLIENTS} requests, HTTP {dict(sorted(codes.items()))}, "
          f"p50={times[CLIENTS // 2 - 1]:.0f}ms p95={times[CLIENTS * 95 // 100 - 1]:.0f}ms "
          f"max={times[-1]:.0f}ms", flush=True)
    assert codes == Counter({201: expected, 409: CLIENTS - expected}), (name, codes)
    winners = {}
    for (seat, guest), (status, _, body) in zip(requests, results):
        if status == 409:
            continue
        row = json.loads(body)
        assert row["status"] == "held" and row["seat_id"] == seat
        assert seat not in winners, f"{name}: seat {seat} was reserved twice"
        winners[seat] = (guest, UUID(row["id"]))
    assert len(winners) == expected
    assert len({guest for guest, _ in winners.values()}) == expected
    assert len({order for _, order in winners.values()}) == expected
    return winners


async def verify(db, api, winners):
    # Every successful response must have exactly one live database record.
    rows = await db.fetch("""
        SELECT seat_id, guest_id, id, status, expires_at > clock_timestamp() AS live
        FROM bookings
    """)
    assert len(rows) == len(winners)
    assert all(row["status"] == "held" and row["live"] for row in rows)
    assert {row["seat_id"]: (row["guest_id"], row["id"]) for row in rows} == winners
    seats = api.get("/seats").raise_for_status().json()
    assert seats == [
        {"id": seat, "status": "held" if seat in winners else "free"}
        for seat in range(1, SEATS + 1)
    ]
    guest, order = next(iter(winners.values()))
    mine = api.get("/my-bookings", headers={"X-Guest-Id": str(guest)}).raise_for_status().json()
    assert len(mine) == 1 and UUID(mine[0]["id"]) == order
    stranger = api.get("/my-bookings", headers={"X-Guest-Id": str(uuid4())}).raise_for_status()
    assert stranger.json() == []


def reset(api):
    api.post("/test/reset", headers={"X-Team-Token": os.environ["TEAM_TOKEN"]},
             json={"seats": SEATS, "hold_seconds": 300}).raise_for_status()


async def main():
    if not re.fullmatch(r"ticketcheck[0-9a-f]{12}", os.getenv("RITM_TEST_PROJECT", "")):
        raise SystemExit("Requires a disposable database. Run sh tests/check.sh 300")
    if not __debug__:
        raise SystemExit("Run without Python optimization so assertions are checked")
    db = await asyncpg.connect(os.environ["DATABASE_URL"])
    try:
        with (
            httpx.Client(base_url=f"http://{HOST}:{PORT}", trust_env=False, timeout=TIMEOUT) as api,
            ThreadPoolExecutor(max_workers=CLIENTS) as pool,
        ):
            reset(api)
            same = [(35, uuid4()) for _ in range(CLIENTS)]
            await verify(db, api, wave(pool, "one seat", same, 1))

            reset(api)
            seats = list(range(1, SEATS + 1)) * 3
            buyers = [(seat, uuid4()) for seat in seats]
            winners = wave(pool, "three guests per seat", buyers, SEATS)
            await verify(db, api, winners)
            # A second crowd arrives while all the original holds are live.
            wave(pool, "all seats held", [(seat, uuid4()) for seat in seats], 0)
            await verify(db, api, winners)

            reset(api)
            guest = uuid4()
            tabs = [(seat, guest) for seat in seats]
            await verify(db, api, wave(pool, "same guest across 300 tabs", tabs, 1))
    finally:
        await db.close()
    print("Guest load passed: no duplicate holds, unexpected responses or lost bookings")


if __name__ == "__main__":
    asyncio.run(main())
