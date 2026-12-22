"""Run against a disposable local database only."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def call(path, body=None, token=""):
    data = json.dumps(body).encode() if body is not None else None
    req = Request("http://127.0.0.1:8000"+path, data=data, headers={
        "Content-Type": "application/json", "X-Team-Token": token})
    try:
        with urlopen(req, timeout=30) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, None


def reset(seconds):
    args = {"seats": 2, "hold_seconds": seconds}
    assert call("/test/reset", args)[0] == 401
    assert call("/test/reset", args, os.environ["TEAM_TOKEN"])[0] == 200


def reserve(_):
    return call("/bookings", {"seat_id": 1})


if __name__ == "__main__":
    reset(300)
    assert call("/bookings", {"seat_id": 3})[0] == 404
    with ThreadPoolExecutor(max_workers=500) as pool:
        results = list(pool.map(reserve, range(500)))
    assert sorted(code for code, _ in results) == [201]+[409]*499
    first = next(row for code, row in results if code == 201)
    assert first["expires_at"].endswith("Z")
    reset(1)
    assert call("/bookings/"+first["id"])[0] == 404
    code, second = reserve(None)
    assert code == 201 and second["id"] != first["id"]
    time.sleep(1.1)
    assert call("/bookings/"+second["id"])[1]["status"] == "expired"
    assert call("/seats")[1][0]["status"] == "free"
    assert reserve(None)[0] == 201
    print("Booking checks passed")
