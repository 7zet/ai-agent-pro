from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import BotCommand
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.llm import OpenAIClient
from app.agent.orchestrator import Agent
from app.agent.pending import PendingStore
from app.bot import errors
from app.bot.handlers import build_router
from app.bot.middlewares import DbSessionMiddleware, UserMiddleware
from app.config import Settings
from app.integrations.stt import make_stt
from app.services.ratelimit import RateLimiter

COMMANDS = {
    "uz": [
        ("new", "Yangi vazifa"),
        ("tasks", "Vazifalar"),
        ("space", "Spacelar"),
        ("settings", "Sozlamalar"),
        ("help", "Yordam"),
    ],
    "ru": [
        ("new", "Новая задача"),
        ("tasks", "Задачи"),
        ("space", "Пространства"),
        ("settings", "Настройки"),
        ("help", "Помощь"),
    ],
    "en": [
        ("new", "New task"),
        ("tasks", "Tasks"),
        ("space", "Spaces"),
        ("settings", "Settings"),
        ("help", "Help"),
    ],
}


def create_bot(settings: Settings) -> Bot:
    return Bot(
        token=settings.bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )


def build_agent(settings: Settings, pending: PendingStore) -> Agent | None:
    if not settings.agent_enabled:
        return None
    llm = OpenAIClient(settings.openai_api_key.get_secret_value(), settings.openai_model, settings.openai_base_url)
    return Agent(
        llm,
        pending,
        history_limit=settings.agent_history_limit,
        max_iterations=settings.agent_max_iterations,
        timeout=settings.agent_timeout,
    )


def create_dispatcher(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    redis: Redis | None,
) -> Dispatcher:
    storage: BaseStorage = RedisStorage(redis) if redis is not None else MemoryStorage()
    dp = Dispatcher(storage=storage)
    dp["settings"] = settings
    dp["redis"] = redis
    dp["sessionmaker"] = sessionmaker
    dp["pending"] = PendingStore(redis)
    dp["limiter"] = RateLimiter(redis)
    dp["stt"] = make_stt(settings)
    dp["agent"] = build_agent(settings, dp["pending"])

    db_mw = DbSessionMiddleware(sessionmaker)
    user_mw = UserMiddleware(settings)
    for observer in (dp.message, dp.callback_query, dp.my_chat_member):
        observer.outer_middleware(db_mw)
        observer.middleware(user_mw)

    dp.include_router(errors.router)
    dp.include_router(build_router())
    return dp


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in COMMANDS["en"]])
    for lang, items in COMMANDS.items():
        await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in items], language_code=lang)
