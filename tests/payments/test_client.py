"""Клиент провайдера на имитации HTTP. База и сеть не нужны."""
import asyncio
import json
from uuid import uuid4

import httpx
import pytest

from app.payments.client import NotSent, OutcomeUnknown, ProviderClient, Refused

ORDER = uuid4()
PAYMENT = {"payment_id": "p-481", "order_id": str(ORDER), "amount": 100, "status": "succeeded"}


def run(handler, action, timeout=1):
    async def main():
        client = ProviderClient("http://provider/api/", "secret-token", timeout,
                                httpx.MockTransport(handler))
        try:
            return await action(client)
        finally:
            await client.close()
    return asyncio.run(main())


def create(client):
    return client.create(ORDER, 100)


def test_create_sends_token_and_body():
    def handler(request):
        assert request.method == "POST" and request.url.path == "/api/payments"
        assert request.headers["X-Team-Token"] == "secret-token"
        assert json.loads(request.content) == {"order_id": str(ORDER), "amount": 100}
        return httpx.Response(201, json={"payment_id": "p-481"})
    assert run(handler, create) == "p-481"


def test_list_and_refund():
    def handler(request):
        if request.url.path.endswith("/refunds"):
            assert json.loads(request.content) == {"payment_id": "p-481"}
            return httpx.Response(201)
        assert request.url.params["order_id"] == str(ORDER)
        return httpx.Response(200, json=[PAYMENT])
    assert run(handler, lambda c: c.list(ORDER))[0].payment_id == "p-481"
    run(handler, lambda c: c.refund("p-481"))


@pytest.mark.parametrize("code,error", [
    (400, Refused), (401, Refused), (422, Refused), (429, NotSent),
    (200, OutcomeUnknown), (302, OutcomeUnknown), (409, OutcomeUnknown),
    (500, OutcomeUnknown), (503, OutcomeUnknown)])
def test_codes(code, error):
    with pytest.raises(error):
        run(lambda r: httpx.Response(code, json={"payment_id": "p"}), create)


@pytest.mark.parametrize("raised,error", [
    (httpx.ConnectError, NotSent), (httpx.ConnectTimeout, NotSent),
    (httpx.ReadTimeout, OutcomeUnknown), (httpx.WriteError, OutcomeUnknown),
    (httpx.RemoteProtocolError, OutcomeUnknown)])
def test_network_errors(raised, error):
    def handler(request):
        raise raised("boom")
    with pytest.raises(error):
        run(handler, create)


def test_total_timeout():
    async def handler(request):
        await asyncio.sleep(5)
    with pytest.raises(OutcomeUnknown):
        run(handler, create, timeout=0.05)


@pytest.mark.parametrize("body", [
    {}, [{**PAYMENT, "status": "ok"}], [{**PAYMENT, "amount": "100"}],
    [{**PAYMENT, "order_id": str(uuid4())}], [None], "text"])
def test_bad_lists_are_not_trusted(body):
    with pytest.raises(OutcomeUnknown):
        run(lambda r: httpx.Response(200, json=body), lambda c: c.list(ORDER))


@pytest.mark.parametrize("reply", [httpx.Response(201, text="ok"), httpx.Response(201, json={}),
                                   httpx.Response(201, json=[])])
def test_created_without_id_is_unknown(reply):
    with pytest.raises(OutcomeUnknown):
        run(lambda r: reply, create)


def test_token_is_not_logged(caplog):
    caplog.set_level("INFO", "payments")
    run(lambda r: httpx.Response(200, json=[PAYMENT]), lambda c: c.list(ORDER))
    assert "GET /payments" in caplog.text and "secret-token" not in caplog.text


@pytest.mark.parametrize("value,body,allowed", [
    (None, [], False),
    (str(uuid4()), [], False),
    (str(ORDER), [PAYMENT], False),
    (str(ORDER), [], True),
])
def test_retry_requires_order_specific_permission_and_no_payment(value, body, allowed):
    headers = {"X-Ritm-Can-Retry-Order": value} if value else {}
    _, retry = run(lambda r: httpx.Response(200, json=body, headers=headers),
                   lambda client: client.lookup(ORDER))
    assert retry is allowed
