import os

import pytest
import pytest_asyncio

os.environ.setdefault("CONNECTION_STRING", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("DEMODATA", "False")
# The write endpoints are mounted only when an admin key is configured. Tests
# exercise them, so the key is set for the whole session.
os.environ.setdefault("ADMIN_API_KEY", "test-admin-key")

from src.DBDefinitions import ComposeConnectionString, startEngine  # noqa: E402

ADMIN_HEADERS = {"X-Admin-Key": os.environ["ADMIN_API_KEY"]}


@pytest.fixture(scope="session")
def connection_string():
    return ComposeConnectionString()


@pytest.fixture(scope="session")
def admin_headers():
    """Headers that pass the admin guard."""
    return dict(ADMIN_HEADERS)


@pytest_asyncio.fixture
async def session_maker(connection_string):
    maker = await startEngine(connection_string, makeDrop=True, makeUp=True)
    assert maker is not None
    yield maker
    await maker.kw["bind"].dispose()


@pytest_asyncio.fixture
async def session(session_maker):
    async with session_maker() as session:
        yield session