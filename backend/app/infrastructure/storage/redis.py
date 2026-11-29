import asyncio
import logging
from functools import lru_cache

from redis.asyncio import Redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Seconds to wait before retrying the real Redis after falling back
_RECONNECT_INTERVAL_SECONDS = 60


class RedisClient:
    """Redis client with graceful in-memory fallback.

    When the configured Redis server is unreachable (network hiccup, paused
    instance, DNS failure), we transparently fall back to ``fakeredis`` so the
    application keeps working. A background task keeps probing the real Redis
    and re-connects automatically once it becomes reachable again.
    """

    def __init__(self):
        self._client: Redis | None = None
        self._is_fallback = False
        self._settings = get_settings()
        self._reconnect_task: asyncio.Task | None = None

    @property
    def is_fallback(self) -> bool:
        """True when currently serving from the in-memory fallback."""
        return self._is_fallback

    def _build_real_client(self) -> Redis:
        kwargs = dict(
            host=self._settings.redis_host,
            port=self._settings.redis_port,
            db=self._settings.redis_db,
            password=self._settings.redis_password,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
        )
        if self._settings.redis_ssl:
            kwargs["ssl"] = True
        return Redis(**kwargs)

    def _build_fallback_client(self) -> Redis | None:
        try:
            import fakeredis

            fake_cls = getattr(fakeredis, "FakeAsyncRedis", None)
            if fake_cls is None:  # older fakeredis versions
                from fakeredis import aioredis as _aioredis

                fake_cls = _aioredis.FakeRedis
            logger.warning("Redis unavailable - using in-memory fakeredis fallback")
            return fake_cls(decode_responses=True)
        except ImportError:
            logger.error("fakeredis not installed and Redis unreachable")
            return None

    async def _connect_real(self) -> bool:
        """Try to connect to the real Redis. Returns True on success."""
        try:
            client = self._build_real_client()
            await asyncio.wait_for(client.ping(), timeout=5)
            self._client = client
            self._is_fallback = False
            logger.info(
                "Successfully connected to Redis at %s:%s",
                self._settings.redis_host,
                self._settings.redis_port,
            )
            return True
        except Exception as e:
            logger.warning("Redis connection failed: %s", e)
            return False

    async def _reconnect_loop(self) -> None:
        """Periodically retry the real Redis while running on fallback."""
        while True:
            await asyncio.sleep(_RECONNECT_INTERVAL_SECONDS)
            try:
                if await self._connect_real():
                    logger.info("Redis recovered - switched back from fallback")
                    return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning("Redis reconnect attempt failed: %s", e)

    async def initialize(self) -> None:
        """Initialize Redis connection with fallback."""
        if self._client is not None:
            return

        if await self._connect_real():
            return

        fallback = self._build_fallback_client()
        if fallback is not None:
            self._client = fallback
            self._is_fallback = True
            # Keep probing the real Redis in the background
            self._reconnect_task = asyncio.create_task(self._reconnect_loop())
            logger.info("Redis fallback active; will retry real Redis every %ss", _RECONNECT_INTERVAL_SECONDS)
        else:
            # Last resort: raise so callers know persistence is unavailable
            raise RuntimeError("Redis unavailable and fakeredis fallback failed")

    async def shutdown(self) -> None:
        """Shutdown Redis connection."""
        if self._reconnect_task is not None:
            self._reconnect_task.cancel()
            self._reconnect_task = None
        if self._client is not None:
            try:
                await self._client.close()
            except Exception as e:
                logger.warning("Error closing Redis client: %s", e)
            self._client = None
            self._is_fallback = False
            logger.info("Disconnected from Redis")
            # Clear cache for this module
            get_redis.cache_clear()

    @property
    def client(self) -> Redis:
        """Return initialized Redis client"""
        if self._client is None:
            raise RuntimeError("Redis client not initialized. Call initialize() first.")
        return self._client


@lru_cache()
def get_redis() -> RedisClient:
    """Get the Redis client instance."""
    return RedisClient()
