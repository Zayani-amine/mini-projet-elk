import io

from app.services import observability


def test_health_liveness(client):
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "healthy"
    assert payload["service"] == "webapp"
    assert payload["time"].endswith("Z")
    assert payload["trace_id"] == response.headers["X-Trace-Id"]


def test_health_ready_healthy(client, monkeypatch):
    monkeypatch.setattr(
        observability,
        "run_dependency_checks",
        lambda timeout=None: {
            "elasticsearch": {"ok": True, "latency_ms": 1.0},
            "mongodb": {"ok": True, "latency_ms": 1.0},
            "redis": {"ok": True, "latency_ms": 1.0},
        },
    )
    response = client.get("/health/ready", headers={"X-Trace-Id": "ready-ok"})
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["status"] == "healthy"
    assert payload["trace_id"] == "ready-ok"
    assert set(payload["checks"]) == {"elasticsearch", "mongodb", "redis"}
    assert response.headers["X-Trace-Id"] == "ready-ok"


def test_health_ready_degraded(client, monkeypatch):
    monkeypatch.setattr(
        observability,
        "run_dependency_checks",
        lambda timeout=None: {
            "elasticsearch": {"ok": True, "latency_ms": 1.0},
            "mongodb": {"ok": False, "latency_ms": 1000.0, "error": "timeout"},
            "redis": {"ok": True, "latency_ms": 1.0},
        },
    )
    response = client.get("/health/ready")
    assert response.status_code == 503
    payload = response.get_json()
    assert payload["status"] == "degraded"
    assert payload["checks"]["mongodb"]["ok"] is False


def test_metrics_endpoint_documented_and_served(client, app):
    assert "/metrics" in app.spec["paths"]
    response = client.get("/metrics")
    assert response.status_code == 200
    assert response.mimetype == "text/plain"
    assert "text/plain" in response.headers["Content-Type"]
    body = response.get_data(as_text=True)
    assert "elk_http_requests_total" in body
    assert "elk_temperature_max_celsius" in body


def test_observability_page(client):
    response = client.get("/observability")
    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert "observability-page" in body
    assert "observability-health-status" in body


def test_api_unknown_returns_bnf4_with_trace_id(client):
    response = client.get("/api/v1/inconnu", headers={"X-Trace-Id": "trace-error-42"})
    assert response.status_code == 404
    assert response.headers["X-Trace-Id"] == "trace-error-42"
    payload = response.get_json()
    assert set(payload) == {"error"}
    error = payload["error"]
    assert error["code"] == "NOT_FOUND"
    assert error["status"] == 404
    assert error["detail"]["trace_id"] == "trace-error-42"


def test_html_unknown_returns_html_404(client):
    response = client.get("/cette-page-nexiste-pas")
    assert response.status_code == 404
    assert response.mimetype == "text/html"
    assert "Page introuvable" in response.get_data(as_text=True)


def test_method_not_allowed_is_normalized(client):
    response = client.post("/health")
    assert response.status_code == 405
    payload = response.get_json()
    assert payload["error"]["code"] == "METHOD_NOT_ALLOWED"
    assert payload["error"]["status"] == 405
    assert payload["error"]["detail"]["trace_id"] == response.headers["X-Trace-Id"]


def test_request_entity_too_large_returns_413(client, app, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_CONTENT_LENGTH", 8)
    response = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(b"0123456789abcdef"), "capteurs_test.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 413
    payload = response.get_json()
    assert payload["error"]["code"] == "PAYLOAD_TOO_LARGE"
    assert payload["error"]["status"] == 413
    assert payload["error"]["detail"]["trace_id"] == response.headers["X-Trace-Id"]


def test_error_payload_helpers(app):
    from flask import g

    from app.api.errors import code_for_status, error_payload

    assert code_for_status(400) == "BAD_REQUEST"
    assert code_for_status(418) == "INTERNAL_ERROR"
    assert error_payload("X", "message", 400) == {
        "error": {"code": "X", "message": "message", "status": 400}
    }
    with app.test_request_context("/"):
        g.trace_id = "trace-payload"
        assert error_payload("X", "m", 400, {"field": "q"})["error"]["detail"] == {
            "field": "q",
            "trace_id": "trace-payload",
        }
        assert error_payload("X", "m", 400, "info")["error"]["detail"] == {
            "info": "info",
            "trace_id": "trace-payload",
        }
        assert error_payload("X", "m", 400, {"trace_id": "custom"})["error"]["detail"] == {
            "trace_id": "custom"
        }
