import asyncio
import json
import logging
from dataclasses import asdict
from pathlib import Path

from pyrogram import Client
from redis.asyncio import Redis

from app.integrations.call_provider import CALLS_QUEUE, CALLS_RESULTS, CallRequest
from app.logging import setup_logging
from userbot.caller import Caller
from userbot.config import UserbotSettings

log = logging.getLogger("userbot")


def make_client(settings: UserbotSettings) -> Client:
    Path(settings.workdir).mkdir(parents=True, exist_ok=True)
    session = settings.session.get_secret_value()
    return Client(
        "taskpilot-userbot",
        api_id=settings.api_id,
        api_hash=settings.api_hash.get_secret_value(),
        session_string=session or None,
        phone_number=settings.phone or None,
        workdir=settings.workdir,
        no_updates=False,
    )


async def main() -> None:
    settings = UserbotSettings()
    setup_logging(settings.log_level)
    redis = Redis.from_url(settings.redis_url, socket_timeout=None)
    client = make_client(settings)
    caller = Caller(client, settings.answer_timeout, settings.max_call_seconds)
    await caller.start()
    me = await client.get_me()
    log.info("userbot ready as id=%s", me.id)
    try:
        while True:
            item = await redis.blpop([CALLS_QUEUE], timeout=30)
            if item is None:
                continue
            try:
                req = CallRequest(**json.loads(item[1]))
            except (TypeError, ValueError):
                log.warning("bad call request skipped")
                continue
            log.info("calling for reminder %s (attempt %s)", req.reminder_id, req.attempt)
            result = await caller.call(req)
            log.info("reminder %s call result: %s %s", req.reminder_id, result.status, result.detail)
            await redis.rpush(CALLS_RESULTS, json.dumps(asdict(result)))
    finally:
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
