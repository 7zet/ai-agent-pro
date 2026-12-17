import json
import secrets
from dataclasses import asdict, dataclass
from typing import Any

from redis.asyncio import Redis

TTL = 600


@dataclass(slots=True)
class PendingAction:
    id: str
    user_id: int
    space_id: int
    action: str
    args: dict[str, Any]
    summary: str


class PendingStore:
    def __init__(self, redis: Redis | None) -> None:
        self.redis = redis
        self._local: dict[str, str] = {}

    async def put(self, user_id: int, space_id: int, action: str, args: dict, summary: str) -> PendingAction:
        item = PendingAction(secrets.token_hex(6), user_id, space_id, action, args, summary)
        payload = json.dumps(asdict(item), default=str)
        if self.redis is not None:
            await self.redis.set(f"agent:pending:{item.id}", payload, ex=TTL)
        else:
            self._local[item.id] = payload
        return item

    async def pop(self, item_id: str, user_id: int) -> PendingAction | None:
        key = f"agent:pending:{item_id}"
        raw = await self.redis.get(key) if self.redis is not None else self._local.get(item_id)
        if not raw:
            return None
        item = PendingAction(**json.loads(raw))
        if item.user_id != user_id:
            return None
        if self.redis is not None:
            if not await self.redis.delete(key):
                return None
        else:
            self._local.pop(item_id, None)
        return item
