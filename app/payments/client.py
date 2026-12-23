"""HTTP-клиент платёжного сервиса. Ничего не знает о базе и бронях.

Для денег важно не «ошибка или нет», а «мог ли провайдер выполнить запрос».
Поэтому исключений три, и вызывающий код обязан их различать.
"""
import asyncio
import logging
import time
from dataclasses import dataclass
from uuid import UUID

import httpx

log = logging.getLogger("payments")
STATUSES = ("processing", "succeeded", "failed", "refunded")


class NotSent(Exception):
    """Провайдер точно не выполнил запрос. Повторить безопасно."""


class Refused(Exception):
    """Провайдер ответил отказом. Платёж или возврат не создан."""


class OutcomeUnknown(Exception):
    """Запрос мог выполниться. Повторять вслепую нельзя, нужна сверка."""


@dataclass(frozen=True)
class Payment:
    payment_id: str
    order_id: UUID
    amount: int
    status: str


def parse_payment(raw) -> Payment:
    """Поля взяты из тела webhook в ТЗ. Для GET /payments это допущение."""
    try:
        payment_id, amount, status = raw["payment_id"], raw["amount"], raw["status"]
        if not isinstance(payment_id, str) or not payment_id or "\0" in payment_id:
            raise ValueError
        if type(amount) is not int or status not in STATUSES:
            raise ValueError
        return Payment(payment_id, UUID(raw["order_id"]), amount, status)
    except (KeyError, TypeError, ValueError, AttributeError):
        raise OutcomeUnknown("unexpected payment format") from None


class ProviderClient:
    def __init__(self, base_url, token, timeout=10.0, transport=None):
        if httpx.URL(base_url).scheme not in ("http", "https"):
            raise ValueError("PAYMENT_URL must be an http(s) address")
        self.timeout = timeout  # общий предел на запрос вместе с чтением ответа
        self.http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"X-Team-Token": token},
            timeout=httpx.Timeout(timeout, connect=min(3.0, timeout)),
            transport=transport,
        )

    async def close(self):
        await self.http.aclose()

    async def _send(self, method, path, success, about, **kwargs):
        started = time.monotonic()
        result = "cancelled"
        try:
            async with asyncio.timeout(self.timeout):
                reply = await self.http.request(method, path, **kwargs)
            result = reply.status_code
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
            result = type(error).__name__
            raise NotSent(result) from None
        except (httpx.HTTPError, TimeoutError) as error:
            result = type(error).__name__
            raise OutcomeUnknown(result) from None
        finally:
            # Заголовки и полный адрес не пишем: в них могут быть секреты.
            log.info("provider %s %s %s -> %s in %d ms", method, path, about, result,
                     (time.monotonic() - started) * 1000)
        if result == success:
            return reply
        if result == 429:
            raise NotSent("rate limited")
        if 400 <= result < 500 and result not in (408, 409, 425):
            raise Refused(str(result))
        raise OutcomeUnknown(str(result))

    @staticmethod
    def _json(reply):
        try:
            return reply.json()
        except ValueError:
            raise OutcomeUnknown("response is not JSON") from None

    async def create(self, order_id: UUID, amount: int) -> str:
        """POST /payments. Возвращает payment_id, по ТЗ платёж в processing."""
        reply = await self._send("POST", "/payments", 201, f"order={order_id}",
                                 json={"order_id": str(order_id), "amount": amount})
        raw = self._json(reply)
        payment_id = raw.get("payment_id") if isinstance(raw, dict) else None
        if not isinstance(payment_id, str) or not payment_id or "\0" in payment_id:
            raise OutcomeUnknown("no payment_id in response")
        return payment_id

    async def lookup(self, order_id: UUID) -> tuple[list[Payment], bool]:
        """Only our wallet explicitly guarantees safe replay for an absent order."""
        reply = await self._send("GET", "/payments", 200, f"order={order_id}",
                                 params={"order_id": str(order_id)})
        raw = self._json(reply)
        if not isinstance(raw, list):
            raise OutcomeUnknown("expected a list of payments")
        payments = [parse_payment(item) for item in raw]
        if any(p.order_id != order_id for p in payments):
            raise OutcomeUnknown("payment of another order in response")
        retry = not payments and reply.headers.get("X-Ritm-Can-Retry-Order") == str(order_id)
        return payments, retry

    async def list(self, order_id: UUID) -> list[Payment]:
        payments, _ = await self.lookup(order_id)
        return payments

    async def refund(self, payment_id: str):
        """POST /refunds. 201 по ТЗ означает, что деньги возвращены."""
        await self._send("POST", "/refunds", 201, f"payment={payment_id!r}",
                         json={"payment_id": payment_id})
