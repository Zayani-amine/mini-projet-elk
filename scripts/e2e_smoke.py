#!/usr/bin/env python3
"""Sprint 5 E2E smoke test: upload, search, health, metrics, Prometheus/Grafana."""

import argparse
import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def log(message):
    print("[e2e] %s" % message, flush=True)


def http(url, method="GET", data=None, headers=None, timeout=15):
    request = urllib.request.Request(
        url, data=data, headers=headers or {}, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def get_json(url, headers=None, timeout=15):
    status, response_headers, body = http(url, headers=headers, timeout=timeout)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        payload = None
    return status, response_headers, payload, body


def load_env_file(path):
    values = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def wait_for(description, checker, timeout, interval=2.0):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            outcome = checker()
            if outcome:
                return outcome
        except Exception as exc:  # noqa: BLE001 - reported on timeout
            last_error = exc
        time.sleep(interval)
    raise SystemExit(
        "E2E_FAILED: timeout waiting for %s%s"
        % (description, " (%s)" % last_error if last_error else "")
    )


def check_health(base_url):
    trace_id = "e2e-" + uuid.uuid4().hex[:16]
    status, headers, payload, _body = get_json(
        base_url + "/health", headers={"X-Trace-Id": trace_id}
    )
    if status != 200 or not isinstance(payload, dict):
        raise SystemExit("E2E_FAILED: /health returned %s" % status)
    for key in ("status", "service", "time", "trace_id"):
        if key not in payload:
            raise SystemExit("E2E_FAILED: /health missing key %s" % key)
    if payload.get("status") != "healthy":
        raise SystemExit("E2E_FAILED: /health status is %s" % payload.get("status"))
    if payload.get("trace_id") != trace_id:
        raise SystemExit("E2E_FAILED: /health did not propagate X-Trace-Id")
    if headers.get("X-Trace-Id") != trace_id:
        raise SystemExit("E2E_FAILED: /health missing X-Trace-Id header")
    log("health liveness OK trace_id=%s" % trace_id)

    error_trace = "e2e-error-" + uuid.uuid4().hex[:8]
    status, _headers, payload, _body = get_json(
        base_url + "/api/v1/inconnu", headers={"X-Trace-Id": error_trace}
    )
    if status != 404 or (payload or {}).get("error", {}).get("detail", {}).get("trace_id") != error_trace:
        raise SystemExit("E2E_FAILED: BNF4 error response has no trace_id: %s %s" % (status, payload))
    log("BNF4 error trace_id OK")

    status, _headers, payload, _body = get_json(base_url + "/health/ready")
    if status != 200 or not isinstance(payload, dict) or payload.get("status") != "healthy":
        raise SystemExit("E2E_FAILED: /health/ready returned %s %s" % (status, payload))
    for name in ("elasticsearch", "mongodb", "redis"):
        if not payload.get("checks", {}).get(name, {}).get("ok"):
            raise SystemExit("E2E_FAILED: dependency check failed for %s" % name)
    log("health readiness OK (elasticsearch, mongodb, redis)")


def multipart_file(filename, content):
    boundary = "----elk-e2e-" + uuid.uuid4().hex
    body = b"".join(
        [
            ("--%s\r\n" % boundary).encode("utf-8"),
            (
                'Content-Disposition: form-data; name="file"; filename="%s"\r\n'
                % filename
            ).encode("utf-8"),
            b"Content-Type: application/json\r\n\r\n",
            content,
            ("\r\n--%s--\r\n" % boundary).encode("utf-8"),
        ]
    )
    return body, "multipart/form-data; boundary=%s" % boundary


def upload_fresh_capteurs(base_url):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    suffix = uuid.uuid4().hex[:8]
    records = [
        {
            "@timestamp": stamp,
            "log_type": "capteurs",
            "sensor_id": "E2E-TEMP-" + suffix,
            "zone": "Z1",
            "floor": 0,
            "measure": "temperature",
            "value": 35.0,
            "unit": "°C",
            "status": "ok",
            "threshold_breached": True,
        },
        {
            "@timestamp": stamp,
            "log_type": "capteurs",
            "sensor_id": "E2E-CO2-" + suffix,
            "zone": "Z2",
            "floor": 1,
            "measure": "co2",
            "value": 1400.0,
            "unit": "ppm",
            "status": "ok",
            "threshold_breached": True,
        },
    ]
    content = ("\n".join(json.dumps(item, ensure_ascii=False) for item in records) + "\n").encode("utf-8")
    filename = "e2e_capteurs_%s.json" % suffix
    body, content_type = multipart_file(filename, content)
    request = urllib.request.Request(
        base_url + "/api/v1/upload",
        data=body,
        headers={"Content-Type": content_type},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status = response.status
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        status = exc.code
        payload = json.loads(exc.read().decode("utf-8") or "{}")
    if status != 201 or not payload.get("file_id"):
        raise SystemExit("E2E_FAILED: upload returned %s %s" % (status, payload))
    file_id = payload["file_id"]
    log("upload accepted file_id=%s log_type=%s" % (file_id, payload.get("log_type")))

    def file_status():
        code, _headers, detail, _body = get_json(base_url + "/api/v1/files/" + file_id)
        if code != 200 or not isinstance(detail, dict):
            return False
        if detail.get("status") == "failed":
            raise SystemExit("E2E_FAILED: ingestion failed: %s" % detail.get("error_message"))
        return detail if detail.get("status") == "indexed" else False

    detail = wait_for("file ingestion (status indexed)", file_status, 90)
    log("ingestion indexed logs_count=%s" % detail.get("logs_count"))
    return file_id


def read_metrics(base_url):
    status, _headers, body = http(base_url + "/metrics")
    if status != 200:
        raise SystemExit("E2E_FAILED: /metrics returned %s" % status)
    return body.decode("utf-8")


def metric_value(text, metric_name, zone):
    pattern = re.compile(
        r"^%s\{zone=\"%s\"\}\s+([0-9eE.+\-]+)$" % (re.escape(metric_name), re.escape(zone)),
        re.MULTILINE,
    )
    match = pattern.search(text)
    return float(match.group(1)) if match else None


def check_metrics(base_url, timeout):
    def gauges_ready():
        text = read_metrics(base_url)
        temperature = metric_value(text, "elk_temperature_max_celsius", "Z1")
        co2 = metric_value(text, "elk_co2_max_ppm", "Z2")
        if temperature is not None and temperature >= 35.0 and co2 is not None and co2 >= 1400.0:
            return text
        return False

    text = wait_for(
        "Prometheus gauges refreshed from Elasticsearch (temperature Z1 >= 35, co2 Z2 >= 1400)",
        gauges_ready,
        timeout,
    )
    for marker in (
        "elk_http_requests_total",
        "elk_http_request_duration_seconds_bucket",
        "elk_temperature_max_celsius",
        "elk_co2_max_ppm",
        "elk_energy_overconsumption",
        "elk_dependency_up",
        "elk_metrics_refresh_success 1.0",
    ):
        if marker not in text:
            raise SystemExit("E2E_FAILED: /metrics missing %s" % marker)
    log("metrics OK (temperature Z1, co2 Z2, HTTP counters, dependency gauges)")
    return text


def wait_prometheus_firing(prometheus_url, timeout):
    def firing():
        code, _headers, payload, _body = get_json(prometheus_url + "/api/v1/alerts")
        if code != 200 or not payload:
            return False
        found = {}
        for alert in payload.get("data", {}).get("alerts", []):
            labels = alert.get("labels", {})
            if alert.get("state") == "firing" and labels.get("alertname") in (
                "TemperatureCritique",
                "Co2Critique",
            ):
                found[labels["alertname"]] = labels
        return found if {"TemperatureCritique", "Co2Critique"} <= set(found) else False

    found = wait_for(
        "Prometheus alerts TemperatureCritique and Co2Critique firing",
        firing,
        timeout,
        interval=3.0,
    )
    if found["TemperatureCritique"].get("zone") != "Z1":
        raise SystemExit("E2E_FAILED: TemperatureCritique zone is not Z1")
    if found["Co2Critique"].get("zone") != "Z2":
        raise SystemExit("E2E_FAILED: Co2Critique zone is not Z2")
    log("Prometheus ELK-48 alerts firing OK (TemperatureCritique Z1, Co2Critique Z2)")


def check_prometheus(prometheus_url, alert_timeout):
    code, _headers, payload, _body = get_json(prometheus_url + "/api/v1/targets")
    if code != 200 or not payload:
        raise SystemExit("E2E_FAILED: Prometheus /api/v1/targets unavailable")
    up_jobs = {
        target.get("labels", {}).get("job")
        for target in payload.get("data", {}).get("activeTargets", [])
        if target.get("health") == "up"
    }
    if not {"webapp", "prometheus"} <= up_jobs:
        raise SystemExit("E2E_FAILED: Prometheus targets not up: %s" % up_jobs)
    code, _headers, payload, _body = get_json(prometheus_url + "/api/v1/rules")
    if code != 200 or not payload:
        raise SystemExit("E2E_FAILED: Prometheus /api/v1/rules unavailable")
    groups = {group.get("name"): group for group in payload.get("data", {}).get("groups", [])}
    if "elk-sprint5" not in groups:
        raise SystemExit("E2E_FAILED: Prometheus rule group elk-sprint5 is missing")
    rule_names = {rule.get("name") for rule in groups["elk-sprint5"].get("rules", [])}
    for name in (
        "TemperatureCritique",
        "Co2Critique",
        "SurconsommationEnergie",
        "DependanceIndisponible",
        "MetriquesPerimees",
    ):
        if name not in rule_names:
            raise SystemExit("E2E_FAILED: Prometheus rule missing: %s" % name)
    log("Prometheus targets UP and 5 alert rules loaded")
    wait_prometheus_firing(prometheus_url, alert_timeout)


def check_alertmanager(alertmanager_url, timeout):
    def received():
        code, _headers, payload, _body = get_json(alertmanager_url + "/api/v2/alerts")
        if code != 200 or not isinstance(payload, list):
            return False
        names = {alert.get("labels", {}).get("alertname") for alert in payload}
        return names if {"TemperatureCritique", "Co2Critique"} <= names else False

    wait_for("Alertmanager to receive firing alerts", received, timeout, interval=2.0)
    log("Alertmanager received alerts OK")


def check_grafana(grafana_url, env_values):
    code, _headers, payload, _body = get_json(grafana_url + "/api/health")
    if code != 200 or not isinstance(payload, dict) or payload.get("database") != "ok":
        raise SystemExit("E2E_FAILED: Grafana health check failed: %s %s" % (code, payload))
    user = env_values.get("GRAFANA_ADMIN_USER") or os.environ.get("GRAFANA_ADMIN_USER", "admin")
    password = (
        env_values.get("GRAFANA_ADMIN_PASSWORD")
        or os.environ.get("GRAFANA_ADMIN_PASSWORD", "change-me-grafana-admin")
    )
    token = base64.b64encode(("%s:%s" % (user, password)).encode("utf-8")).decode("ascii")
    code, _headers, payload, _body = get_json(
        grafana_url + "/api/search?type=dash-db",
        headers={"Authorization": "Basic " + token},
    )
    if code != 200 or not isinstance(payload, list):
        raise SystemExit("E2E_FAILED: Grafana dashboard search failed (%s)" % code)
    uids = {item.get("uid") for item in payload}
    expected = {"elk-api-health", "elk-smart-building", "elk-alerting"}
    if not expected <= uids:
        raise SystemExit("E2E_FAILED: Grafana dashboards missing: %s" % sorted(expected - uids))
    log("Grafana healthy and 3 provisioned dashboards found")


def main():
    parser = argparse.ArgumentParser(description="Sprint 5 E2E smoke test")
    parser.add_argument("--base-url", default="http://localhost:5000")
    parser.add_argument("--prometheus-url", default="http://localhost:9090")
    parser.add_argument("--alertmanager-url", default="http://localhost:9093")
    parser.add_argument("--grafana-url", default="http://localhost:3000")
    parser.add_argument("--metrics-timeout", type=int, default=90)
    parser.add_argument("--alert-timeout", type=int, default=150)
    parser.add_argument("--skip-observability", action="store_true")
    parser.add_argument("--skip-alerts", action="store_true")
    parser.add_argument("--env-file", default=str(ROOT / ".env"))
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    env_values = load_env_file(Path(args.env_file))

    check_health(base_url)
    upload_fresh_capteurs(base_url)
    check_metrics(base_url, args.metrics_timeout)

    observability_enabled = not args.skip_observability and bool(args.prometheus_url)
    if observability_enabled:
        check_prometheus(args.prometheus_url.rstrip("/"), args.alert_timeout)
        if not args.skip_alerts and args.alertmanager_url:
            check_alertmanager(args.alertmanager_url.rstrip("/"), 60)
        if args.grafana_url:
            check_grafana(args.grafana_url.rstrip("/"), env_values)
    else:
        log("observability checks skipped")

    print("E2E_OK")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:  # noqa: BLE001
        sys.exit("E2E_FAILED: %s" % error)
