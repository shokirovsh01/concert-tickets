"""Local-only load and crash check. Creates and drops a dedicated PostgreSQL database."""
import asyncio
import os
import secrets
import socket
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import httpx

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


def port():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        return sock.getsockname()[1]


async def wait_for(check, seconds=50):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if await check():
                return
        except httpx.TransportError:
            pass
        await asyncio.sleep(.15)
    raise TimeoutError(check.__name__)


async def run(dsn):
    api_port, bank_port = port(), port()
    api = f"http://{HOST}:{api_port}"
    bank = f"http://{HOST}:{bank_port}"
    env = dict(os.environ, DATABASE_URL=dsn, TEAM_TOKEN=secrets.token_hex(24),
               PAYMENT_URL=bank, WEBHOOK_URL=api + "/webhooks/payment",
               WALLET_URL="", HOLD_SECONDS="300", RENTAL_SECONDS="300",
               PYTHONPATH=str(ROOT))
    children = []

    def launch(module, number, cwd):
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", module,
                                 "--host", HOST, "--port", str(number), "--no-access-log"],
                                cwd=cwd, env=env)
        children.append(proc)
        return proc

    async with httpx.AsyncClient(trust_env=False, timeout=30,
                                 limits=httpx.Limits(max_connections=550)) as client:
        async def ready():
            return ((await client.get(api + "/seats")).is_success and
                    (await client.get(bank + "/_all")).is_success)

        async def buy(seat):
            start = time.monotonic()
            r = await client.post(api + "/bookings", json={"seat_id": seat})
            return r.status_code, time.monotonic() - start, r.json()

        try:
            launch("provider:app", bank_port, ROOT / "tests" / "payments")
            proc = launch("app.main:app", api_port, ROOT)
            await wait_for(ready, 15)
            results = await asyncio.gather(*(buy(15) for _ in range(500)))
            counts = Counter(x[0] for x in results)
            times = sorted(x[1] for x in results)
            print("500 requests:", counts, "p95/max seconds", times[474], times[-1], flush=True)
            assert counts == {201: 1, 409: 499} and times[-1] < 30
            order = next(x[2]["id"] for x in results if x[0] == 201)
            path = api + "/bookings/" + order
            (await client.post(bank + "/_mode", json={"create":"hang", "webhooks":0})).raise_for_status()
            assert (await client.post(path + "/pay")).status_code == 202

            async def charged():
                return (await client.get(bank + "/_all")).json()["charges"] == 1

            await wait_for(charged)
            # Keep a second wave blocked on a seat lock until the API is killed.
            db = await asyncpg.connect(dsn)
            try:
                async with db.transaction():
                    await db.execute("SELECT id FROM seats WHERE id=16 FOR UPDATE")
                    wave = asyncio.gather(*(buy(16) for _ in range(50)), return_exceptions=True)

                    async def blocked():
                        return await db.fetchval("""SELECT EXISTS(SELECT FROM pg_stat_activity
                            WHERE datname=current_database() AND wait_event_type='Lock')""")

                    await wait_for(blocked, 10)
                    proc.kill()
                    proc.wait(timeout=10)
                    print("API killed under load", flush=True)
                await wave
                started = time.monotonic()
                launch("app.main:app", api_port, ROOT)
                await wait_for(ready, 15)

                async def paid():
                    return (await client.get(path)).json()["status"] == "paid"

                await wait_for(paid)
                data = (await client.get(bank + "/_all")).json()
                assert data["charges"] == 1 and len(data["payments"]) == 1
                payment = data["payments"][0]
                assert payment["order_id"] == order and payment["status"] == "succeeded"
                assert payment["amount"] == 100
                assert await db.fetchval("SELECT count(*) FROM payments WHERE state='succeeded'") == 1
                assert await db.fetchval("SELECT count(*) FROM bookings WHERE seat_id=15") == 1
                assert (await buy(15))[0] == 409
                assert (await client.get(api + "/seats")).json()[14]["status"] == "sold"
                print("Recovered in %.2fs; one sale, one charge" % (time.monotonic() - started))
            finally:
                await db.close()
        finally:
            for proc in children:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)


async def main():
    url = urlsplit(os.environ["TEST_DATABASE_URL"])
    if url.hostname != HOST or url.query:
        raise ValueError("Use a local 127.0.0.1 PostgreSQL test instance without query parameters")
    admin = await asyncpg.connect(url.geturl())
    name = "ritm_test_" + secrets.token_hex(8)
    try:
        await admin.execute("CREATE DATABASE " + name)
        try:
            await run(url._replace(path="/" + name).geturl())
        finally:
            await admin.execute("DROP DATABASE " + name + " WITH (FORCE)")
    finally:
        await admin.close()


if __name__ == "__main__":
    asyncio.run(main())
