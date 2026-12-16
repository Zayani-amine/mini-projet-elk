from datetime import datetime, timezone

import pytest
from redis.exceptions import RedisError

from app.utils import cache


class FakeRedis:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.set_calls = []
        self.get_error = None
        self.set_error = None

    def get(self, key):
        if self.get_error:
            raise self.get_error
        return self.values.get(key)

    def setex(self, key, ttl, value):
        if self.set_error:
            raise self.set_error
        self.set_calls.append((key, ttl, value))
        self.values[key] = value


def test_make_key_is_deterministic_and_handles_payload():
    assert cache.make_key("prefix") == "prefix"
    assert cache.make_key("prefix:", None) == "prefix:"
    first = cache.make_key("elk:search:v1", {"b": 2, "a": 1})
    second = cache.make_key("elk:search:v1", {"a": 1, "b": 2})
    assert first == second
    assert first.startswith("elk:search:v1:")
    assert len(first.split(":")[-1]) == 40
    stamped = cache.make_key("elk:kpi:v3", {"when": datetime(2026, 1, 1, tzinfo=timezone.utc)})
    assert stamped.startswith("elk:kpi:v3:")


def test_cached_value_miss_then_hit(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(cache, "get_client", lambda: fake)
    calls = []

    def producer():
        calls.append(1)
        return {"items": [1, 2], "ok": True}

    value, hit = cache.cached_value("key", 60, producer)
    assert (value, hit) == ({"items": [1, 2], "ok": True}, False)
    assert len(calls) == 1
    assert fake.set_calls[0][0] == "key"
    assert fake.set_calls[0][1] == 60

    value_again, hit_again = cache.cached_value("key", 60, producer)
    assert value_again == {"items": [1, 2], "ok": True}
    assert hit_again is True
    assert len(calls) == 1


def test_cached_value_ignores_invalid_json(monkeypatch):
    fake = FakeRedis({"key": "{not-json"})
    monkeypatch.setattr(cache, "get_client", lambda: fake)
    value, hit = cache.cached_value("key", 10, lambda: {"fresh": 1})
    assert value == {"fresh": 1}
    assert hit is False


def test_cached_value_survives_redis_errors(monkeypatch):
    fake = FakeRedis()
    fake.get_error = RedisError("down")
    monkeypatch.setattr(cache, "get_client", lambda: fake)
    value, hit = cache.cached_value("key", 10, lambda: {"fresh": 1})
    assert value == {"fresh": 1}
    assert hit is False

    fake.get_error = None
    fake.set_error = RedisError("write down")
    value, hit = cache.cached_value("other", 10, lambda: [1, 2])
    assert value == [1, 2]
    assert hit is False


def test_get_client_builds_redis_client_with_timeouts(monkeypatch):
    captured = {}

    class FakeClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache.redis, "Redis", FakeClient)
    monkeypatch.setenv("REDIS_HOST", "cache-host")
    monkeypatch.setenv("REDIS_PORT", "6380")
    client = cache.get_client()
    assert isinstance(client, FakeClient)
    assert captured == {
        "host": "cache-host",
        "port": 6380,
        "db": 0,
        "socket_timeout": 1,
        "socket_connect_timeout": 1,
        "decode_responses": True,
    }
    assert cache.get_client() is client
