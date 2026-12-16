import urllib.error

import pytest
from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from app.api import search as search_api
from app.services import elasticsearch_search as es
from app.utils import cache


def test_parse_search_params_defaults_and_normalization():
    params = es.parse_search_params({})
    assert params["q"] == ""
    assert params["log_type"] is None
    assert params["page"] == 1
    assert params["size"] == 20
    assert params["sort"] == "recent"
    assert params["date_from"] is None and params["date_to"] is None

    params = es.parse_search_params(
        {
            "q": "  temperature  ",
            "log_type": "CAPTEURS",
            "severity": "CRITICAL",
            "zone": "Z1",
            "entity_id": "CAP-1",
            "sort": "OLDEST",
            "page": "2",
            "size": "50",
            "from": "2026-01-01T00:00:00Z",
            "to": "2026-01-01T01:00:00Z",
        }
    )
    assert params["q"] == "temperature"
    assert params["log_type"] == "capteurs"
    assert params["severity"] == "critical"
    assert params["sort"] == "oldest"
    assert params["page"] == 2
    assert params["size"] == 50
    assert params["date_from"].isoformat() == "2026-01-01T00:00:00+00:00"
    assert params["date_to"] > params["date_from"]


@pytest.mark.parametrize(
    "args, message",
    [
        ({"log_type": "inconnu"}, "Unknown log_type"),
        ({"sort": "price"}, "Unknown sort"),
        ({"size": "0"}, "size must be between 1 and 100"),
        ({"size": "101"}, "size must be between 1 and 100"),
        ({"page": "0"}, "page must be at least 1"),
        ({"page": "abc"}, "page must be an integer"),
        ({"from": "not-a-date"}, "from must be an ISO-8601 date"),
        ({"from": "2026-01-02T00:00:00Z", "to": "2026-01-01T00:00:00Z"}, "from must be before to"),
        ({"q": "x" * 257}, "q is too long"),
    ],
)
def test_parse_search_params_rejects_invalid_values(args, message):
    with pytest.raises(es.SearchValidationError, match=message):
        es.parse_search_params(args)


def test_parse_search_params_max_size_is_customizable():
    with pytest.raises(es.SearchValidationError):
        es.parse_search_params({"size": "11"}, max_size=10)
    assert es.parse_search_params({"size": "10"}, max_size=10)["size"] == 10


def test_parse_suggest_params_limits_query_and_size():
    with pytest.raises(es.SearchValidationError, match="size must be between 1 and 8"):
        es.parse_suggest_params({"q": "te", "size": "50"})
    params = es.parse_suggest_params({"q": "t", "size": "8", "page": "4", "sort": "oldest"})
    assert params["q"] == ""
    assert params["size"] == 8
    assert "page" not in params
    assert "sort" not in params
    assert es.parse_suggest_params({"q": "te"})["q"] == "te"


def _base_params(**overrides):
    params = {
        "q": "",
        "log_type": None,
        "source_file_id": None,
        "severity": None,
        "zone": None,
        "entity_id": None,
        "date_from": None,
        "date_to": None,
        "page": 1,
        "size": 20,
        "sort": "recent",
    }
    params.update(overrides)
    return params


def test_build_query_match_all_when_empty():
    assert es.build_query(_base_params()) == {"match_all": {}}


def test_build_query_with_fuzzy_exact_filters_and_dates():
    params = es.parse_search_params(
        {
            "q": "temperatur",
            "log_type": "capteurs",
            "severity": "critical",
            "zone": "Z1",
            "entity_id": "CAP-1",
            "from": "2026-01-01T00:00:00Z",
            "to": "2026-01-02T00:00:00Z",
        }
    )
    query = es.build_query(params)
    bool_query = query["bool"]
    should = bool_query["should"]
    assert bool_query["minimum_should_match"] == 1
    assert should[0]["multi_match"]["operator"] == "and"
    assert should[0]["multi_match"]["boost"] == 3
    assert should[1]["multi_match"]["operator"] == "or"
    assert should[1]["multi_match"]["fuzziness"] == "AUTO"
    assert should[1]["multi_match"]["prefix_length"] == 1
    assert any("term" in clause and "entity_id" in clause["term"] for clause in should)
    filters = bool_query["filter"]
    assert {"term": {"log_type": {"value": "capteurs", "case_insensitive": True}}} in filters
    assert {"term": {"severity": {"value": "critical", "case_insensitive": True}}} in filters
    assert {"term": {"zone": {"value": "Z1", "case_insensitive": True}}} in filters
    assert {"term": {"entity_id": {"value": "CAP-1", "case_insensitive": True}}} in filters
    date_filter = [clause for clause in filters if "range" in clause][0]["range"]["@timestamp"]
    assert date_filter["gte"] == "2026-01-01T00:00:00+00:00"
    assert date_filter["lte"] == "2026-01-02T00:00:00+00:00"


def test_build_history_document_tracks_cache_hit():
    params = _base_params(q="temperature", log_type="capteurs", page=2, size=5)
    result = {"total": 4, "took_ms": 7}
    document = es.build_history_document(params, result)
    assert document["query"] == "temperature"
    assert document["filters"]["log_types"] == ["capteurs"]
    assert document["filters"]["size"] == 5
    assert document["page"] == 2
    assert document["results_count"] == 4
    assert document["took_ms"] == 7
    assert document["cache_hit"] is False
    assert es.build_history_document(params, result, cache_hit=True)["cache_hit"] is True
    assert document["created_at"].tzinfo is not None


def test_search_logs_builds_request_and_parses_hits(monkeypatch):
    captured = {}

    def fake_post_json(path, body):
        captured["path"] = path
        captured["body"] = body
        return {
            "took": 12,
            "hits": {
                "total": {"value": 3},
                "hits": [
                    {
                        "_index": "sb-logs-capteurs-2026.01",
                        "_id": "doc-1",
                        "_source": {"message": "temperature elevee", "value": 35},
                    }
                ],
            },
        }

    monkeypatch.setattr(es, "post_json", fake_post_json)
    params = es.parse_search_params({"q": "temperature", "page": "2", "size": "2", "sort": "oldest"})
    result = es.search_logs(params)
    assert captured["path"] == "/" + es.SEARCH_INDEX_PATTERN + "/_search"
    assert captured["body"]["from"] == 2
    assert captured["body"]["size"] == 2
    assert captured["body"]["sort"] == [{"@timestamp": "asc"}]
    assert captured["body"]["track_total_hits"] is True
    assert result == {
        "results": [
            {
                "message": "temperature elevee",
                "value": 35,
                "_index": "sb-logs-capteurs-2026.01",
                "_id": "doc-1",
            }
        ],
        "total": 3,
        "page": 2,
        "size": 2,
        "took_ms": 12,
    }


def test_search_logs_handles_404_and_backend_errors(monkeypatch):
    def missing(*_args):
        raise urllib.error.HTTPError("http://es", 404, "Not Found", {}, None)

    monkeypatch.setattr(es, "post_json", missing)
    params = es.parse_search_params({})
    assert es.search_logs(params) == {
        "results": [],
        "total": 0,
        "page": 1,
        "size": 20,
        "took_ms": 0,
    }

    def not_found_http_error(*_args):
        error = urllib.error.HTTPError("http://es", 500, "Boom", {}, None)
        raise error

    monkeypatch.setattr(es, "post_json", not_found_http_error)
    with pytest.raises(es.SearchBackendError, match="Elasticsearch search failed"):
        es.search_logs(params)

    def unavailable(*_args):
        raise es.ElasticsearchError("connection refused")

    monkeypatch.setattr(es, "post_json", unavailable)
    with pytest.raises(es.SearchBackendError, match="connection refused"):
        es.search_logs(params)


def test_suggest_values_prefix_priority_dedupe_and_limit(monkeypatch):
    calls = []

    def fake_post_json(path, body):
        calls.append((path, body))
        return {
            "took": 5,
            "aggregations": {
                "prefix_zone": {"values": {"buckets": [{"key": "Z1", "doc_count": 7}]}},
                "fuzzy_zone": {"values": {"buckets": [{"key": "Z1", "doc_count": 2}, {"key": "Z2", "doc_count": 1}]}},
                "prefix_message_keyword": {"values": {"buckets": [{"key": "Zone chaude", "doc_count": 4}]}},
            },
        }

    monkeypatch.setattr(es, "post_json", fake_post_json)
    params = es.parse_suggest_params({"q": "z1", "size": "2"})
    result = es.suggest_values(params)
    assert calls and calls[0][0] == "/" + es.SEARCH_INDEX_PATTERN + "/_search"
    assert result == {
        "suggestions": [
            {"value": "Z1", "field": "zone", "count": 7},
            {"value": "Zone chaude", "field": "message", "count": 4},
        ],
        "took_ms": 5,
    }


def test_suggest_values_empty_query_404_and_errors(monkeypatch):
    called = []

    def fake_post_json(*_args):
        called.append(1)
        return {}

    monkeypatch.setattr(es, "post_json", fake_post_json)
    assert es.suggest_values(es.parse_suggest_params({"q": ""})) == {
        "suggestions": [],
        "took_ms": 0,
    }
    assert not called

    def missing(*_args):
        raise urllib.error.HTTPError("http://es", 404, "Not Found", {}, None)

    monkeypatch.setattr(es, "post_json", missing)
    assert es.suggest_values(es.parse_suggest_params({"q": "te"})) == {
        "suggestions": [],
        "took_ms": 0,
    }

    def unavailable(*_args):
        raise es.ElasticsearchError("down")

    monkeypatch.setattr(es, "post_json", unavailable)
    with pytest.raises(es.SearchBackendError):
        es.suggest_values(es.parse_suggest_params({"q": "te"}))


def test_search_route_success_records_history(client, monkeypatch):
    monkeypatch.setattr(
        search_api,
        "cached_value",
        lambda key, ttl, producer: (producer(), False),
    )
    monkeypatch.setattr(
        search_api,
        "search_logs",
        lambda params: {
            "results": [{"message": "ok"}],
            "total": 1,
            "page": params["page"],
            "size": params["size"],
            "took_ms": 4,
        },
    )
    recorded = []
    monkeypatch.setattr(
        search_api,
        "record_search",
        lambda document: recorded.append(document) or "hist-1",
    )
    response = client.get("/api/v1/search?q=temperature&log_type=capteurs&size=5")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["total"] == 1
    assert payload["history_id"] == "hist-1"
    assert payload["cache_hit"] is False
    assert len(recorded) == 1
    assert recorded[0]["query"] == "temperature"
    assert recorded[0]["cache_hit"] is False
    assert recorded[0]["filters"]["log_types"] == ["capteurs"]


def test_search_route_uses_cache_and_records_hit(client, monkeypatch):
    fake = type(
        "FakeRedis",
        (),
        {
            "values": {},
            "get": lambda self, key: self.values.get(key),
            "setex": lambda self, key, ttl, value: self.values.__setitem__(key, value),
        },
    )()
    monkeypatch.setattr(cache, "get_client", lambda: fake)
    search_calls = []
    monkeypatch.setattr(
        search_api,
        "search_logs",
        lambda params: search_calls.append(params)
        or {
            "results": [{"message": "temperature"}],
            "total": 1,
            "page": params["page"],
            "size": params["size"],
            "took_ms": 3,
        },
    )
    recorded = []
    monkeypatch.setattr(
        search_api,
        "record_search",
        lambda document: recorded.append(document) or "hist-%d" % len(recorded),
    )
    first = client.get("/api/v1/search?q=temperature&size=5")
    second = client.get("/api/v1/search?q=temperature&size=5")
    assert first.status_code == 200 and second.status_code == 200
    first_payload = first.get_json()
    second_payload = second.get_json()
    assert first_payload["cache_hit"] is False
    assert second_payload["cache_hit"] is True
    assert first_payload["history_id"] == "hist-1"
    assert second_payload["history_id"] == "hist-2"
    assert first_payload["results"] == second_payload["results"]
    assert len(search_calls) == 1
    assert [document["cache_hit"] for document in recorded] == [False, True]
    assert any(key.startswith("elk:search:v1:") for key in fake.values)


def test_search_route_handles_validation_backend_and_mongo_errors(client, monkeypatch):
    invalid = client.get("/api/v1/search?from=2026-01-02T00:00:00Z&to=2026-01-01T00:00:00Z")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_SEARCH_PARAMS"

    monkeypatch.setattr(
        search_api,
        "cached_value",
        lambda key, ttl, producer: (producer(), False),
    )

    def backend_fail(_params):
        raise es.SearchBackendError("ES down")

    monkeypatch.setattr(search_api, "search_logs", backend_fail)
    unavailable = client.get("/api/v1/search?q=temperature")
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "ELASTICSEARCH_UNAVAILABLE"

    monkeypatch.setattr(
        search_api,
        "search_logs",
        lambda params: {"results": [], "total": 0, "page": 1, "size": 20, "took_ms": 0},
    )

    def mongo_fail(_document):
        raise PyMongoError("mongo down")

    monkeypatch.setattr(search_api, "record_search", mongo_fail)
    database_down = client.get("/api/v1/search?q=temperature")
    assert database_down.status_code == 503
    assert database_down.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"


def test_search_route_survives_redis_outage(client, monkeypatch):
    class BrokenRedis:
        def get(self, key):
            raise RedisError("redis down")

        def setex(self, key, ttl, value):
            raise RedisError("redis down")

    monkeypatch.setattr(cache, "get_client", lambda: BrokenRedis())
    monkeypatch.setattr(
        search_api,
        "search_logs",
        lambda params: {"results": [], "total": 0, "page": 1, "size": 20, "took_ms": 0},
    )
    monkeypatch.setattr(search_api, "record_search", lambda document: "hist-1")
    response = client.get("/api/v1/search?q=temperature")
    assert response.status_code == 200
    assert response.get_json()["cache_hit"] is False


def test_suggest_route_cache_empty_and_errors(client, monkeypatch):
    empty = client.get("/api/v1/suggest?q=t")
    assert empty.status_code == 200
    assert empty.get_json() == {"suggestions": [], "took_ms": 0, "cache_hit": False}

    captured = {}

    def fake_cached(key, ttl, producer):
        captured["key"] = key
        captured["ttl"] = ttl
        return producer(), False

    monkeypatch.setattr(search_api, "cached_value", fake_cached)
    monkeypatch.setattr(
        search_api,
        "suggest_values",
        lambda params: {"suggestions": [{"value": "Z1", "field": "zone", "count": 1}], "took_ms": 2},
    )
    response = client.get("/api/v1/suggest?q=Zo&zone=Z1")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["cache_hit"] is False
    assert payload["suggestions"][0]["value"] == "Z1"
    assert captured["ttl"] == 30
    assert captured["key"].startswith("elk:suggest:v1:")
    assert "zone" in captured["key"] or captured["key"].startswith("elk:suggest:v1:")

    invalid = client.get("/api/v1/suggest?q=te&log_type=inconnu")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_SUGGEST_PARAMS"

    def backend_fail(_params):
        raise es.SearchBackendError("ES down")

    monkeypatch.setattr(search_api, "suggest_values", backend_fail)
    unavailable = client.get("/api/v1/suggest?q=te")
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "ELASTICSEARCH_UNAVAILABLE"


def test_history_route_success_and_errors(client, monkeypatch):
    captured = {}

    def fake_list(page, size, query):
        captured.update(page=page, size=size, query=query)
        return {"results": [{"id": "1"}], "total": 1, "page": page, "size": size}

    monkeypatch.setattr(search_api, "list_searches", fake_list)
    response = client.get("/api/v1/history?page=2&size=5&q=temp")
    assert response.status_code == 200
    assert captured == {"page": 2, "size": 5, "query": "temp"}
    assert response.get_json()["total"] == 1

    invalid = client.get("/api/v1/history?page=abc")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_PAGINATION"

    def mongo_fail(*_args):
        raise RuntimeError("mongo down")

    monkeypatch.setattr(search_api, "list_searches", mongo_fail)
    unavailable = client.get("/api/v1/history")
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"
