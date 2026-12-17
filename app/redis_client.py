import redis
from functools import lru_cache
from app.config import settings


@lru_cache
def get_redis():

    return redis.Redis.from_url(
        settings().redis_url,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5
    )