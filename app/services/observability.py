import base64
import json
import logging
import math
import os
import re
import sys
import threading
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime, timedelta, timezone

from flask import g, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from app.services.dashboard_stats import SEARCH_INDEX_PATTERN
from app.services.elasticsearch_client import post_json
from app.services.mongo import get_client as get_mongo_client
from app.utils.cache import get_client as get_redis_client

SERVICE_NAME = "webapp"
APP_VERSION = "1.2.0"
METRICS_CONTENT_TYPE = CONTENT_TYPE_LATEST
DEFAULT_ZONES = ("Z1", "Z2", "Z3")
TRACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")

ACCESS_LOGGER = logging.getLogger("elk.access")
REFRESH_LOGGER = logging.getLogger("elk.metrics")

APP_INFO = Gauge(
    "elk_app_info",
    "Informations sur l'application exposee",
    ["service", "version"],
)
HTTP_REQUESTS = Counter(
    "elk_http_requests_total",
    "Requetes HTTP traitees par l'application",
    ["method", "endpoint", "status"],
)
HTTP_REQUEST_DURATION = Histogram(
    "elk_http_request_duration_seconds",
    "Duree des requetes HTTP en secondes",
    ["method", "endpoint"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
DEPENDENCY_UP = Gauge(
    "elk_dependency_up",
    "Disponibilite des dependances (1 = disponible, 0 = indisponible)",
    ["service"],
)
TEMPERATURE_MAX = Gauge(
    "elk_temperature_max_celsius",
    "Temperature maximale par zone sur la fenetre de metriques",
    ["zone"],
)
TEMPERATURE_AVG = Gauge(
    "elk_temperature_avg_celsius",
    "Temperature moyenne par zone sur la fenetre de metriques",
    ["zone"],
)
CO2_MAX = Gauge(
    "elk_co2_max_ppm",
    "Taux de CO2 maximal par zone sur la fenetre de metriques",
    ["zone"],
)
ENERGY_OVERCONSUMPTION = Gauge(
    "elk_energy_overconsumption",
    "Releves energie au-dessus du seuil par zone sur la fenetre de metriques",
    ["zone"],
)
ENERGY_MAX_KWH = Gauge(
    "elk_energy_max_kwh",
    "Quantite energetique maximale en kWh par zone sur la fenetre de metriques",
    ["zone"],
)
CRITICAL_ALERTS = Gauge(
    "elk_critical_alerts_window",
    "Alertes critiques par zone sur la fenetre de metriques",
    ["zone"],
)
METRICS_REFRESH_OK = Gauge(
    "elk_metrics_refresh_success",
    "Dernier rafraichissement des jauges Elasticsearch reussi (1 = oui)",
)
METRICS_REFRESH_TS = Gauge(
    "elk_metrics_last_refresh_timestamp_seconds",
    "Horodatage Unix du dernier rafraichissement des jauges",
)


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        trace_id = getattr(record, "trace_id", None)
        if trace_id:
            payload["trace_id"] = trace_id
        extra = getattr(record, "extra_fields", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_json_logging(app):
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    ACCESS_LOGGER.handlers = [handler]
    ACCESS_LOGGER.setLevel(logging.INFO)
    ACCESS_LOGGER.propagate = False

    REFRESH_LOGGER.handlers = [handler]
    REFRESH_LOGGER.setLevel(logging.INFO)
    REFRESH_LOGGER.propagate = False

    app.logger.handlers = [handler]
    app.logger.setLevel(logging.INFO)
    app.logger.propagate = False


def _iso_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanitize_trace_id(value):
    candidate = str(value or "").strip()
    if TRACE_ID_PATTERN.match(candidate):
        return candidate
    return ""


def _zones():
    configured = os.environ.get("METRICS_ZONES", "")
    zones = tuple(item.strip() for item in configured.split(",") if item.strip())
    return zones or DEFAULT_ZONES


def _number(value, default=0.0):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(number) or math.isinf(number):
        return default
    return number


def _check_elasticsearch(timeout):
    host = os.environ.get("ELASTICSEARCH_HOST", "http://elasticsearch:9200").rstrip("/")
    username = os.environ.get("ELASTIC_USERNAME", "elastic")
    password = os.environ.get("ELASTIC_PASSWORD", "")
    token = base64.b64encode(("%s:%s" % (username, password)).encode("utf-8")).decode("ascii")
    health_request = urllib.request.Request(host + "/", method="GET")
    health_request.add_header("Authorization", "Basic " + token)
    with urllib.request.urlopen(health_request, timeout=timeout) as response:
        if not (200 <= response.status < 300):
            raise RuntimeError("Elasticsearch HTTP %s" % response.status)
    return True


def _check_mongodb(_timeout):
    get_mongo_client().admin.command("ping")
    return True


def _check_redis(_timeout):
    if not get_redis_client().ping():
        raise RuntimeError("Redis ping failed")
    return True


def run_dependency_checks(timeout=None):
    if timeout is None:
        timeout = float(os.environ.get("HEALTH_CHECK_TIMEOUT_SECONDS", "1"))
    checks = (
        ("elasticsearch", _check_elasticsearch),
        ("mongodb", _check_mongodb),
        ("redis", _check_redis),
    )
    executor = ThreadPoolExecutor(max_workers=len(checks))
    futures = {}
    for name, checker in checks:
        started = time.perf_counter()
        futures[name] = (executor.submit(checker, timeout), started)
    results = {}
    for name, (future, started) in futures.items():
        try:
            future.result(timeout=timeout)
            results[name] = {
                "ok": True,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
        except FutureTimeoutError:
            future.cancel()
            results[name] = {
                "ok": False,
                "latency_ms": round(timeout * 1000.0, 2),
                "error": "timeout",
            }
        except Exception as exc:
            results[name] = {
                "ok": False,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 2),
                "error": str(exc)[:200],
            }
    executor.shutdown(wait=False, cancel_futures=True)
    return results


def build_health_payload():
    checks = run_dependency_checks()
    healthy = all(item["ok"] for item in checks.values())
    return {
        "status": "healthy" if healthy else "degraded",
        "service": SERVICE_NAME,
        "time": _iso_now(),
        "trace_id": getattr(g, "trace_id", None),
        "checks": checks,
    }


def build_liveness_payload():
    return {
        "status": "healthy",
        "service": SERVICE_NAME,
        "time": _iso_now(),
        "trace_id": getattr(g, "trace_id", None),
    }

def metrics_payload():
    return generate_latest()


def _metrics_query(since, until):
    time_range = {
        "range": {
            "@timestamp": {
                "gte": since,
                "lte": until,
                "format": "strict_date_time_no_millis",
            }
        }
    }
    by_zone_temp = {
        "terms": {"field": "zone", "size": 20},
        "aggs": {
            "max_value": {"max": {"field": "value"}},
            "avg_value": {"avg": {"field": "value"}},
        },
    }
    return {
        "size": 0,
        "track_total_hits": False,
        "query": {"bool": {"filter": [time_range]}},
        "aggs": {
            "temperature": {
                "filter": {
                    "bool": {
                        "filter": [
                            {"term": {"log_type": "capteurs"}},
                            {"term": {"measure": "temperature"}},
                        ]
                    }
                },
                "aggs": {"by_zone": by_zone_temp},
            },
            "co2": {
                "filter": {
                    "bool": {
                        "filter": [
                            {"term": {"log_type": "capteurs"}},
                            {"term": {"measure": "co2"}},
                        ]
                    }
                },
                "aggs": {
                    "by_zone": {
                        "terms": {"field": "zone", "size": 20},
                        "aggs": {"max_value": {"max": {"field": "value"}}},
                    }
                },
            },
            "energy": {
                "filter": {"term": {"log_type": "energie"}},
                "aggs": {
                    "by_zone": {
                        "terms": {"field": "zone", "size": 20},
                        "aggs": {
                            "breached": {"filter": {"term": {"threshold_breached": True}}},
                            "kwh": {
                                "filter": {"term": {"unit": "kWh"}},
                                "aggs": {"max_value": {"max": {"field": "quantity"}}},
                            },
                        },
                    }
                },
            },
            "critical_alerts": {
                "filter": {
                    "bool": {
                        "filter": [
                            {"term": {"log_type": "alertes"}},
                            {"term": {"severity": "critical"}},
                        ]
                    }
                },
                "aggs": {"by_zone": {"terms": {"field": "zone", "size": 20}}},
            },
        },
    }


def _buckets(container, name):
    if not container:
        return []
    return container.get(name, {}).get("buckets", []) or []


def _remove_series(gauge, zone):
    try:
        gauge.remove(zone)
    except KeyError:
        pass


def apply_search_metrics(payload, zones=None):
    zones = tuple(zones or _zones())
    aggregations = (payload or {}).get("aggregations", {}) or {}

    temperature = aggregations.get("temperature", {}) or {}
    seen_temperature = set()
    for bucket in _buckets(temperature, "by_zone"):
        zone = str(bucket.get("key"))
        seen_temperature.add(zone)
        TEMPERATURE_MAX.labels(zone=zone).set(_number(bucket.get("max_value", {}).get("value")))
        TEMPERATURE_AVG.labels(zone=zone).set(_number(bucket.get("avg_value", {}).get("value")))
    known = set(zones) | seen_temperature
    for zone in known - seen_temperature:
        _remove_series(TEMPERATURE_MAX, zone)
        _remove_series(TEMPERATURE_AVG, zone)

    co2 = aggregations.get("co2", {}) or {}
    seen_co2 = set()
    for bucket in _buckets(co2, "by_zone"):
        zone = str(bucket.get("key"))
        seen_co2.add(zone)
        CO2_MAX.labels(zone=zone).set(_number(bucket.get("max_value", {}).get("value")))
    for zone in (set(zones) | seen_co2) - seen_co2:
        _remove_series(CO2_MAX, zone)

    energy = aggregations.get("energy", {}) or {}
    for zone in zones:
        ENERGY_OVERCONSUMPTION.labels(zone=zone).set(0)
    seen_energy = set()
    for bucket in _buckets(energy, "by_zone"):
        zone = str(bucket.get("key"))
        seen_energy.add(zone)
        breached = bucket.get("breached", {}) or {}
        ENERGY_OVERCONSUMPTION.labels(zone=zone).set(_number(breached.get("doc_count")))
        kwh = bucket.get("kwh", {}) or {}
        max_kwh = kwh.get("max_value", {}).get("value")
        if max_kwh is None:
            _remove_series(ENERGY_MAX_KWH, zone)
        else:
            ENERGY_MAX_KWH.labels(zone=zone).set(_number(max_kwh))
    for zone in (set(zones) | seen_energy) - seen_energy:
        _remove_series(ENERGY_MAX_KWH, zone)

    alerts = aggregations.get("critical_alerts", {}) or {}
    seen_alerts = set()
    for bucket in _buckets(alerts, "by_zone"):
        zone = str(bucket.get("key"))
        seen_alerts.add(zone)
        CRITICAL_ALERTS.labels(zone=zone).set(_number(bucket.get("doc_count")))
    for zone in set(zones) - seen_alerts:
        CRITICAL_ALERTS.labels(zone=zone).set(0)


def refresh_metrics():
    now = datetime.now(timezone.utc)
    window_minutes = int(os.environ.get("METRICS_WINDOW_MINUTES", "15"))
    since = (now - timedelta(minutes=window_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    success = False
    try:
        payload = post_json(
            "/" + SEARCH_INDEX_PATTERN + "/_search",
            _metrics_query(since, until),
            timeout=3,
        )
        apply_search_metrics(payload)
        success = True
    except Exception as exc:
        REFRESH_LOGGER.warning(
            "metrics_refresh_failed",
            extra={"extra_fields": {"service": SERVICE_NAME, "error": str(exc)[:200]}},
        )
    try:
        checks = run_dependency_checks()
        for name, outcome in checks.items():
            DEPENDENCY_UP.labels(service=name).set(1 if outcome["ok"] else 0)
    except Exception as exc:
        REFRESH_LOGGER.warning(
            "dependency_refresh_failed",
            extra={"extra_fields": {"service": SERVICE_NAME, "error": str(exc)[:200]}},
        )
    METRICS_REFRESH_OK.set(1 if success else 0)
    METRICS_REFRESH_TS.set(time.time())
    return success


def _refresh_loop(interval):
    while True:
        try:
            refresh_metrics()
        except Exception as exc:
            REFRESH_LOGGER.warning(
                "metrics_loop_error",
                extra={"extra_fields": {"service": SERVICE_NAME, "error": str(exc)[:200]}},
            )
        time.sleep(interval)


def start_metrics_refresher(interval=None):
    if interval is None:
        interval = float(os.environ.get("METRICS_REFRESH_SECONDS", "30"))
    thread = threading.Thread(
        target=_refresh_loop,
        args=(max(interval, 5.0),),
        name="elk-metrics-refresher",
        daemon=True,
    )
    thread.start()
    return thread


def init_observability(app):
    configure_json_logging(app)
    APP_INFO.labels(service=SERVICE_NAME, version=APP_VERSION).set(1)
    for zone in _zones():
        ENERGY_OVERCONSUMPTION.labels(zone=zone).set(0)
        CRITICAL_ALERTS.labels(zone=zone).set(0)

    @app.before_request
    def assign_trace_id():
        g.trace_id = sanitize_trace_id(request.headers.get("X-Trace-Id")) or uuid.uuid4().hex
        g.request_started_at = time.perf_counter()

    @app.after_request
    def finalize_request(response):
        trace_id = getattr(g, "trace_id", None)
        if trace_id:
            response.headers["X-Trace-Id"] = trace_id
        started = getattr(g, "request_started_at", None)
        duration = (time.perf_counter() - started) if started is not None else 0.0
        if request.url_rule is not None:
            endpoint = request.url_rule.rule
        elif request.path.startswith("/static/"):
            endpoint = "static"
        else:
            endpoint = "unmatched"
        status_code = response.status_code
        if request.path != "/metrics":
            HTTP_REQUESTS.labels(
                method=request.method, endpoint=endpoint, status=str(status_code)
            ).inc()
            HTTP_REQUEST_DURATION.labels(method=request.method, endpoint=endpoint).observe(
                duration
            )
        ACCESS_LOGGER.info(
            "http_request",
            extra={
                "trace_id": trace_id,
                "extra_fields": {
                    "service": SERVICE_NAME,
                    "method": request.method,
                    "path": request.path,
                    "endpoint": endpoint,
                    "status": status_code,
                    "duration_ms": round(duration * 1000.0, 2),
                    "remote_addr": request.headers.get("X-Forwarded-For", request.remote_addr),
                },
            },
        )
        return response

    if os.environ.get("ENABLE_METRICS_REFRESHER", "1") == "1":
        start_metrics_refresher()
