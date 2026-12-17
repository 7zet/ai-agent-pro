import os

os.environ.setdefault("BOT_TOKEN", "123456:TEST")

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.models import Base
from app.db.session import make_sessionmaker
from app.services import users as user_service

TEST_DB = os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")


@pytest.fixture
async def engine():
    engine = create_async_engine(TEST_DB)
    if TEST_DB.startswith("sqlite"):

        @event.listens_for(engine.sync_engine, "connect")
        def _fk(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine) -> AsyncSession:
    async with make_sessionmaker(engine)() as s:
        yield s


@pytest.fixture
def make_user(session):
    counter = {"n": 1000}

    async def _make(name: str = "User", username: str | None = None, tz: str = "Asia/Tashkent"):
        counter["n"] += 1
        user, _ = await user_service.get_or_create(session, counter["n"], username, name, "uz", tz)
        return user

    return _make
