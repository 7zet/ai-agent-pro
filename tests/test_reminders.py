from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.config import Settings
from app.db.models import Channel, Priority, Reminder, ReminderStatus, Role, Task
from app.db.session import make_sessionmaker
from app.scheduler.sender import ReminderSender
from app.scheduler.worker import Worker
from app.services import reminders as svc
from app.services import tasks as task_svc
from app.services import timeutil
from app.services.ratelimit import RateLimiter
from tests.helpers import ctx, team

DAY = datetime(2026, 5, 5, 8, 0, tzinfo=UTC)
NIGHT = datetime(2026, 5, 5, 20, 0, tzinfo=UTC)


def make(priority=Priority.medium, channel=Channel.message, voice=False, call=False, allow_urgent=True):
    from app.db.models import User

    user = User(
        telegram_id=1,
        full_name="A",
        timezone="Asia/Tashkent",
        voice_enabled=voice,
        call_enabled=call,
        quiet_start="23:00",
        quiet_end="08:00",
        quiet_allow_urgent=allow_urgent,
    )
    task = Task(title="t", priority=priority)
    return Reminder(channel=channel), user, task


@pytest.mark.parametrize(
    ("kwargs", "now", "calls", "tts", "expected", "silent"),
    [
        ({}, DAY, True, True, Channel.message, False),
        ({"channel": Channel.voice, "voice": True}, DAY, True, True, Channel.voice, False),
        ({"channel": Channel.voice, "voice": False}, DAY, True, True, Channel.message, False),
        ({"channel": Channel.voice, "voice": True}, DAY, True, False, Channel.message, False),
        ({"channel": Channel.call, "call": True}, DAY, True, True, Channel.call, False),
        ({"channel": Channel.call, "call": True, "voice": True}, DAY, False, True, Channel.voice, False),
        ({"channel": Channel.call, "call": False}, DAY, True, True, Channel.message, False),
        ({"priority": Priority.urgent, "call": True}, DAY, True, True, Channel.call, False),
        ({"priority": Priority.high, "voice": True}, DAY, True, True, Channel.voice, False),
        ({"channel": Channel.voice, "voice": True}, NIGHT, True, True, Channel.message, True),
        ({"priority": Priority.urgent, "call": True}, NIGHT, True, True, Channel.call, False),
        ({"priority": Priority.urgent, "call": True, "allow_urgent": False}, NIGHT, True, True, Channel.message, True),
        ({}, NIGHT, True, True, Channel.message, True),
    ],
)
def test_choose_channel(kwargs, now, calls, tts, expected, silent):
    reminder, user, task = make(**kwargs)
    d = svc.choose_channel(reminder, user, task, now, calls_available=calls, tts_available=tts)
    assert (d.channel, d.silent) == (expected, silent)


async def _setup(session, make_user, minutes_ago=1, n=1):
    u = await make_user("Ali")
    space = await team(session, u)
    c = await ctx(session, u, space)
    task = await task_svc.create_task(session, c, "Hisobot", due_at=timeutil.now_utc() + timedelta(hours=1))
    for _ in range(n):
        session.add(
            Reminder(task_id=task.id, user_id=u.id, remind_at=timeutil.now_utc() - timedelta(minutes=minutes_ago))
        )
    await session.commit()
    return u, space, task


async def test_claim_is_idempotent(session, make_user):
    await _setup(session, make_user, n=2)
    first = await svc.claim_due(session, timeutil.now_utc())
    second = await svc.claim_due(session, timeutil.now_utc())
    assert len(first) == 2 and second == []
    assert all(r.status == ReminderStatus.processing and r.attempts == 1 for r in first)


async def test_stuck_reminders_are_recovered(session, make_user):
    await _setup(session, make_user, minutes_ago=30)
    claimed = await svc.claim_due(session, timeutil.now_utc())
    assert len(claimed) == 1
    again = await svc.claim_due(session, timeutil.now_utc())
    assert len(again) == 1 and again[0].attempts == 2


async def test_future_reminders_not_claimed(session, make_user):
    await _setup(session, make_user, minutes_ago=-30)
    assert await svc.claim_due(session, timeutil.now_utc()) == []


async def test_snooze(session, make_user):
    u, _, _ = await _setup(session, make_user)
    reminder = (await svc.claim_due(session, timeutil.now_utc()))[0]
    await svc.mark(session, reminder.id, ReminderStatus.sent)
    other = await make_user()
    assert await svc.snooze(session, reminder.id, other, 10) is None
    new = await svc.snooze(session, reminder.id, u, 10)
    assert new.status == ReminderStatus.pending
    assert new.remind_at > timeutil.now_utc() + timedelta(minutes=9)


async def test_overdue_recipients(session, make_user):
    owner, worker = await make_user("Owner"), await make_user("Worker")
    space = await team(session, owner, (worker, Role.member))
    c = await ctx(session, owner, space)
    task = await task_svc.create_task(
        session, c, "x", assignee_id=worker.id, due_at=timeutil.now_utc() + timedelta(minutes=1)
    )
    task.due_at = timeutil.now_utc() - timedelta(minutes=5)
    await session.commit()
    tasks = await svc.overdue_tasks(session, timeutil.now_utc())
    assert [t.id for t in tasks] == [task.id]
    assert {u.id for u in svc.overdue_recipients(task, space)} == {owner.id, worker.id}


async def test_digest_selection(session, make_user):
    u = await make_user()
    u.digest_time = "09:00"
    space = await team(session, u)
    c = await ctx(session, u, space)
    now = datetime(2026, 5, 5, 4, 30, tzinfo=UTC)
    await task_svc.create_task(session, c, "today", due_at=now + timedelta(hours=3))
    await task_svc.create_task(session, c, "late", due_at=now + timedelta(hours=1))
    (await task_svc.create_task(session, c, "tomorrow", due_at=now + timedelta(days=1)))
    late = await session.scalar(select(Task).where(Task.title == "late"))
    late.due_at = now - timedelta(days=1)
    await session.flush()
    assert await svc.users_for_digest(session, datetime(2026, 5, 5, 3, 0, tzinfo=UTC)) == []
    users = await svc.users_for_digest(session, now)
    assert [x.id for x in users] == [u.id]
    items = await svc.digest_for(session, u, now)
    assert sorted((i.task.title, i.overdue) for i in items) == [("late", True), ("today", False)]
    svc.mark_digest_sent(u, timeutil.to_local(now, u.timezone).date())
    assert await svc.users_for_digest(session, now) == []


async def test_digest_window_skips_late_start(session, make_user):
    u = await make_user()
    u.digest_time = "09:00"
    await session.flush()
    late = datetime(2026, 5, 5, 10, 0, tzinfo=UTC)
    assert await svc.users_for_digest(session, late) == []
    assert u.last_digest_on is not None


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append(("message", chat_id, text, kwargs))

    async def send_voice(self, chat_id, voice, **kwargs):
        self.sent.append(("voice", chat_id, voice, kwargs))


class FakeTTS:
    async def synthesize(self, text):
        return "a.ogg", "a.mp3"


class FakeCalls:
    def __init__(self):
        self.requested = []
        self.results = []

    async def request_call(self, reminder, audio_path):
        self.requested.append(reminder.id)

    async def fetch_results(self, limit=50):
        out, self.results = self.results, []
        return out


def _settings(**kw):
    return Settings(_env_file=None, bot_token="1:x", scheduler_interval=1, **kw)


async def test_worker_sends_once(engine, session, make_user):
    u, _, task = await _setup(session, make_user)
    bot = FakeBot()
    settings = _settings()
    sender = ReminderSender(bot, settings, None, None, RateLimiter(None))
    worker = Worker(bot, settings, make_sessionmaker(engine), sender, None, None)
    assert await worker.process_reminders() == 1
    assert await worker.process_reminders() == 0
    assert len(bot.sent) == 1 and "Hisobot" in bot.sent[0][2]
    session.expire_all()
    status = await session.scalar(select(Reminder.status))
    assert status == ReminderStatus.sent


async def test_worker_skips_done_tasks(engine, session, make_user):
    u, space, task = await _setup(session, make_user)
    task.status = task.status.done
    await session.commit()
    bot = FakeBot()
    settings = _settings()
    worker = Worker(
        bot,
        settings,
        make_sessionmaker(engine),
        ReminderSender(bot, settings, None, None, RateLimiter(None)),
        None,
        None,
    )
    await worker.process_reminders()
    assert bot.sent == []


async def test_call_retry_then_fallback(engine, session, make_user):
    from app.integrations.call_provider import CallResult

    u, _, task = await _setup(session, make_user)
    u.call_enabled = True
    u.quiet_start = u.quiet_end = None
    reminder = await session.scalar(select(Reminder))
    reminder.channel = Channel.call
    await session.commit()
    bot, calls = FakeBot(), FakeCalls()
    settings = _settings(call_max_attempts=2, call_retry_minutes=0)
    worker = Worker(
        bot,
        settings,
        make_sessionmaker(engine),
        ReminderSender(bot, settings, FakeTTS(), calls, RateLimiter(None)),
        calls,
        None,
    )
    await worker.process_reminders()
    assert calls.requested == [reminder.id] and bot.sent == []
    calls.results = [CallResult(reminder.id, 1, "no_answer")]
    await worker.process_call_results()
    await worker.process_reminders()
    assert calls.requested == [reminder.id, reminder.id]
    calls.results = [CallResult(reminder.id, 2, "no_answer")]
    await worker.process_call_results()
    assert len(bot.sent) == 1 and bot.sent[0][0] == "message"


async def test_worker_overdue_once(engine, session, make_user):
    u, _, task = await _setup(session, make_user)
    task.due_at = timeutil.now_utc() - timedelta(minutes=1)
    await session.commit()
    bot = FakeBot()
    settings = _settings()
    worker = Worker(
        bot,
        settings,
        make_sessionmaker(engine),
        ReminderSender(bot, settings, None, None, RateLimiter(None)),
        None,
        None,
    )
    await worker.process_overdue()
    await worker.process_overdue()
    assert len(bot.sent) == 1
