import logging
from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import FSInputFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import keyboards as kb
from app.config import Settings
from app.db.models import Channel, Reminder, ReminderStatus
from app.i18n import Translator
from app.integrations.call_provider import CallProvider
from app.integrations.tts import ElevenLabsTTS
from app.scheduler.texts import reminder_text, spoken_text
from app.services import reminders as rem_service
from app.services import timeutil
from app.services.ratelimit import RateLimiter

log = logging.getLogger(__name__)
RETRY_DELAY = timedelta(minutes=2)


class ReminderSender:
    def __init__(
        self, bot: Bot, settings: Settings, tts: ElevenLabsTTS | None, calls: CallProvider | None, limiter: RateLimiter
    ) -> None:
        self.bot = bot
        self.settings = settings
        self.tts = tts
        self.calls = calls
        self.limiter = limiter

    async def deliver(self, session: AsyncSession, reminder: Reminder) -> None:
        task, user = reminder.task, reminder.user
        if not task.is_open:
            await rem_service.mark(session, reminder.id, ReminderStatus.cancelled)
            return
        delivery = rem_service.choose_channel(
            reminder,
            user,
            task,
            timeutil.now_utc(),
            calls_available=self.calls is not None,
            tts_available=self.tts is not None,
        )
        try:
            if delivery.channel == Channel.call and await self._call(reminder):
                await rem_service.mark(session, reminder.id, ReminderStatus.sent)
                return
            if delivery.channel in (Channel.voice, Channel.call) and await self._voice(reminder):
                await rem_service.mark(session, reminder.id, ReminderStatus.sent)
                return
            await self.send_text(reminder, silent=delivery.silent)
            await rem_service.mark(session, reminder.id, ReminderStatus.sent)
        except TelegramForbiddenError as exc:
            await rem_service.mark(session, reminder.id, ReminderStatus.failed, str(exc))
        except TelegramRetryAfter as exc:
            reminder.status = ReminderStatus.pending
            reminder.remind_at = timeutil.now_utc() + timedelta(seconds=exc.retry_after + 1)
        except TelegramAPIError as exc:
            log.warning("reminder %s failed: %s", reminder.id, exc)
            if reminder.attempts >= rem_service.MAX_ATTEMPTS:
                await rem_service.mark(session, reminder.id, ReminderStatus.failed, str(exc))
            else:
                reminder.status = ReminderStatus.pending
                reminder.remind_at = timeutil.now_utc() + RETRY_DELAY

    async def send_text(self, reminder: Reminder, silent: bool = False) -> None:
        _ = Translator(reminder.user.language)
        await self.bot.send_message(
            reminder.user.telegram_id,
            reminder_text(reminder),
            reply_markup=kb.reminder_kb(reminder.id, _),
            disable_notification=silent,
        )

    async def _voice(self, reminder: Reminder) -> bool:
        if self.tts is None:
            return False
        if not await self.limiter.hit(f"tts:{reminder.user_id}", self.settings.tts_rate_per_hour, 3600):
            return False
        try:
            ogg, _mp3 = await self.tts.synthesize(spoken_text(reminder))
        except Exception:
            log.exception("tts failed for reminder %s", reminder.id)
            return False
        _ = Translator(reminder.user.language)
        await self.bot.send_voice(
            reminder.user.telegram_id,
            FSInputFile(ogg),
            caption=reminder_text(reminder),
            reply_markup=kb.reminder_kb(reminder.id, _),
        )
        return True

    async def _call(self, reminder: Reminder) -> bool:
        if self.calls is None or self.tts is None:
            return False
        try:
            _ogg, mp3 = await self.tts.synthesize(spoken_text(reminder))
            await self.calls.request_call(reminder, str(mp3))
        except Exception:
            log.exception("call request failed for reminder %s", reminder.id)
            return False
        return True
