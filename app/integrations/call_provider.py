import json
from dataclasses import asdict, dataclass
from typing import Protocol

from redis.asyncio import Redis

from app.config import Settings
from app.db.models import Reminder

CALLS_QUEUE = "calls:queue"
CALLS_RESULTS = "calls:results"


@dataclass(slots=True)
class CallRequest:
    reminder_id: int
    telegram_id: int
    username: str | None
    audio_path: str
    attempt: int


@dataclass(slots=True)
class CallResult:
    reminder_id: int
    attempt: int
    status: str
    detail: str = ""


ANSWERED = "answered"
NO_ANSWER = "no_answer"
DECLINED = "declined"
FAILED = "failed"


class CallProvider(Protocol):
    async def request_call(self, reminder: Reminder, audio_path: str) -> None: ...

    async def fetch_results(self, limit: int = 50) -> list[CallResult]: ...


class UserbotCallProvider:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def request_call(self, reminder: Reminder, audio_path: str) -> None:
        req = CallRequest(
            reminder_id=reminder.id,
            telegram_id=reminder.user.telegram_id,
            username=reminder.user.username,
            audio_path=audio_path,
            attempt=reminder.attempts,
        )
        await self.redis.rpush(CALLS_QUEUE, json.dumps(asdict(req)))

    async def fetch_results(self, limit: int = 50) -> list[CallResult]:
        results = []
        for _ in range(limit):
            raw = await self.redis.lpop(CALLS_RESULTS)
            if raw is None:
                break
            try:
                results.append(CallResult(**json.loads(raw)))
            except (TypeError, ValueError):
                continue
        return results


def make_call_provider(settings: Settings, redis: Redis | None) -> CallProvider | None:
    if not settings.calls_enabled or redis is None:
        return None
    return UserbotCallProvider(redis)
