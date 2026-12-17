import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject
from aiogram.types import User as TgUser
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot import notify
from app.config import Settings
from app.db.models import Space
from app.i18n import LANGS, Translator, t
from app.services import permissions
from app.services import spaces as space_service
from app.services import users as user_service
from app.services.events import drain

log = logging.getLogger(__name__)
Handler = Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]]


class DbSessionMiddleware(BaseMiddleware):
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self.sessionmaker = sessionmaker

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        async with self.sessionmaker() as session:
            data["session"] = session
            try:
                result = await handler(event, data)
            except Exception:
                await session.rollback()
                raise
            await session.commit()
            events = drain(session)
            if events and "bot" in data:
                await notify.dispatch(data["bot"], session, events)
            return result


class UserMiddleware(BaseMiddleware):
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def __call__(self, handler: Handler, event: TelegramObject, data: dict[str, Any]) -> Any:
        tg_user: TgUser | None = data.get("event_from_user")
        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        allowed = self.settings.allowed_users
        if allowed and tg_user.id not in allowed:
            lang = tg_user.language_code if tg_user.language_code in LANGS else None
            if isinstance(event, Message) and event.chat.type == "private":
                await event.answer(t(lang, "access.denied"))
            elif isinstance(event, CallbackQuery):
                await event.answer(t(lang, "access.denied"), show_alert=True)
            return None

        session: AsyncSession = data["session"]
        lang = tg_user.language_code if tg_user.language_code in LANGS else self.settings.default_language
        user, created = await user_service.get_or_create(
            session,
            telegram_id=tg_user.id,
            username=tg_user.username,
            full_name=tg_user.full_name,
            language=lang,
            timezone=self.settings.default_timezone,
        )
        space: Space = await space_service.active_space(session, user)
        data["user"] = user
        data["space"] = space
        data["ctx"] = await permissions.context(session, user, space.id)
        data["is_new_user"] = created
        data["_"] = Translator(user.language)
        return await handler(event, data)
