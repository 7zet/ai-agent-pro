import time

from redis.asyncio import Redis


class RateLimiter:
    def __init__(self, redis: Redis | None) -> None:
        self.redis = redis
        self._local: dict[str, tuple[int, float]] = {}

    async def hit(self, key: str, limit: int, window: int) -> bool:
        if limit <= 0:
            return True
        bucket = int(time.time() // window)
        full = f"rl:{key}:{bucket}"
        if self.redis is not None:
            count = await self.redis.incr(full)
            if count == 1:
                await self.redis.expire(full, window + 5)
            return count <= limit
        count, _ = self._local.get(full, (0, 0.0))
        self._local[full] = (count + 1, time.time())
        return count + 1 <= limit
