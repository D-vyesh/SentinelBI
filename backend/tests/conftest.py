"""Shared pytest fixtures for SentinelBI backend tests."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app

if sys.platform == "win32":
    # psycopg 3 async (used by LangGraph AsyncPostgresSaver) requires SelectorEventLoop on Windows.
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture
async def async_client() -> AsyncIterator[AsyncClient]:
    """Provide an async HTTPX client bound directly to the FastAPI ASGI app."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
