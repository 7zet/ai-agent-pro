import asyncio
import logging

from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web
from redis.asyncio import Redis

from app.bot.factory import create_bot, create_dispatcher, set_commands
from app.config import get_settings
from app.db.session import make_engine, make_sessionmaker
from app.logging import setup_logging

log = logging.getLogger("app")


async def run_polling() -> None:
    settings = get_settings()
    engine = make_engine()
    redis = Redis.from_url(settings.redis_url)
    bot = create_bot(settings)
    dp = create_dispatcher(settings, make_sessionmaker(engine), redis)
    await set_commands(bot)
    await bot.delete_webhook(drop_pending_updates=False)
    log.info("bot started (polling)")
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        await redis.aclose()
        await engine.dispose()


def run_webhook() -> None:
    settings = get_settings()
    engine = make_engine()
    redis = Redis.from_url(settings.redis_url)
    bot = create_bot(settings)
    dp = create_dispatcher(settings, make_sessionmaker(engine), redis)

    async def on_startup(bot) -> None:
        await set_commands(bot)
        await bot.set_webhook(
            settings.webhook_url.rstrip("/") + settings.webhook_path,
            secret_token=settings.webhook_secret.get_secret_value() or None,
            allowed_updates=dp.resolve_used_update_types(),
        )

    async def on_shutdown(bot) -> None:
        await redis.aclose()
        await engine.dispose()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    app = web.Application()
    SimpleRequestHandler(
        dispatcher=dp, bot=bot, secret_token=settings.webhook_secret.get_secret_value() or None
    ).register(app, path=settings.webhook_path)
    setup_application(app, dp, bot=bot)
    web.run_app(app, host=settings.webhook_host, port=settings.webhook_port)


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_json)
    if settings.bot_mode == "webhook":
        run_webhook()
    else:
        asyncio.run(run_polling())


if __name__ == "__main__":
    main()
