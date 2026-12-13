"""Safety checks of the shared fixtures in ``conftest.py``."""

import pytest
from redis import Redis

from conftest import TEST_KEY_PREFIX, TEST_REDIS_URL, ensure_test_redis_db


class TestRedisFixtureGuard:
    @pytest.mark.parametrize(
        ("url", "db"),
        [("redis://redis:6379/0", 0), ("redis://redis:6379", 0), ("redis://redis:6379/1", 1)],
        ids=["realtime-dev-db", "no-db", "django-cache-db"],
    )
    def test_refuses_dbs_with_dev_data(self, url, db):
        with pytest.raises(pytest.fail.Exception, match=f"DB {db}"):
            ensure_test_redis_db(url)

    def test_allows_the_test_db(self):
        ensure_test_redis_db("redis://redis:6379/15")

    def test_redis_cache_starts_without_keys_of_its_own(self, redis_cache):
        client = Redis.from_url(TEST_REDIS_URL)

        assert not list(client.scan_iter(f"{TEST_KEY_PREFIX}:*"))

        client.close()

    def test_redis_cache_leaves_other_keys_alone(self, redis_cache):
        # realtime's tests may be using the same DB.
        client = Redis.from_url(TEST_REDIS_URL)
        client.set("realtime-test-key", "1", ex=60)

        redis_cache.set("own", "1")

        assert client.get("realtime-test-key") == b"1"
        client.delete("realtime-test-key")
        client.close()
