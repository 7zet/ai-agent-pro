import asyncio

from redis.asyncio import Redis

from app.bot.factory import create_bot
from app.config import get_settings
from app.db.session import make_engine, make_sessionmaker
from app.integrations.call_provider import make_call_provider
from app.integrations.tts import make_tts
from app.logging import setup_logging
from app.scheduler.sender import ReminderSender
from app.scheduler.worker import Worker
from app.services.ratelimit import RateLimiter


async def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level, settings.log_json)
    engine = make_engine()
    redis = Redis.from_url(settings.redis_url)
    bot = create_bot(settings)
    calls = make_call_provider(settings, redis)
    sender = ReminderSender(bot, settings, make_tts(settings), calls, RateLimiter(redis))
    worker = Worker(bot, settings, make_sessionmaker(engine), sender, calls, redis)
    try:
        await worker.run_forever()
    finally:
        await bot.session.close()
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
