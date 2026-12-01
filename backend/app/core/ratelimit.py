"""Rate limit simples por janela fixa no Redis.

Política em falha do Redis: **fail-open com log de erro**. Bloquear todo login quando o
Redis cair derrubaria o produto inteiro; o Argon2 continua limitando a força bruta e o
health check acusa o Redis indisponível.
"""

import hashlib
import logging
from functools import lru_cache

import redis

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def get_redis() -> redis.Redis:
    s = get_settings()
    return redis.Redis.from_url(
        s.redis_url.get_secret_value(), socket_timeout=1.0, socket_connect_timeout=1.0
    )


def _key(scope: str, identifier: str) -> str:
    # Identificadores (e-mail, IP) viram hash: não ficam em claro no Redis.
    digest = hashlib.sha256(identifier.lower().encode()).hexdigest()[:32]
    return f"rl:{scope}:{digest}"


class RateLimiter:
    def __init__(self, scope: str, limit: int, window_seconds: int):
        self.scope, self.limit, self.window = scope, limit, window_seconds

    def is_blocked(self, identifier: str) -> bool:
        try:
            count = get_redis().get(_key(self.scope, identifier))
        except redis.RedisError as exc:
            logger.error("rate limit indisponível (fail-open)", extra={"error": type(exc).__name__})
            return False
        return count is not None and int(count) >= self.limit

    def hit(self, identifier: str) -> None:
        key = _key(self.scope, identifier)
        try:
            pipe = get_redis().pipeline()
            pipe.incr(key)
            pipe.expire(key, self.window, nx=True)
            pipe.execute()
        except redis.RedisError as exc:
            logger.error("rate limit indisponível (fail-open)", extra={"error": type(exc).__name__})

    def reset(self, identifier: str) -> None:
        try:
            get_redis().delete(_key(self.scope, identifier))
        except redis.RedisError:
            pass


def login_limiter() -> RateLimiter:
    s = get_settings()
    return RateLimiter("login", s.login_max_attempts, s.login_window_seconds)
