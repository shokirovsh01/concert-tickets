"""Чтение брони и запуск оплаты через открытый API сервиса билетов."""
import asyncio
from datetime import datetime
from uuid import UUID

import httpx


class Unavailable(Exception):
    """Сервис билетов не ответил или ответил непонятно."""


class Tickets:
    def __init__(self, base_url):
        self.http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=8)

    async def close(self):
        await self.http.aclose()

    async def _call(self, method, path, allowed):
        try:
            async with asyncio.timeout(8):
                reply = await self.http.request(method, path)
            if reply.status_code in allowed:
                return reply.status_code, reply.json() if reply.is_success else None
        except (httpx.HTTPError, TimeoutError, ValueError) as error:
            raise Unavailable(type(error).__name__) from None
        raise Unavailable(str(reply.status_code))

    async def booking(self, order_id: UUID):
        """None, если брони нет. Время брони и аренды считает сервис билетов."""
        code, raw = await self._call("GET", f"/bookings/{order_id}", (200, 404))
        if code == 404:
            return None
        try:
            result = {"id": UUID(raw["id"]), "seat_id": int(raw["seat_id"]), "status": raw["status"],
                      "expires_at": datetime.fromisoformat(raw["expires_at"]),
                      "valid_until": None, "ended": False}
            if raw["status"] == "paid":
                code, ticket = await self._call("GET", f"/bookings/{order_id}/ticket", (200, 404))
                if ticket:
                    result.update(valid_until=ticket["valid_until"],
                                  ended=ticket["status"] == "ended")
            return result
        except (KeyError, TypeError, ValueError):
            raise Unavailable("unexpected booking format") from None

    async def pay(self, order_id: UUID):
        """202: сервис билетов сам создаст платёж запросом POST /payments."""
        return (await self._call("POST", f"/bookings/{order_id}/pay", (202, 404, 409, 503)))[0]
