import asyncio
import logging
from functools import lru_cache

from redis.asyncio import Redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class RedisClient:
    def __init__(self):
        self._client: Redis | None = None
        self._is_fallback = False
        self._settings = get_settings()

    async def _connect_real(self) -> Redis:
        """Attempt a connection to the configured Redis Cloud endpoint."""
        client = Redis(
            host=self._settings.redis_host,
            port=self._settings.redis_port,
            db=self._settings.redis_db,
            password=self._settings.redis_password,
            ssl=self._settings.redis_ssl,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
            retry_on_timeout=False,
        )
        await client.ping()
        return client

    @staticmethod
    def _connect_fallback() -> Redis:
        """In-process Redis fallback (supports streams, consumer groups, pub/sub)."""
        from fakeredis.aioredis import FakeRedis

        return FakeRedis(decode_responses=True)

    async def initialize(self) -> None:
        """Initialize Redis connection.

        Preference order:
        1. Real Redis Cloud endpoint (REDIS_HOST) - persistent and shared.
        2. REDIS_HOST=fakeredis - explicit in-process mode.
        3. Real endpoint unreachable -> automatic fakeredis fallback so the app
           keeps working (e.g. Redis Cloud instance paused or DNS missing).
        """
        if self._client is not None:
            return

        if self._settings.redis_host != "fakeredis":
            try:
                self._client = await self._connect_real()
                logger.info(
                    "Connected to Redis Cloud at %s:%s",
                    self._settings.redis_host,
                    self._settings.redis_port,
                )
                return
            except Exception as e:
                logger.warning(
                    "Redis Cloud %s:%s unreachable (%s) - falling back to "
                    "in-memory fakeredis. Sessions reset on restart until the "
                    "Redis Cloud instance is resumed.",
                    self._settings.redis_host,
                    self._settings.redis_port,
                    e,
                )

        self._client = self._connect_fallback()
        self._is_fallback = True
        logger.info("Using in-memory fakeredis")

    async def shutdown(self) -> None:
        """Shutdown Redis connection."""
        if self._client is not None:
            await self._client.close()
            self._client = None
            logger.info("Disconnected from Redis")
        get_redis.cache_clear()

    @property
    def client(self) -> Redis:
        """Return initialized Redis client."""
        if self._client is None:
            raise RuntimeError("Redis client not initialized. Call initialize() first.")
        return self._client

    @property
    def is_fallback(self) -> bool:
        """True when using in-memory fakeredis instead of Redis Cloud."""
        return self._is_fallback


@lru_cache()
def get_redis() -> RedisClient:
    """Get the Redis client instance."""
    return RedisClient()
