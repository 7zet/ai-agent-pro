import contextlib
from datetime import datetime, time, timedelta

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.db.models import User
from app.services import timeutil


async def safe_edit(call: CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None) -> None:
    if not isinstance(call.message, Message):
        return
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc):
            await call.message.answer(text, reply_markup=markup)


async def safe_answer(call: CallbackQuery, text: str | None = None, alert: bool = False) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text, show_alert=alert)


def preset_time(preset: str, user: User) -> datetime:
    zone = timeutil.tz(user.timezone)
    now = timeutil.now_utc().astimezone(zone)
    if preset == "today18":
        dt = datetime.combine(now.date(), time(18, 0), tzinfo=zone)
        if dt <= now:
            dt += timedelta(days=1)
    elif preset == "in1h":
        dt = now + timedelta(hours=1)
    else:
        dt = datetime.combine(now.date() + timedelta(days=1), time(9, 0), tzinfo=zone)
    return timeutil.to_utc(dt, user.timezone)
