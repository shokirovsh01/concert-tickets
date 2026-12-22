"""Проверка с SIGKILL посреди оплат. Части before, load и after запускает run.sh."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from wallet_tests.test_wallet import WALLET, User, book, reset, status, statuses, wait

COUNT = 60
part = sys.argv[1]
if part == "before":
    reset(hold=300, seats=COUNT)
    user = User(COUNT * 100)
    print(json.dumps({"login": user.login, "password": user.password,
                      "bookings": [book(n) for n in range(1, COUNT + 1)]}))
    sys.exit()

saved = json.loads(sys.argv[2])
http = httpx.Client(base_url=WALLET, headers={"Origin": WALLET}, timeout=30)
login = {k: saved[k] for k in ("login", "password")}
assert http.post("/api/login", json=login).status_code == 200


def pay(booking):
    try:
        return http.post("/api/pay", json={"order_id": booking["id"]}).status_code
    except httpx.HTTPError as error:
        return type(error).__name__


if part == "load":
    print("started", flush=True)

    def slowly(booking):  # нагрузка должна длиться дольше, чем docker kill
        time.sleep(0.2)
        return pay(booking)

    with ThreadPoolExecutor(4) as pool:
        codes = list(pool.map(slowly, saved["bookings"]))
    print("answers during the crash:", {c: codes.count(c) for c in set(codes)})
else:
    before = sum("succeeded" in statuses(b) for b in saved["bookings"])
    print(f"charged before the restart: {before} of {COUNT}")
    assert 0 < before < COUNT, "SIGKILL must land in the middle of the load"

    def finish(booking):
        def attempt():
            if status(booking) != "paid":
                pay(booking)
            return status(booking)
        wait(attempt, "paid", 90)

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(finish, saved["bookings"]))
    assert all(statuses(b).count("succeeded") == 1 for b in saved["bookings"])
    assert http.get("/api/state").json()["account"]["balance"] == 0
    print("Recovery after SIGKILL passed")
