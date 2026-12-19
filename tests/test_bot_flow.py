from datetime import UTC, datetime

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, Update, User
from sqlalchemy import select

from app.bot.factory import create_dispatcher
from app.bot.handlers.settings import LANG_LABELS
from app.bot.keyboards import NewCb
from app.config import Settings
from app.db.models import Task
from app.db.models import User as DbUser
from app.db.session import make_sessionmaker
from app.i18n import t


class RecordingSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.requests: list[TelegramMethod] = []

    async def make_request(self, bot, method, timeout=None):  # noqa: ASYNC109
        self.requests.append(method)
        if isinstance(method, SendMessage | EditMessageText):
            return Message(
                message_id=len(self.requests),
                date=datetime.now(UTC),
                chat=Chat(id=method.chat_id or 1, type="private"),
                text=method.text,
            )
        if isinstance(method, AnswerCallbackQuery):
            return True
        return True

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def close(self):
        pass

    def texts(self) -> list[str]:
        return [m.text for m in self.requests if isinstance(m, SendMessage | EditMessageText)]


USER = User(id=777, is_bot=False, first_name="Ali", username="ali", language_code="uz")
CHAT = Chat(id=777, type="private")


def _detach_routers():
    from app.bot import errors
    from app.bot.handlers import agent, common, reminders, settings, spaces, tasks

    for r in (
        errors.router,
        agent.router,
        common.router,
        reminders.router,
        settings.router,
        spaces.router,
        spaces.group_router,
        tasks.router,
    ):
        r._parent_router = None


class Harness:
    def __init__(self, engine, allowed=None):
        _detach_routers()
        settings = Settings(_env_file=None, bot_token="1:x", allowed_users=allowed or [])
        self.session = RecordingSession()
        self.bot = Bot("123:abc", session=self.session)
        self.dp = create_dispatcher(settings, make_sessionmaker(engine), None)
        self.n = 0

    async def text(self, text: str, user: User = USER):
        self.n += 1
        msg = Message(
            message_id=self.n, date=datetime.now(UTC), chat=Chat(id=user.id, type="private"), from_user=user, text=text
        )
        await self.dp.feed_update(self.bot, Update(update_id=self.n, message=msg))

    async def press(self, data: str, user: User = USER):
        self.n += 1
        msg = Message(message_id=1, date=datetime.now(UTC), chat=CHAT, text="x")
        cq = CallbackQuery(id=str(self.n), from_user=user, chat_instance="c", data=data, message=msg)
        await self.dp.feed_update(self.bot, Update(update_id=self.n, callback_query=cq))


@pytest.fixture
def harness(engine):
    return Harness(engine)


async def test_start_creates_user(harness):
    await harness.text("/start")
    assert "TaskPilot" in harness.session.texts()[-1]
    await harness.text("/start")
    assert "Qaytganingizdan" in harness.session.texts()[-1]


async def test_new_task_wizard(harness, engine):
    await harness.text("/new")
    await harness.text("Hisobot tayyorlash")
    await harness.text("Choraklik")
    await harness.text("25.12 10:00")
    await harness.press(NewCb(step="prio", value="high").pack())
    assert "Vazifa yaratildi" in harness.session.texts()[-1]
    async with make_sessionmaker(engine)() as s:
        task = await s.scalar(select(Task))
    assert task.title == "Hisobot tayyorlash" and task.priority.value == "high"
    await harness.text("/tasks")
    await harness.press("tl:open:0")
    assert "Hisobot tayyorlash" in harness.session.texts()[-1]


async def test_agent_disabled_message(harness):
    await harness.text("ertaga hisobot")
    assert "o'chirilgan" in harness.session.texts()[-1]


async def test_allowlist_blocks_strangers(engine):
    h = Harness(engine, allowed=[1])
    await h.text("/start")
    assert h.session.texts() == ["Kechirasiz, bu bot yopiq rejimda ishlaydi."]


@pytest.mark.parametrize("lang", ["uz", "ru", "en"])
async def test_settings_panel(engine, lang):
    h = Harness(engine)
    h.dp["settings"].calls_enabled = True
    await h.text("/start")
    await h.press(f"st:lang:{lang}")
    await h.text("/settings")
    title = h.session.texts()[-1]
    assert LANG_LABELS[lang] in title and "Asia/Tashkent" in title

    for data in ("st:voice:", "st:urgent:", "st:call:", "st:lang:", "st:tz:", "st:tz:UTC"):
        await h.press(data)
    await h.press("st:quiet:")
    await h.text("23:00-07:00")
    await h.press("st:digest:")
    await h.text("08:30")
    final = h.session.texts()[-1]
    assert "UTC" in final and "23:00–07:00" in final and "08:30" in final
    async with make_sessionmaker(engine)() as s:
        user = await s.scalar(select(DbUser))
    assert user.call_enabled and user.language == lang


@pytest.mark.parametrize("lang", ["uz", "ru", "en"])
async def test_commands_do_not_fail(engine, lang):
    h = Harness(engine)
    await h.text("/start")
    await h.press(f"st:lang:{lang}")
    for command in ("/help", "/space", "/tasks", "/new", "/cancel", "/settings"):
        await h.text(command)
        assert h.session.texts()[-1] != t(USER.language_code, "error.generic"), command
