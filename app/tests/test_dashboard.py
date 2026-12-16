import io
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest
from pymongo.errors import PyMongoError

from app.api import dashboard as dashboard_api
from app.services import dashboard_stats as ds
from app.services.elasticsearch_client import ElasticsearchError
from app.services.elasticsearch_search import SearchBackendError


NOW = datetime(2026, 1, 1, 0, 15, tzinfo=timezone.utc)


def test_resolve_period_presets_and_custom():
    period = ds.resolve_period({}, NOW)
    assert period["key"] == "7d"
    assert period["label"] == "7j"
    assert period["duration_seconds"] == 7 * 24 * 3600
    assert period["interval"] == "1h"
    assert period["from"] == (NOW - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert period["to"] == "2026-01-01T00:15:00Z"

    custom = ds.resolve_period(
        {
            "period": "custom",
            "from": "2026-01-01T00:00:00Z",
            "to": "2026-01-01T02:30:00Z",
        },
        NOW,
    )
    assert custom["label"] == "Personnalisé"
    assert custom["duration_seconds"] == 9000
    assert custom["interval"] == "1h"
    assert custom["key"].startswith("custom:2026-01-01T00:00:00Z:2026-01-01T02:30:00Z")

    short_custom = ds.resolve_period(
        {
            "period": "custom",
            "from": "2026-01-01T00:00:00Z",
            "to": "2026-01-01T01:00:00Z",
        },
        NOW,
    )
    assert short_custom["interval"] == "1m"


@pytest.mark.parametrize(
    "args, message",
    [
        ({"period": "2y"}, "period must be one of"),
        ({"period": "custom"}, "from and to are required"),
        ({"from": "2026-01-01T00:00:00Z"}, "require period=custom"),
        (
            {
                "period": "custom",
                "from": "2026-01-02T00:00:00Z",
                "to": "2026-01-01T00:00:00Z",
            },
            "from must be before to",
        ),
        (
            {
                "period": "custom",
                "from": "2026-01-01T00:00:00Z",
                "to": "2026-04-02T00:00:00Z",
            },
            "cannot exceed 90 days",
        ),
    ],
)
def test_resolve_period_validation_errors(args, message):
    with pytest.raises(ds.PeriodValidationError, match=message):
        ds.resolve_period(args, NOW)


def test_timestamp_helpers():
    assert ds._parse_timestamp(None) is None
    assert ds._parse_timestamp("") is None
    assert ds._parse_timestamp("not-a-date") is None
    assert ds._parse_timestamp("2026-01-01T00:00:00Z") == datetime(
        2026, 1, 1, tzinfo=timezone.utc
    )
    assert ds._parse_timestamp(1767225600000) == datetime(
        2026, 1, 1, tzinfo=timezone.utc
    )
    assert ds._iso(None) is None
    assert ds._iso(NOW) == "2026-01-01T00:15:00Z"
    assert ds._rounded(None) is None
    assert ds._rounded("12.346") == 12.35
    assert ds._age_seconds("2026-01-01T00:14:50Z", NOW) == 10
    assert ds._age_seconds(None, NOW) is None


def test_dashboard_search_handles_success_404_and_errors(monkeypatch):
    monkeypatch.setattr(ds, "post_json", lambda path, body: {"ok": True, "path": path})
    assert ds._search("logs-*", {"size": 0}) == {"ok": True, "path": "/logs-*/_search"}

    def missing(*_args):
        raise urllib.error.HTTPError("http://es", 404, "Not Found", {}, None)

    monkeypatch.setattr(ds, "post_json", missing)
    assert ds._search("logs-*", {}) is None

    def http_error(*_args):
        raise urllib.error.HTTPError("http://es", 500, "Boom", {}, None)

    monkeypatch.setattr(ds, "post_json", http_error)
    with pytest.raises(ds.DashboardBackendError, match="Elasticsearch query failed"):
        ds._search("logs-*", {})

    def backend_error(*_args):
        raise ElasticsearchError("down")

    monkeypatch.setattr(ds, "post_json", backend_error)
    with pytest.raises(ds.DashboardBackendError, match="down"):
        ds._search("logs-*", {})


def test_fetch_temperature_avg(monkeypatch):
    payload = {
        "aggregations": {
            "global_avg": {"value": "22.5"},
            "by_zone": {
                "buckets": [
                    {"key": "TZ1", "avg_value": {"value": "21.234"}},
                    {"key": "TZ2", "avg_value": {"value": None}},
                ]
            },
        }
    }
    monkeypatch.setattr(ds, "_search", lambda index, body: payload)
    result, meta = ds.fetch_temperature_avg(NOW)
    assert result == [{"zone": "TZ1", "avg": 21.23}, {"zone": "TZ2", "avg": None}]
    assert meta["unit"] == "°C"
    assert meta["global_avg"] == 22.5
    assert meta["status"] == "ok"
    assert meta["window"]["to"] == "2026-01-01T00:15:00Z"

    monkeypatch.setattr(ds, "_search", lambda index, body: None)
    result, meta = ds.fetch_temperature_avg(NOW)
    assert result == []
    assert meta["global_avg"] is None
    assert meta["status"] == "no_data"


def test_fetch_critical_alerts_24h(monkeypatch):
    payload = {
        "aggregations": {
            "per_hour": {
                "buckets": [
                    {"key_as_string": "2026-01-01T00:00:00Z", "doc_count": 2},
                    {"key_as_string": "2026-01-01T00:01:00Z", "doc_count": 3},
                ]
            }
        }
    }
    captured = {}

    def fake_search(index, body):
        captured["body"] = body
        return payload

    monkeypatch.setattr(ds, "_search", fake_search)
    result, meta = ds.fetch_critical_alerts_24h(NOW)
    assert result == [
        {"hour": "2026-01-01T00:00:00Z", "day": "2026-01-01T00:00:00Z", "count": 2},
        {"hour": "2026-01-01T00:01:00Z", "day": "2026-01-01T00:01:00Z", "count": 3},
    ]
    assert meta["total"] == 5
    assert meta["status"] == "ok"
    hist = captured["body"]["aggs"]["per_hour"]["date_histogram"]
    assert hist["fixed_interval"] == "1h"
    assert hist["time_zone"] == "UTC"

    monkeypatch.setattr(ds, "_search", lambda index, body: None)
    result, meta = ds.fetch_critical_alerts_24h(NOW)
    assert result == []
    assert meta["total"] == 0
    assert meta["status"] == "no_data"


def test_fetch_energy_realtime(monkeypatch):
    recent = {
        "aggregations": {
            "by_unit_total": {
                "buckets": [
                    {"key": "kWh", "total": {"value": "12.346"}},
                    {"key": "L", "total": {"value": "5"}},
                    {"key": "", "total": {"value": "9"}},
                    {"key": "m3", "total": {"value": None}},
                ]
            },
            "per_minute": {
                "buckets": [
                    {
                        "key_as_string": "2026-01-01T00:14:00Z",
                        "by_unit": {
                            "buckets": [
                                {"key": "kWh", "total": {"value": "1.234"}},
                                {"key": "L", "total": {"value": "2"}},
                            ]
                        },
                    },
                    {
                        "key_as_string": "2026-01-01T00:14:30Z",
                        "by_unit": {"buckets": [{"key": "kWh", "total": {"value": None}}]},
                    },
                ]
            },
        }
    }
    last = {
        "aggregations": {
            "last_reading": {"value_as_string": "2026-01-01T00:14:50Z"}
        }
    }
    calls = iter([recent, last])
    monkeypatch.setattr(ds, "_search", lambda index, body: next(calls))
    value, meta = ds.fetch_energy_realtime(NOW)
    assert value["status"] == "ok"
    assert value["total_kwh"] == 12.35
    assert value["units"] == [{"unit": "kWh", "total": 12.35}, {"unit": "L", "total": 5.0}]
    assert value["buckets"] == [
        {
            "bucket": "2026-01-01T00:14:00Z",
            "minute": "2026-01-01T00:14:00Z",
            "unit": "kWh",
            "total": 1.23,
        },
        {
            "bucket": "2026-01-01T00:14:00Z",
            "minute": "2026-01-01T00:14:00Z",
            "unit": "L",
            "total": 2.0,
        },
    ]
    assert value["last_reading_at"] == "2026-01-01T00:14:50Z"
    assert value["age_seconds"] == 10
    assert value["stale"] is False
    assert meta["total_kwh"] == 12.35
    assert meta["status"] == "ok"

    monkeypatch.setattr(ds, "_search", lambda index, body: None)
    value, meta = ds.fetch_energy_realtime(NOW)
    assert value["total_kwh"] is None
    assert value["units"] == []
    assert value["buckets"] == []
    assert value["stale"] is True
    assert value["status"] == "no_data"
    assert meta["status"] == "no_data"


def test_fetch_occupancy_rate(monkeypatch):
    payload = {
        "aggregations": {
            "global_avg": {"value": "55.5"},
            "by_room": {
                "buckets": [
                    {"key": "R1", "avg_rate": {"value": "50.556"}},
                    {"key": "R2", "avg_rate": {"value": None}},
                ]
            },
        }
    }
    monkeypatch.setattr(ds, "_search", lambda index, body: payload)
    result, meta = ds.fetch_occupancy_rate(NOW)
    assert result == [{"room": "R1", "rate": 50.56}, {"room": "R2", "rate": None}]
    assert meta["global_avg"] == 55.5
    assert meta["unit"] == "%"
    assert meta["status"] == "ok"

    monkeypatch.setattr(ds, "_search", lambda index, body: None)
    result, meta = ds.fetch_occupancy_rate(NOW)
    assert result == []
    assert meta["global_avg"] is None
    assert meta["status"] == "no_data"


def test_fetch_maintenance_forecast_dedupes_and_sorts(monkeypatch):
    payload = {
        "hits": {
            "hits": [
                {
                    "_source": {
                        "equipment_id": "E1",
                        "equipment_type": "pump",
                        "wear_level": "0.876",
                        "predicted_failure": True,
                        "estimated_due_date": "2026-02-01",
                        "@timestamp": "2026-01-01T00:00:00Z",
                    }
                },
                {
                    "_source": {
                        "equipment_id": "E1",
                        "equipment_type": "pump",
                        "wear_level": 0.2,
                        "predicted_failure": False,
                        "estimated_due_date": "2026-03-01",
                        "@timestamp": "2026-01-02T00:00:00Z",
                    }
                },
                {
                    "_source": {
                        "equipment_type": "valve",
                        "wear_level": "0.5",
                        "estimated_due_date": "2026-01-15",
                    }
                },
                {
                    "_source": {
                        "equipment_id": "E3",
                        "estimated_due_date": "2026-01-15",
                    }
                },
            ]
        }
    }
    monkeypatch.setattr(ds, "_search", lambda index, body: payload)
    result, meta = ds.fetch_maintenance_forecast(NOW)
    assert [item["equipment_id"] for item in result] == ["", "E3", "E1"]
    assert result[2] == {
        "equipment_id": "E1",
        "equipment_type": "pump",
        "wear_level": 0.88,
        "predicted_failure": True,
        "estimated_due_date": "2026-02-01",
        "timestamp": "2026-01-01T00:00:00Z",
    }
    assert meta["status"] == "ok"
    assert meta["dedupe"] == "latest_prediction_per_equipment"
    assert meta["window"]["from"] == "2026-01-01"

    monkeypatch.setattr(ds, "_search", lambda index, body: None)
    result, meta = ds.fetch_maintenance_forecast(NOW)
    assert result == []
    assert meta["status"] == "no_data"


def test_cached_kpi_envelopes_and_fallback(monkeypatch):
    monkeypatch.setattr(
        ds,
        "cached_value",
        lambda key, ttl, producer: (
            {"generated_at": "2026-01-01T00:00:00Z", "value": [1], "meta": {"status": "ok"}},
            True,
        ),
    )
    value, meta, hit = ds._cached_kpi("k", 60, lambda: ([1], {"status": "ok"}))
    assert value == [1]
    assert meta == {"status": "ok", "generated_at": "2026-01-01T00:00:00Z", "cache_hit": True}
    assert hit is True

    monkeypatch.setattr(ds, "cached_value", lambda key, ttl, producer: ("raw", False))
    value, meta, hit = ds._cached_kpi("k", 60, lambda: ("raw", {}))
    assert value == "raw"
    assert meta == {"generated_at": None, "cache_hit": False}
    assert hit is False


def test_build_stats_and_maintenance_forecast(monkeypatch):
    hit_flag = {"value": False}

    def fake_cached(key, ttl, producer):
        return producer(), hit_flag["value"]

    monkeypatch.setattr(ds, "cached_value", fake_cached)

    def producer_factory(name):
        def producer(now, period=None):
            return {"name": name}, {"status": "ok", "window": {}}

        return producer

    monkeypatch.setattr(
        ds,
        "KPI_SOURCES",
        (
            ("temperature_avg", "temperature_avg", 60, producer_factory("temperature_avg"), True),
            ("critical_alerts_24h", "critical_alerts_24h", 60, producer_factory("critical_alerts_24h"), True),
            ("energy_realtime", "energy_realtime", 10, producer_factory("energy_realtime"), True),
            ("occupancy_rate", "occupancy_rate", 60, producer_factory("occupancy_rate"), True),
            ("maintenance_forecast", "maintenance_forecast", 300, producer_factory("maintenance_forecast"), False),
        ),
    )
    data = ds.build_stats({})
    assert data["temperature_avg"] == {"name": "temperature_avg"}
    assert data["critical_alerts_daily"] == data["critical_alerts_24h"]
    assert data["maintenance_forecast"] == {"name": "maintenance_forecast"}
    assert data["cache_hit"] is False
    assert data["meta"]["cache_hit"] is False
    assert data["meta"]["period"]["key"] == "7d"
    assert set(data["meta"]["kpis"]) == {
        "temperature_avg",
        "critical_alerts_24h",
        "energy_realtime",
        "occupancy_rate",
        "maintenance_forecast",
    }
    assert data["meta"]["kpis"]["temperature_avg"]["cache_hit"] is False
    assert data["meta"]["kpis"]["temperature_avg"]["generated_at"]

    hit_flag["value"] = True
    data = ds.build_stats({"period": "24h"})
    assert data["cache_hit"] is True
    assert data["meta"]["period"]["key"] == "24h"

    monkeypatch.setattr(
        ds,
        "fetch_maintenance_forecast",
        lambda now: ([{"equipment_id": "E1"}], {"status": "ok"}),
    )
    forecast = ds.build_maintenance_forecast()
    assert forecast["items"] == [{"equipment_id": "E1"}]
    assert forecast["count"] == 1
    assert forecast["meta"]["cache_hit"] is True


def test_stats_and_forecast_routes(client, monkeypatch):
    monkeypatch.setattr(
        dashboard_api,
        "build_stats",
        lambda args: {"temperature_avg": {"global_avg": 22.5}, "cache_hit": True},
    )
    response = client.get("/api/v1/stats?period=24h")
    assert response.status_code == 200
    assert response.get_json()["cache_hit"] is True

    def invalid_period(_args):
        raise ds.PeriodValidationError("bad")

    monkeypatch.setattr(dashboard_api, "build_stats", invalid_period)
    invalid = client.get("/api/v1/stats?period=2y")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_PERIOD"

    def backend_down(_args):
        raise ds.DashboardBackendError("ES down")

    monkeypatch.setattr(dashboard_api, "build_stats", backend_down)
    unavailable = client.get("/api/v1/stats")
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "ELASTICSEARCH_UNAVAILABLE"

    monkeypatch.setattr(
        dashboard_api,
        "build_maintenance_forecast",
        lambda: {"items": [], "count": 0, "cache_hit": False, "meta": {}},
    )
    forecast = client.get("/api/v1/maintenance/forecast")
    assert forecast.status_code == 200
    assert forecast.get_json()["count"] == 0

    def forecast_down():
        raise ds.DashboardBackendError("down")

    monkeypatch.setattr(dashboard_api, "build_maintenance_forecast", forecast_down)
    forecast_error = client.get("/api/v1/maintenance/forecast")
    assert forecast_error.status_code == 503
    assert forecast_error.get_json()["error"]["code"] == "ELASTICSEARCH_UNAVAILABLE"


def test_logs_export_route_success_and_errors(client, monkeypatch):
    captured = {}

    def fake_search(params):
        captured.update(params)
        return {
            "results": [
                {"@timestamp": "2026-01-01T00:00:00Z", "message": "ok", "_id": "1"},
                {"@timestamp": "2026-01-01T00:00:01Z", "message": "hi", "extra": "x"},
            ],
            "total": 2,
        }

    monkeypatch.setattr(dashboard_api, "search_logs", fake_search)
    response = client.get("/api/v1/logs/export?q=temp&size=500&page=4")
    assert response.status_code == 200
    assert response.headers["Content-Disposition"] == "attachment; filename=logs-export.csv"
    assert captured["page"] == 1
    assert captured["size"] == 500
    assert captured["q"] == "temp"
    rows = list(io.StringIO(response.get_data(as_text=True)))
    assert rows[0].strip() == "@timestamp,message,_id,extra"
    assert rows[1].strip() == "2026-01-01T00:00:00Z,ok,1,"
    assert rows[2].strip() == "2026-01-01T00:00:01Z,hi,,x"

    monkeypatch.setattr(
        dashboard_api,
        "search_logs",
        lambda params: {"results": [], "total": 0},
    )
    empty = client.get("/api/v1/logs/export")
    assert empty.status_code == 200
    assert empty.get_data(as_text=True).splitlines()[0] == "@timestamp,_index,_id,message"

    invalid = client.get("/api/v1/logs/export?from=bad")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_SEARCH_PARAMS"

    def backend_fail(_params):
        raise SearchBackendError("ES down")

    monkeypatch.setattr(dashboard_api, "search_logs", backend_fail)
    unavailable = client.get("/api/v1/logs/export")
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "ELASTICSEARCH_UNAVAILABLE"


class _FakeCursor:
    def __init__(self, documents):
        self.documents = documents

    def __iter__(self):
        return iter(self.documents)

    def sort(self, *_args):
        return self

    def skip(self, value):
        self.documents = self.documents[value:]
        return self

    def limit(self, value):
        self.documents = self.documents[:value]
        return self


class _FakeFilesCollection:
    def __init__(self, documents, error=None):
        self.documents = documents
        self.error = error
        self.find_args = []

    def count_documents(self, query):
        if self.error:
            raise self.error
        assert query == {}
        return len(self.documents)

    def find(self, query, projection):
        if self.error:
            raise self.error
        self.find_args.append((query, projection))
        return _FakeCursor(list(self.documents))


def test_list_files_route_success_and_errors(client, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    collection = _FakeFilesCollection(
        [
            {"_id": "a", "original_name": "a.csv", "uploaded_at": now},
            {"_id": "b", "original_name": "b.csv", "uploaded_at": now},
            {"_id": "c", "original_name": "c.csv", "uploaded_at": now},
        ]
    )
    monkeypatch.setattr(dashboard_api, "get_files_collection", lambda: collection)
    response = client.get("/api/v1/files?page=2&size=2")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["total"] == 3
    assert payload["page"] == 2
    assert payload["size"] == 2
    assert payload["files"] == [
        {
            "original_name": "c.csv",
            "uploaded_at": "2026-01-01T00:00:00+00:00",
            "file_id": "c",
            "preview": [],
        }
    ]
    assert collection.find_args == [({}, {"preview": 0})]

    invalid = client.get("/api/v1/files?page=0")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_PAGINATION"

    broken = _FakeFilesCollection([], error=PyMongoError("mongo down"))
    monkeypatch.setattr(dashboard_api, "get_files_collection", lambda: broken)
    unavailable = client.get("/api/v1/files")
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"
