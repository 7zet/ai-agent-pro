import asyncio
import contextlib
import logging
from datetime import timedelta
from html import escape

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot import keyboards as kb
from app.bot.render import task_card, task_line
from app.config import Settings
from app.db.models import Channel, Reminder, ReminderStatus, Space
from app.i18n import Translator
from app.integrations.call_provider import ANSWERED, CallProvider
from app.scheduler.sender import ReminderSender
from app.services import reminders as rem_service
from app.services import timeutil

log = logging.getLogger("worker")
LOCK_KEY = "worker:tick"


class Worker:
    def __init__(
        self,
        bot: Bot,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        sender: ReminderSender,
        calls: CallProvider | None,
        redis: Redis | None,
    ) -> None:
        self.bot = bot
        self.settings = settings
        self.sessionmaker = sessionmaker
        self.sender = sender
        self.calls = calls
        self.redis = redis

    async def run_forever(self) -> None:
        log.info("worker started, interval=%ss", self.settings.scheduler_interval)
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("tick failed")
            await asyncio.sleep(self.settings.scheduler_interval)

    async def tick(self) -> None:
        if self.redis is not None:
            locked = await self.redis.set(LOCK_KEY, "1", nx=True, ex=max(30, self.settings.scheduler_interval * 3))
            if not locked:
                return
        try:
            await self.process_reminders()
            await self.process_call_results()
            await self.process_overdue()
            await self.process_digests()
        finally:
            if self.redis is not None:
                await self.redis.delete(LOCK_KEY)

    async def process_reminders(self) -> int:
        count = 0
        async with self.sessionmaker() as session:
            reminders = await rem_service.claim_due(session, timeutil.now_utc())
            for reminder in reminders:
                await self.sender.deliver(session, reminder)
                await session.commit()
                count += 1
        return count

    async def process_call_results(self) -> None:
        if self.calls is None:
            return
        results = await self.calls.fetch_results()
        if not results:
            return
        async with self.sessionmaker() as session:
            for result in results:
                reminder = await session.get(Reminder, result.reminder_id)
                if reminder is None:
                    continue
                log.info("call result reminder=%s status=%s", reminder.id, result.status)
                if result.status == ANSWERED or not reminder.task.is_open:
                    with contextlib.suppress(TelegramAPIError):
                        await self.sender.send_text(reminder, silent=True)
                elif reminder.attempts < self.settings.call_max_attempts:
                    reminder.status = ReminderStatus.pending
                    reminder.channel = Channel.call
                    reminder.remind_at = timeutil.now_utc() + timedelta(minutes=self.settings.call_retry_minutes)
                else:
                    reminder.last_error = f"call:{result.status}"[:255]
                    with contextlib.suppress(TelegramAPIError):
                        await self.sender.send_text(reminder)
                await session.commit()

    async def process_overdue(self) -> None:
        async with self.sessionmaker() as session:
            tasks = await rem_service.overdue_tasks(session, timeutil.now_utc())
            for task in tasks:
                task.overdue_notified = True
                space = await session.get(Space, task.space_id)
                for user in rem_service.overdue_recipients(task, space):
                    _ = Translator(user.language)
                    header = (
                        _("overdue.assignee")
                        if user.id == task.assignee_id
                        else _("overdue.creator", name=escape(task.assignee.display_name if task.assignee else "—"))
                    )
                    with contextlib.suppress(TelegramAPIError):
                        await self.bot.send_message(
                            user.telegram_id,
                            header + "\n\n" + task_card(task, user, _),
                            reply_markup=kb.task_kb(task, _),
                        )
            await session.commit()

    async def process_digests(self) -> None:
        now = timeutil.now_utc()
        async with self.sessionmaker() as session:
            for user in await rem_service.users_for_digest(session, now):
                items = await rem_service.digest_for(session, user, now)
                rem_service.mark_digest_sent(user, timeutil.to_local(now, user.timezone).date())
                if not items:
                    continue
                _ = Translator(user.language)
                overdue = [i for i in items if i.overdue]
                today = [i for i in items if not i.overdue]
                lines = [_("digest.title", name=escape(user.full_name or ""))]
                for title, group in (("digest.overdue", overdue), ("digest.today", today)):
                    if group:
                        lines += ["", _(title, count=len(group))]
                        lines += [task_line(i.task, user) + f" · <i>{escape(i.space.name)}</i>" for i in group]
                with contextlib.suppress(TelegramAPIError):
                    await self.bot.send_message(user.telegram_id, "\n".join(lines))
            await session.commit()
