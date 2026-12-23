"""Электронный кошелёк: отдельный сервис со своей базой."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import accounts, provider
from app.tickets import Tickets
from app.worker import Worker

HERE = Path(__file__).parent


def address(name, default=None):
    """HTTPS обязателен везде, кроме локальной машины и внутренней сети Docker."""
    value = (os.getenv(name) or default or "").strip()
    url = urlsplit(value)
    host = url.hostname or ""
    internal = host in ("127.0.0.1", "::1") or (host and "." not in host and ":" not in host)
    if not host or url.username is not None or not (
            url.scheme == "https" or (url.scheme == "http" and internal)):
        raise RuntimeError(f"{name} requires an HTTPS or a local address")
    return value.rstrip("/"), f"{url.scheme}://{url.netloc}".lower()


@asynccontextmanager
async def lifespan(app):
    log = logging.getLogger("wallet")
    log.setLevel(logging.INFO)
    if not log.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
    state = app.state
    token = os.environ["TEAM_TOKEN"].strip()
    if not token:
        raise RuntimeError("Missing TEAM_TOKEN")
    state.token = token.encode()
    state.ttl = int(os.getenv("PAYMENT_TTL_SECONDS", "300"))
    state.demo_credit = int(os.getenv("DEMO_CREDIT", "0"))
    if not 0 <= state.demo_credit <= 10_000:
        raise ValueError("DEMO_CREDIT must be between 0 and 10000")
    _, state.origin = address("PUBLIC_URL")
    state.secure = state.origin.startswith("https:")
    state.tickets_url, state.tickets_origin = address("TICKETS_URL")
    tickets_api, _ = address("TICKETS_API_URL", state.tickets_url)
    webhook, _ = address("WEBHOOK_URL")
    async with asyncpg.create_pool(os.environ["DATABASE_URL"], min_size=2, max_size=20,
                                   server_settings={"timezone": "UTC"}) as pool:
        async with pool.acquire() as db, db.transaction():
            await db.execute("SELECT pg_advisory_xact_lock(74002)")
            await db.execute((HERE / "schema.sql").read_text("utf-8"))
        state.pool, state.tickets = pool, Tickets(tickets_api)
        state.worker = Worker(pool, webhook, token)
        task = asyncio.create_task(state.worker.run())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await state.tickets.close()


app = FastAPI(title="Ритм · Кошелёк", lifespan=lifespan)


@app.middleware("http")
async def headers(request, call_next):
    reply = await call_next(request)
    path = request.url.path
    reply.headers["X-Content-Type-Options"] = "nosniff"
    reply.headers["Referrer-Policy"] = "no-referrer"
    if path not in ("/docs", "/redoc"):  # Swagger загружает скрипты с CDN
        reply.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'")
    if app.state.secure:
        reply.headers["Strict-Transport-Security"] = "max-age=31536000"
    reply.headers.setdefault("Cache-Control", "no-cache" if path.startswith("/static/") or path == "/"
                             else "no-store")
    return reply


app.include_router(provider.router)
app.include_router(accounts.router)
app.include_router(accounts.handoff)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.get("/health", include_in_schema=False)
async def health():
    await app.state.pool.fetchval("SELECT 1")
    return {"ok": True}


@app.get("/", include_in_schema=False)
async def page():
    return FileResponse(HERE / "index.html", media_type="text/html")
