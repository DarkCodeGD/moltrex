# SPDX-License-Identifier: GPL-3.0-or-later
"""Fixtures for tests that talk HTTP to the local misbehaving server (never the internet)."""

from __future__ import annotations

from collections.abc import AsyncIterator

import aiohttp
import pytest

from tests.integration.server import FakeDns, MisbehavingServer


@pytest.fixture
async def server() -> AsyncIterator[MisbehavingServer]:
    srv = MisbehavingServer()
    await srv.start()
    yield srv
    await srv.close()


@pytest.fixture
async def client() -> AsyncIterator[aiohttp.ClientSession]:
    """A raw aiohttp client wired to FakeDns, for testing the server itself."""
    connector = aiohttp.TCPConnector(resolver=FakeDns())
    async with aiohttp.ClientSession(connector=connector, auto_decompress=False) as session:
        yield session
