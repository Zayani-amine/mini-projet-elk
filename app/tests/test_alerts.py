from datetime import datetime, timezone

import pytest
from pymongo.errors import PyMongoError

from app.api import alerts as alerts_api
from app.api import alerts_ws
from app.services import alert_status
from app.services.alert_status import AlertStatusBackendError
from app.services.elasticsearch_client import ElasticsearchError


def test_alert_key_and_status_map(monkeypatch):
    assert alert_status.alert_key("idx", "doc") == "idx:doc"
    assert alert_status.alert_key(None, "doc") == ":doc"

    class FakeCursor:
        def __iter__(self):
            return iter(
                [
                    {"key": "idx:1", "status": "resolved", "note": "ok", "updated_at": "t"},
                    {"key": "idx:2", "status": None, "note": None},
                ]
            )

    class FakeCollection:
        def __init__(self):
            self.find_args = None

        def find(self, query, projection):
            self.find_args = (query, projection)
            return FakeCursor()

    collection = FakeCollection()
    monkeypatch.setattr(alert_status, "_collection", lambda: collection)
    result = alert_status.get_status_map(["idx:1", "idx:2", "", None])
    assert collection.find_args == (
        {"key": {"$in": ["idx:1", "idx:2"]}},
        {"_id": 0, "key": 1, "status": 1, "note": 1, "updated_at": 1},
    )
    assert result == {
        "idx:1": {"status": "resolved", "note": "ok", "updated_at": "t"},
        "idx:2": {"status": "open", "note": "", "updated_at": None},
    }
    assert alert_status.get_status_map([]) == {}
    assert alert_status.get_status_map(["", None]) == {}


def test_get_status_map_backend_error(monkeypatch):
    class BrokenCollection:
        def find(self, query, projection):
            raise PyMongoError("mongo down")

    monkeypatch.setattr(alert_status, "_collection", lambda: BrokenCollection())
    with pytest.raises(AlertStatusBackendError, match="mongo down"):
        alert_status.get_status_map(["idx:1"])


def test_set_status_success_validation_and_error(monkeypatch):
    captured = {}

    class FakeCollection:
        def update_one(self, query, update, upsert=False):
            captured.update(query=query, update=update, upsert=upsert)

    monkeypatch.setattr(alert_status, "_collection", lambda: FakeCollection())
    result = alert_status.set_status("idx", "doc", "resolved", "x" * 1200, "ALT-1")
    assert captured["query"] == {"key": "idx:doc"}
    assert captured["upsert"] is True
    stored = captured["update"]["$set"]
    assert stored["key"] == "idx:doc"
    assert stored["alert_id"] == "ALT-1"
    assert stored["status"] == "resolved"
    assert stored["note"] == "x" * 1000
    assert stored["updated_at"].tzinfo is not None
    assert result == {
        "key": "idx:doc",
        "index": "idx",
        "id": "doc",
        "status": "resolved",
        "note": "x" * 1000,
        "updated_at": stored["updated_at"],
    }

    with pytest.raises(ValueError, match="status must be open or resolved"):
        alert_status.set_status("idx", "doc", "invalid", "")

    class BrokenCollection:
        def update_one(self, query, update, upsert=False):
            raise PyMongoError("mongo down")

    monkeypatch.setattr(alert_status, "_collection", lambda: BrokenCollection())
    with pytest.raises(AlertStatusBackendError, match="mongo down"):
        alert_status.set_status("idx", "doc", "open", "")


def test_alert_status_collection_uses_env(monkeypatch):
    captured = {}

    class FakeDatabase:
        def get_collection(self, name):
            captured["collection"] = name
            return object()

    class FakeClient:
        def get_database(self, name):
            captured["database"] = name
            return FakeDatabase()

    monkeypatch.setenv("MONGODB_DATABASE", "db-test")
    monkeypatch.setenv("ALERT_STATUS_COLLECTION", "states-test")
    monkeypatch.setattr(alert_status, "get_client_database", lambda name: FakeClient().get_database(name))
    alert_status._collection()
    assert captured == {"database": "db-test", "collection": "states-test"}


def test_alerts_filters_and_params(app):
    with app.test_request_context(
        "/api/v1/alerts?severity=CRITICAL&zone=Z1&from=2026-01-01&to=2026-01-02"
    ):
        filters = alerts_api._filters("all")
    assert filters == [
        {"term": {"log_type": {"value": "alertes", "case_insensitive": True}}},
        {"term": {"severity": {"value": "critical", "case_insensitive": True}}},
        {"term": {"zone": {"value": "Z1", "case_insensitive": True}}},
        {"range": {"@timestamp": {"gte": "2026-01-01", "lte": "2026-01-02"}}},
    ]
    with app.test_request_context("/api/v1/alerts?from=2026-01-01"):
        assert {"range": {"@timestamp": {"gte": "2026-01-01"}}} in alerts_api._filters("open")
    with app.test_request_context("/api/v1/alerts?to=2026-01-02"):
        assert {"range": {"@timestamp": {"lte": "2026-01-02"}}} in alerts_api._filters("all")
    with app.test_request_context("/api/v1/alerts"):
        assert alerts_api._filters("all") == [
            {"term": {"log_type": {"value": "alertes", "case_insensitive": True}}}
        ]
        with pytest.raises(ValueError, match="page must be between 1 and 10000"):
            alerts_api._integer("page", 0, 1, 10000)


def test_list_alerts_all_with_status_map(client, monkeypatch):
    hits = [
        {"_index": "logs-alertes", "_id": "1", "_source": {"message": "a"}},
        {"_index": "logs-alertes", "_id": "2", "_source": {"message": "b"}},
    ]
    monkeypatch.setattr(alerts_api, "_search", lambda *args, **kwargs: (hits, 2))
    state_calls = []

    def fake_status_map(keys):
        state_calls.append(list(keys))
        return {"logs-alertes:1": {"status": "resolved", "note": "traite", "updated_at": "t"}}

    monkeypatch.setattr(alerts_api, "get_status_map", fake_status_map)
    response = client.get("/api/v1/alerts?page=1&size=10&sort=oldest")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["total"] == 2
    assert payload["status_filter"] == "all"
    assert payload["results"][0] == {
        "message": "a",
        "_index": "logs-alertes",
        "_id": "1",
        "alert_status": "resolved",
        "alert_note": "traite",
        "alert_updated_at": "t",
    }
    assert payload["results"][1]["alert_status"] == "open"
    assert payload["results"][1]["alert_note"] == ""
    assert state_calls[0] == ["logs-alertes:1", "logs-alertes:2"]


def test_list_alerts_status_filter_slices_matching_candidates(client, monkeypatch):
    hits = [
        {"_index": "i", "_id": "1", "_source": {}},
        {"_index": "i", "_id": "2", "_source": {}},
        {"_index": "i", "_id": "3", "_source": {}},
        {"_index": "i", "_id": "4", "_source": {}},
    ]
    search_calls = []

    def fake_search(*args):
        search_calls.append(args)
        return hits, 4

    statuses = {
        "i:1": {"status": "resolved"},
        "i:2": {"status": "open"},
        "i:3": {"status": "resolved"},
        "i:4": {"status": "open"},
    }
    monkeypatch.setattr(alerts_api, "_search", fake_search)
    monkeypatch.setattr(alerts_api, "get_status_map", lambda keys: {k: statuses[k] for k in keys if k in statuses})
    response = client.get("/api/v1/alerts?status=resolved&page=1&size=1&sort=oldest")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["total"] == 2
    assert payload["status_filter"] == "resolved"
    assert len(payload["results"]) == 1
    assert payload["results"][0]["_id"] == "1"
    assert search_calls[0][2] == 0
    assert search_calls[0][3] == "asc"

    second = client.get("/api/v1/alerts?status=resolved&page=2&size=1")
    assert second.get_json()["results"][0]["_id"] == "3"
    assert second.get_json()["results"][0]["_id"] != "1"


def test_list_alerts_validation_and_errors(client, monkeypatch):
    invalid_page = client.get("/api/v1/alerts?page=0")
    assert invalid_page.status_code == 400
    assert invalid_page.get_json()["error"]["code"] == "INVALID_ALERT_PARAMS"

    invalid_status = client.get("/api/v1/alerts?status=done")
    assert invalid_status.status_code == 400

    def backend_down(*_args):
        raise ElasticsearchError("ES down")

    monkeypatch.setattr(alerts_api, "_search", backend_down)
    unavailable = client.get("/api/v1/alerts")
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "ALERT_BACKEND_UNAVAILABLE"

    def status_down(*_args):
        raise AlertStatusBackendError("mongo down")

    monkeypatch.setattr(alerts_api, "_search", lambda *args: ([], 0))
    monkeypatch.setattr(alerts_api, "get_status_map", status_down)
    status_error = client.get("/api/v1/alerts")
    assert status_error.status_code == 503

    class MissingError(Exception):
        code = 404

    monkeypatch.setattr(alerts_api, "_search", lambda *args: (_ for _ in ()).throw(MissingError()))
    missing = client.get("/api/v1/alerts")
    assert missing.status_code == 200
    assert missing.get_json()["results"] == []
    assert missing.get_json()["total"] == 0

    monkeypatch.setattr(alerts_api, "_search", lambda *args: (_ for _ in ()).throw(RuntimeError("boom")))
    generic = client.get("/api/v1/alerts")
    assert generic.status_code == 503


def test_alert_detail_route_and_search_for_index(client, monkeypatch):
    invalid = client.get("/api/v1/alerts/detail?index=logs")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_ALERT_PARAMS"

    monkeypatch.setattr(
        alerts_api,
        "_search_for_index",
        lambda index, doc_id: ([{"_index": index, "_id": doc_id, "_source": {"message": "m"}}], 1),
    )
    monkeypatch.setattr(alerts_api, "get_status_map", lambda keys: {"logs:doc": {"status": "open"}})
    response = client.get("/api/v1/alerts/detail?index=logs&id=doc")
    assert response.status_code == 200
    assert response.get_json()["alert"]["message"] == "m"
    assert response.get_json()["alert"]["alert_status"] == "open"

    monkeypatch.setattr(alerts_api, "_search_for_index", lambda index, doc_id: ([], 0))
    not_found = client.get("/api/v1/alerts/detail?index=logs&id=doc")
    assert not_found.status_code == 404
    assert not_found.get_json()["error"]["code"] == "ALERT_NOT_FOUND"

    def fail(*_args):
        raise ElasticsearchError("ES down")

    monkeypatch.setattr(alerts_api, "_search_for_index", fail)
    error = client.get("/api/v1/alerts/detail?index=logs&id=doc")
    assert error.status_code == 503
    assert error.get_json()["error"]["code"] == "ALERT_BACKEND_UNAVAILABLE"


def test_search_for_index_builds_es_query(monkeypatch):
    captured = {}
    payload = {"hits": {"hits": [{"_id": "doc", "_source": {"x": 1}}]}}

    def fake_post_json(path, body):
        captured.update(path=path, body=body)
        return payload

    monkeypatch.setattr(alerts_api, "post_json", fake_post_json)
    hits, total = alerts_api._search_for_index("logs-* /?bad", "doc")
    assert captured["path"] == "/logs-*bad/_search"
    assert captured["body"]["query"] == {"ids": {"values": ["doc"]}}
    assert captured["body"]["size"] == 1
    assert hits == payload["hits"]["hits"]
    assert total == 1

    monkeypatch.setattr(alerts_api, "post_json", lambda path, body: {"hits": {"hits": []}})
    assert alerts_api._search_for_index("logs", "missing") == ([], 0)


def test_update_alert_status_route(client, monkeypatch):
    captured = {}

    def fake_set_status(*args):
        captured["args"] = args
        return {"key": "logs:doc", "status": args[2]}

    monkeypatch.setattr(alerts_api, "set_status", fake_set_status)
    response = client.patch(
        "/api/v1/alerts/status",
        json={
            "index": "logs",
            "id": "doc",
            "status": "RESOLVED",
            "note": "ok",
            "alert_id": "ALT-1",
        },
    )
    assert response.status_code == 200
    assert response.get_json() == {"status": {"key": "logs:doc", "status": "resolved"}}
    assert captured["args"] == ("logs", "doc", "resolved", "ok", "ALT-1")

    invalid_missing = client.patch("/api/v1/alerts/status", json={"id": "doc"})
    assert invalid_missing.status_code == 400
    assert invalid_missing.get_json()["error"]["code"] == "INVALID_ALERT_PARAMS"

    invalid_status = client.patch(
        "/api/v1/alerts/status", json={"index": "logs", "id": "doc", "status": "nope"}
    )
    assert invalid_status.status_code == 400

    def value_error(*_args):
        raise ValueError("bad state")

    monkeypatch.setattr(alerts_api, "set_status", value_error)
    value_response = client.patch(
        "/api/v1/alerts/status", json={"index": "logs", "id": "doc", "status": "open"}
    )
    assert value_response.status_code == 400

    def backend_error(*_args):
        raise AlertStatusBackendError("mongo down")

    monkeypatch.setattr(alerts_api, "set_status", backend_error)
    backend_response = client.patch(
        "/api/v1/alerts/status", json={"index": "logs", "id": "doc", "status": "open"}
    )
    assert backend_response.status_code == 503
    assert backend_response.get_json()["error"]["code"] == "ALERT_BACKEND_UNAVAILABLE"


def test_alerts_ws_helpers(monkeypatch):
    assert alerts_ws._alert_key({"_source": {"alert_id": "ALT-1"}, "_id": "doc"}) == "ALT-1"
    assert alerts_ws._alert_key({"_id": "doc"}) == "doc"
    assert alerts_ws._alert_key({"_source": {"@timestamp": "2026-01-01"}}) == "2026-01-01"
    assert alerts_ws._alert_key({}) == ""

    payload = alerts_ws._to_payload(
        {
            "_index": "logs-alertes",
            "_id": "doc",
            "_source": {
                "alert_id": "ALT-1",
                "@timestamp": "2026-01-01T00:00:00Z",
                "severity": "critical",
                "zone": "Z1",
                "meter_id": "M1",
                "rule": "seuil",
                "log_type": "alertes",
            },
        }
    )
    assert payload == {
        "id": "ALT-1",
        "timestamp": "2026-01-01T00:00:00Z",
        "severity": "critical",
        "zone": "Z1",
        "entity_id": "M1",
        "message": "seuil",
        "log_type": "alertes",
        "index": "logs-alertes",
        "status": "open",
    }
    fallback = alerts_ws._to_payload({"_id": "doc", "_source": {}})
    assert fallback["entity_id"] is None
    assert fallback["message"] == "Alerte critique"

    assert alerts_ws._alert_filters("2026-01-01") == [
        {"term": {"log_type": {"value": "alertes", "case_insensitive": True}}},
        {"term": {"severity": {"value": "critical", "case_insensitive": True}}},
        {"range": {"@timestamp": {"gte": "2026-01-01"}}},
    ]

    captured = {}

    def fake_post_json(path, body):
        captured.update(path=path, body=body)
        return {"hits": {"hits": [{"_id": "1"}]}}

    monkeypatch.setattr(alerts_ws, "post_json", fake_post_json)
    assert alerts_ws._search_alerts(0, "desc") == [{"_id": "1"}]
    assert captured["body"]["size"] == 1
    assert captured["body"]["sort"] == [{"@timestamp": "desc"}]
    alerts_ws._search_alerts(9999, "asc", "2026-01-01")
    assert captured["body"]["size"] == 500
    assert captured["body"]["sort"] == [{"@timestamp": "asc"}]
    assert {"range": {"@timestamp": {"gte": "2026-01-01"}}} in captured["body"]["query"]["bool"]["filter"]
    monkeypatch.setattr(alerts_ws, "post_json", lambda path, body: None)
    assert alerts_ws._search_alerts(10, "desc") == []


def test_register_alerts_ws_registers_route():
    class FakeSock:
        def __init__(self):
            self.routes = {}

        def route(self, path):
            def decorator(function):
                self.routes[path] = function
                return function

            return decorator

    sock = FakeSock()
    alerts_ws.register_alerts_ws(sock)
    assert list(sock.routes) == ["/ws/alerts"]
    assert callable(sock.routes["/ws/alerts"])
