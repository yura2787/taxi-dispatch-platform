"""The cache of the real settings: one Redis for every process, which cannot hang."""

from config.settings import base as base_settings

DEFAULT = base_settings.CACHES["default"]


def test_real_settings_share_one_redis_cache_apart_from_realtime():
    assert DEFAULT["BACKEND"] == "django.core.cache.backends.redis.RedisCache"
    # DB 1 and a prefix: realtime keeps its state in DB 0.
    assert DEFAULT["LOCATION"].endswith("/1")
    assert DEFAULT["KEY_PREFIX"] == "core"


def test_hung_redis_fails_fast_instead_of_hanging_the_workers():
    assert DEFAULT["OPTIONS"]["socket_connect_timeout"] <= 5
    assert DEFAULT["OPTIONS"]["socket_timeout"] <= 5
