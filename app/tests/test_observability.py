import json
import logging
import sys
import time

import pytest
from prometheus_client import REGISTRY

from app.services import observability as obs


class _FakeElasticsearchResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def test_sanitize_trace_id_accepts_valid_and_rejects_invalid():
    assert obs.sanitize_trace_id("abc-123.X:y_z") == "abc-123.X:y_z"
    assert obs.sanitize_trace_id("a" * 64) == "a" * 64
    assert obs.sanitize_trace_id("a" * 65) == ""
    assert obs.sanitize_trace_id("") == ""
    assert obs.sanitize_trace_id("has space") == ""
    assert obs.sanitize_trace_id("bad/char") == ""


def test_json_formatter_includes_context(monkeypatch):
    record = logging.LogRecord("elk.access", logging.INFO, __file__, 1, "http_request", (), None)
    record.trace_id = "trace-1"
    record.extra_fields = {"status": 200, "endpoint": "/health"}
    line = obs.JsonFormatter().format(record)
    payload = json.loads(line)
    assert payload["level"] == "INFO"
    assert payload["logger"] == "elk.access"
    assert payload["trace_id"] == "trace-1"
    assert payload["status"] == 200
    assert payload["endpoint"] == "/health"
    assert payload["ts"].endswith("Z")

    try:
        raise ValueError("boom")
    except ValueError:
        record.exc_info = sys.exc_info()
    with_exception = json.loads(obs.JsonFormatter().format(record))
    assert "boom" in with_exception["exc_info"]


def test_configure_json_logging_sets_json_handlers(app):
    obs.configure_json_logging(app)
    assert obs.ACCESS_LOGGER.level == logging.INFO
    assert obs.REFRESH_LOGGER.level == logging.INFO
    assert obs.ACCESS_LOGGER.propagate is False
    assert obs.REFRESH_LOGGER.propagate is False
    assert obs.ACCESS_LOGGER.handlers


def test_number_and_zones(monkeypatch):
    assert obs._number("3.5") == 3.5
    assert obs._number(None, 1.5) == 1.5
    assert obs._number("nan") == 0.0
    assert obs._number("inf") == 0.0
    assert obs._number("oops", 2.0) == 2.0
    monkeypatch.setenv("METRICS_ZONES", " A , B ")
    assert obs._zones() == ("A", "B")
    monkeypatch.delenv("METRICS_ZONES", raising=False)
    assert obs._zones() == obs.DEFAULT_ZONES


def test_dependency_check_helpers(monkeypatch):
    class FakeMongoAdmin:
        def __init__(self):
            self.commands = []

        def command(self, name):
            self.commands.append(name)
            return {"ok": 1}

    class FakeMongoClient:
        def __init__(self):
            self.admin = FakeMongoAdmin()
            self.databases = []

        def get_database(self, name):
            self.databases.append(name)
            return self

        def get_collection(self, name):
            return (name, self.databases)

    mongo = FakeMongoClient()
    monkeypatch.setattr(obs, "get_mongo_client", lambda: mongo)
    assert obs._check_mongodb(1) is True
    assert mongo.admin.commands == ["ping"]

    class FakeRedis:
        def __init__(self, result=True):
            self.result = result

        def ping(self):
            return self.result

    monkeypatch.setattr(obs, "get_redis_client", lambda: FakeRedis(True))
    assert obs._check_redis(1) is True
    monkeypatch.setattr(obs, "get_redis_client", lambda: FakeRedis(False))
    with pytest.raises(RuntimeError, match="Redis ping failed"):
        obs._check_redis(1)

    captured = {}

    def fake_urlopen(health_request, timeout):
        captured["url"] = health_request.full_url
        captured["auth"] = health_request.get_header("Authorization")
        captured["timeout"] = timeout
        return _FakeElasticsearchResponse()

    monkeypatch.setenv("ELASTICSEARCH_HOST", "http://es:9200/")
    monkeypatch.setattr(obs.urllib.request, "urlopen", fake_urlopen)
    assert obs._check_elasticsearch(2.5) is True
    assert captured["url"] == "http://es:9200/"
    assert captured["auth"].startswith("Basic ")
    assert captured["timeout"] == 2.5


def test_run_dependency_checks_parallel_success_error_and_timeout(monkeypatch):
    def ok(_timeout):
        return True

    def slow(_timeout):
        time.sleep(0.25)
        return True

    def boom(_timeout):
        raise RuntimeError("x" * 300)

    monkeypatch.setattr(obs, "_check_elasticsearch", ok)
    monkeypatch.setattr(obs, "_check_mongodb", ok)
    monkeypatch.setattr(obs, "_check_redis", ok)
    result = obs.run_dependency_checks(timeout=0.5)
    assert set(result) == {"elasticsearch", "mongodb", "redis"}
    assert all(item["ok"] for item in result.values())

    monkeypatch.setattr(obs, "_check_mongodb", boom)
    result = obs.run_dependency_checks(timeout=0.5)
    assert result["elasticsearch"]["ok"] is True
    assert result["mongodb"]["ok"] is False
    assert len(result["mongodb"]["error"]) == 200
    assert result["redis"]["ok"] is True

    monkeypatch.setattr(obs, "_check_redis", slow)
    result = obs.run_dependency_checks(timeout=0.05)
    assert result["redis"]["ok"] is False
    assert result["redis"]["error"] == "timeout"
    assert result["redis"]["latency_ms"] == 50.0


def test_build_payloads_use_trace_id(app, monkeypatch):
    with app.test_request_context("/health"):
        from flask import g

        g.trace_id = "trace-payload"
        liveness = obs.build_liveness_payload()
        assert liveness == {
            "status": "healthy",
            "service": "webapp",
            "time": liveness["time"],
            "trace_id": "trace-payload",
        }
        monkeypatch.setattr(
            obs,
            "run_dependency_checks",
            lambda timeout=None: {
                "elasticsearch": {"ok": True, "latency_ms": 1.0},
                "mongodb": {"ok": True, "latency_ms": 1.0},
                "redis": {"ok": True, "latency_ms": 1.0},
            },
        )
        healthy = obs.build_health_payload()
        assert healthy["status"] == "healthy"
        assert healthy["trace_id"] == "trace-payload"

        monkeypatch.setattr(
            obs,
            "run_dependency_checks",
            lambda timeout=None: {
                "elasticsearch": {"ok": True, "latency_ms": 1.0},
                "mongodb": {"ok": True, "latency_ms": 1.0},
                "redis": {"ok": False, "latency_ms": 50.0, "error": "timeout"},
            },
        )
        degraded = obs.build_health_payload()
        assert degraded["status"] == "degraded"


def test_metrics_query_contains_expected_aggregations():
    body = obs._metrics_query("2026-01-01T00:00:00Z", "2026-01-01T00:15:00Z")
    assert body["size"] == 0
    assert body["query"]["bool"]["filter"][0]["range"]["@timestamp"] == {
        "gte": "2026-01-01T00:00:00Z",
        "lte": "2026-01-01T00:15:00Z",
        "format": "strict_date_time_no_millis",
    }
    aggs = body["aggs"]
    assert set(aggs) == {"temperature", "co2", "energy", "critical_alerts"}
    assert aggs["energy"]["aggs"]["by_zone"]["aggs"]["breached"]["filter"] == {
        "term": {"threshold_breached": True}
    }
    assert aggs["critical_alerts"]["aggs"]["by_zone"]["terms"]["field"] == "zone"


def test_apply_search_metrics_sets_and_removes_series():
    payload = {
        "aggregations": {
            "temperature": {
                "by_zone": {
                    "buckets": [
                        {
                            "key": "TZ1",
                            "max_value": {"value": 35.0},
                            "avg_value": {"value": 27.5},
                        }
                    ]
                }
            },
            "co2": {
                "by_zone": {
                    "buckets": [{"key": "TZ1", "max_value": {"value": 1400.0}}]
                }
            },
            "energy": {
                "by_zone": {
                    "buckets": [
                        {
                            "key": "TZ1",
                            "breached": {"doc_count": 2},
                            "kwh": {"max_value": {"value": 123.5}},
                        }
                    ]
                }
            },
            "critical_alerts": {
                "by_zone": {"buckets": [{"key": "TZ1", "doc_count": 3}]}
            },
        }
    }
    obs.apply_search_metrics(payload, zones=("TZ1", "TZ2"))
    assert REGISTRY.get_sample_value("elk_temperature_max_celsius", {"zone": "TZ1"}) == 35.0
    assert REGISTRY.get_sample_value("elk_temperature_avg_celsius", {"zone": "TZ1"}) == 27.5
    assert REGISTRY.get_sample_value("elk_co2_max_ppm", {"zone": "TZ1"}) == 1400.0
    assert REGISTRY.get_sample_value("elk_energy_overconsumption", {"zone": "TZ1"}) == 2.0
    assert REGISTRY.get_sample_value("elk_energy_overconsumption", {"zone": "TZ2"}) == 0.0
    assert REGISTRY.get_sample_value("elk_energy_max_kwh", {"zone": "TZ1"}) == 123.5
    assert REGISTRY.get_sample_value("elk_critical_alerts_window", {"zone": "TZ1"}) == 3.0
    assert REGISTRY.get_sample_value("elk_temperature_max_celsius", {"zone": "TZ2"}) is None
    assert REGISTRY.get_sample_value("elk_co2_max_ppm", {"zone": "TZ2"}) is None
    assert REGISTRY.get_sample_value("elk_energy_max_kwh", {"zone": "TZ2"}) is None

    obs.apply_search_metrics({"aggregations": {}}, zones=("TZ1", "TZ2"))
    assert REGISTRY.get_sample_value("elk_temperature_max_celsius", {"zone": "TZ1"}) is None
    assert REGISTRY.get_sample_value("elk_temperature_avg_celsius", {"zone": "TZ1"}) is None
    assert REGISTRY.get_sample_value("elk_co2_max_ppm", {"zone": "TZ1"}) is None
    assert REGISTRY.get_sample_value("elk_energy_max_kwh", {"zone": "TZ1"}) is None
    assert REGISTRY.get_sample_value("elk_energy_overconsumption", {"zone": "TZ1"}) == 0.0
    assert REGISTRY.get_sample_value("elk_critical_alerts_window", {"zone": "TZ1"}) == 0.0


def test_refresh_metrics_success_and_failure(monkeypatch):
    calls = []

    def fake_post_json(path, body, timeout=5):
        calls.append((path, body, timeout))
        return {"aggregations": {}}

    checks = {
        "elasticsearch": {"ok": True, "latency_ms": 1.0},
        "mongodb": {"ok": True, "latency_ms": 1.0},
        "redis": {"ok": True, "latency_ms": 1.0},
    }
    monkeypatch.setattr(obs, "post_json", fake_post_json)
    monkeypatch.setattr(obs, "run_dependency_checks", lambda timeout=None: checks)
    assert obs.refresh_metrics() is True
    assert calls and calls[0][0] == "/sb-logs-*,logs-*/_search"
    assert calls[0][2] == 3
    assert REGISTRY.get_sample_value("elk_metrics_refresh_success") == 1.0
    assert REGISTRY.get_sample_value("elk_dependency_up", {"service": "redis"}) == 1.0
    assert REGISTRY.get_sample_value("elk_metrics_last_refresh_timestamp_seconds") > 0

    def failing_post_json(*_args, **_kwargs):
        raise RuntimeError("ES down")

    checks["redis"] = {"ok": False, "latency_ms": 1.0, "error": "timeout"}
    monkeypatch.setattr(obs, "post_json", failing_post_json)
    assert obs.refresh_metrics() is False
    assert REGISTRY.get_sample_value("elk_metrics_refresh_success") == 0.0
    assert REGISTRY.get_sample_value("elk_dependency_up", {"service": "redis"}) == 0.0


def test_middleware_trace_id_and_metrics_exclusion(client):
    response = client.get("/health", headers={"X-Trace-Id": "trace-mid-1"})
    assert response.status_code == 200
    assert response.headers["X-Trace-Id"] == "trace-mid-1"
    assert response.get_json()["trace_id"] == "trace-mid-1"

    generated = client.get("/health", headers={"X-Trace-Id": "bad id"})
    trace_id = generated.headers["X-Trace-Id"]
    assert len(trace_id) == 32
    assert " " not in trace_id

    before = REGISTRY.get_sample_value("elk_http_requests_total", {"method": "GET", "endpoint": "/health", "status": "200"}) or 0.0
    client.get("/health")
    after = REGISTRY.get_sample_value("elk_http_requests_total", {"method": "GET", "endpoint": "/health", "status": "200"}) or 0.0
    assert after == before + 1

    metrics_response = client.get("/metrics")
    assert metrics_response.status_code == 200
    assert metrics_response.mimetype == "text/plain"
    assert "elk_app_info" in metrics_response.get_data(as_text=True)
    assert "elk_metrics_refresh_success" in metrics_response.get_data(as_text=True)
