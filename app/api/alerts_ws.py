import json
import os
import time

from app.services.elasticsearch_client import post_json
from app.services.elasticsearch_search import SEARCH_INDEX_PATTERN

ALERT_SOURCE_FIELDS = [
    "@timestamp", "severity", "zone", "entity_id", "sensor_id", "meter_id",
    "room_id", "message", "rule", "log_type", "alert_id",
]


def _alert_key(hit):
    source = hit.get("_source") or {}
    return str(source.get("alert_id") or hit.get("_id") or source.get("@timestamp") or "")


def _to_payload(hit):
    source = dict(hit.get("_source") or {})
    return {
        "id": str(source.get("alert_id") or hit.get("_id") or ""),
        "timestamp": source.get("@timestamp"),
        "severity": source.get("severity"),
        "zone": source.get("zone"),
        "entity_id": source.get("entity_id") or source.get("sensor_id") or source.get("meter_id") or source.get("room_id"),
        "message": source.get("message") or source.get("rule") or "Alerte critique",
        "log_type": source.get("log_type"),
        "index": hit.get("_index"),
        "status": "open",
    }


def _alert_filters(since_iso=None):
    filters = [
        {"term": {"log_type": {"value": "alertes", "case_insensitive": True}}},
        {"term": {"severity": {"value": "critical", "case_insensitive": True}}},
    ]
    if since_iso:
        filters.append({"range": {"@timestamp": {"gte": since_iso}}})
    return filters


def _search_alerts(size, order, since_iso=None):
    body = {
        "size": min(500, max(1, size)),
        "sort": [{"@timestamp": order}],
        "query": {"bool": {"filter": _alert_filters(since_iso)}},
        "_source": ALERT_SOURCE_FIELDS,
    }
    payload = post_json("/" + SEARCH_INDEX_PATTERN + "/_search", body)
    return ((payload or {}).get("hits") or {}).get("hits") or []


def register_alerts_ws(sock):
    @sock.route("/ws/alerts")
    def alerts_ws(ws):
        poll_seconds = max(2, int(os.environ.get("ALERT_WS_POLL_SECONDS", "5")))
        batch_size = min(200, max(20, int(os.environ.get("ALERT_WS_BATCH", "50"))))
        pages = min(5, max(1, int(os.environ.get("ALERT_WS_PAGES", "3"))))
        since_iso = None
        seen = set()
        initial = True
        try:
            ws.send(json.dumps({"type": "hello", "message": "connected"}))
        except Exception:
            return
        while True:
            try:
                new_items = []
                try:
                    if initial:
                        hits = _search_alerts(batch_size, "desc")
                        if hits:
                            since_iso = ((hits[0].get("_source") or {}).get("@timestamp")) or since_iso
                        for hit in hits:
                            key = _alert_key(hit)
                            if key:
                                seen.add(key)
                    else:
                        hits = _search_alerts(batch_size * pages, "asc", since_iso)
                        for hit in hits:
                            key = _alert_key(hit)
                            if key and key in seen:
                                continue
                            if key:
                                seen.add(key)
                            new_items.append(_to_payload(hit))
                            timestamp = ((hit.get("_source") or {}).get("@timestamp"))
                            if timestamp and (since_iso is None or timestamp > since_iso):
                                since_iso = timestamp
                except Exception:
                    hits = []
                if len(seen) > 2000:
                    seen = set(list(seen)[-1000:])
                if new_items and not initial:
                    ws.send(json.dumps({"type": "alerts", "items": new_items}))
                else:
                    ws.send(json.dumps({"type": "heartbeat", "ts": int(time.time())}))
                initial = False
                time.sleep(poll_seconds)
            except Exception:
                break
