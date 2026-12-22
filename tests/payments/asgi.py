"""Приложение напарника с подключённой оплатой.

Если main.py уже подключает модуль, берём его без изменений.
"""
from contextlib import asynccontextmanager

from app.main import app
from app.payments import payments_lifespan, router

if not any(getattr(route, "path", "") == "/webhooks/payment" for route in app.routes):
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(application):
        async with original(application) as state, payments_lifespan(application):
            yield state

    app.router.lifespan_context = lifespan
    app.include_router(router)
