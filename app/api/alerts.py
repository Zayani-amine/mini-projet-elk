from apiflask import APIBlueprint
from flask import jsonify, request

from app.api.errors import ERROR_RESPONSE, error_response
from app.services.alert_status import (
    STATUS_OPEN,
    STATUS_RESOLVED,
    STATUS_VALUES,
    AlertStatusBackendError,
    alert_key,
    get_status_map,
    set_status,
)
from app.services.elasticsearch_client import ElasticsearchError, post_json
from app.services.elasticsearch_search import SEARCH_INDEX_PATTERN

api_v1_alerts = APIBlueprint(
    "api_v1_alerts",
    __name__,
    url_prefix="/api/v1",
    tag="Alertes",
)

SUCCESS_JSON = {
    "description": "Réponse JSON",
    "content": {"application/json": {"schema": {"type": "object"}}},
}

MAX_SCAN = 5000
SOURCE_FIELDS = [
    "@timestamp", "severity", "zone", "entity_id", "sensor_id", "meter_id",
    "room_id", "message", "rule", "log_type", "alert_id", "value", "threshold",
    "measure", "equipment_id", "predicted_failure",
]


def _integer(name, default, minimum, maximum):
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        raise ValueError("%s must be an integer" % name)
    if value < minimum or value > maximum:
        raise ValueError("%s must be between %d and %d" % (name, minimum, maximum))
    return value


def _clean(name, max_length=128):
    return str(request.args.get(name, "") or "").strip()[:max_length]


def _filters(status_filter):
    filters = [
        {"term": {"log_type": {"value": "alertes", "case_insensitive": True}}},
    ]
    severity = _clean("severity", 64).lower()
    if severity:
        filters.append({"term": {"severity": {"value": severity, "case_insensitive": True}}})
    zone = _clean("zone")
    if zone:
        filters.append({"term": {"zone": {"value": zone, "case_insensitive": True}}})
    date_from = _clean("from", 64)
    date_to = _clean("to", 64)
    if date_from and date_to:
        filters.append({"range": {"@timestamp": {"gte": date_from, "lte": date_to}}})
    elif date_from:
        filters.append({"range": {"@timestamp": {"gte": date_from}}})
    elif date_to:
        filters.append({"range": {"@timestamp": {"lte": date_to}}})
    return filters


def _search(filters, size, from_position=0, sort_order="desc"):
    body = {
        "size": size,
        "from": from_position,
        "sort": [{"@timestamp": sort_order}],
        "query": {"bool": {"filter": filters}},
        "track_total_hits": True,
        "_source": SOURCE_FIELDS,
    }
    payload = post_json("/" + SEARCH_INDEX_PATTERN + "/_search", body)
    hits = (payload or {}).get("hits") or {}
    total = hits.get("total") or {}
    if isinstance(total, dict):
        total = total.get("value", 0)
    return list(hits.get("hits") or []), int(total)


def _serialize(hit, status_map):
    source = dict(hit.get("_source") or {})
    index = hit.get("_index")
    doc_id = hit.get("_id")
    key = alert_key(index, doc_id)
    state = status_map.get(key) or {}
    source["_index"] = index
    source["_id"] = doc_id
    source["alert_status"] = state.get("status") or STATUS_OPEN
    source["alert_note"] = state.get("note") or ""
    source["alert_updated_at"] = state.get("updated_at")
    return source


@api_v1_alerts.get("/alerts")
@api_v1_alerts.doc(
    summary="Lister les alertes avec leur statut de traitement",
    tags=["Alertes"],
    description="Interroge Elasticsearch et joint le statut En cours ou Résolu stocké dans MongoDB.",
    responses={200: SUCCESS_JSON, 400: ERROR_RESPONSE, 503: ERROR_RESPONSE},
)
def list_alerts():
    try:
        page = _integer("page", 1, 1, 10000)
        size = _integer("size", 50, 1, 100)
        status_filter = _clean("status", 16).lower()
        if status_filter and status_filter not in ("all",) + STATUS_VALUES:
            raise ValueError("status must be open, resolved or all")
        sort_order = _clean("sort", 8).lower()
        if sort_order not in ("recent", "oldest"):
            sort_order = "recent"
        es_order = "desc" if sort_order == "recent" else "asc"
    except ValueError as exc:
        return error_response("INVALID_ALERT_PARAMS", str(exc), 400)

    filters = _filters(status_filter)
    try:
        if status_filter in (STATUS_OPEN, STATUS_RESOLVED):
            candidates, total_all = _search(filters, min(MAX_SCAN, 10000), 0, es_order)
            status_map = get_status_map([alert_key(h["_index"], h["_id"]) for h in candidates])
            matching = [
                h for h in candidates
                if (status_map.get(alert_key(h["_index"], h["_id"])) or {}).get("status", STATUS_OPEN) == status_filter
            ]
            total = len(matching)
            hits = matching[(page - 1) * size: page * size]
        else:
            hits, total = _search(filters, size, (page - 1) * size, es_order)
            status_map = get_status_map([alert_key(h["_index"], h["_id"]) for h in hits])
        all_keys = [alert_key(h["_index"], h["_id"]) for h in hits]
        state_map = get_status_map(all_keys)
        results = [_serialize(hit, state_map) for hit in hits]
    except (ElasticsearchError, AlertStatusBackendError) as exc:
        return error_response("ALERT_BACKEND_UNAVAILABLE", str(exc), 503)
    except Exception as exc:
        if getattr(exc, "code", None) == 404:
            results, total = [], 0
        else:
            return error_response("ALERT_BACKEND_UNAVAILABLE", str(exc), 503)

    return jsonify({
        "results": results,
        "total": total,
        "page": page,
        "size": size,
        "status_filter": status_filter or "all",
    }), 200


@api_v1_alerts.get("/alerts/detail")
@api_v1_alerts.doc(
    summary="Détail d'une alerte",
    tags=["Alertes"],
    description="Retourne le document Elasticsearch et son statut de traitement.",
    responses={200: SUCCESS_JSON, 400: ERROR_RESPONSE, 404: ERROR_RESPONSE, 503: ERROR_RESPONSE},
)
def alert_detail():
    index = str(request.args.get("index", "") or "").strip()
    doc_id = str(request.args.get("id", "") or "").strip()
    if not index or not doc_id:
        return error_response("INVALID_ALERT_PARAMS", "index and id are required", 400)
    try:
        hits, _total = _search_for_index(index, doc_id)
        if not hits:
            return error_response("ALERT_NOT_FOUND", "Alert not found", 404)
        state_map = get_status_map([alert_key(index, doc_id)])
        result = _serialize(hits[0], state_map)
    except (ElasticsearchError, AlertStatusBackendError) as exc:
        return error_response("ALERT_BACKEND_UNAVAILABLE", str(exc), 503)
    return jsonify({"alert": result}), 200


def _search_for_index(index, doc_id):
    safe_index = "".join(character for character in index if character.isalnum() or character in "-_.,*")
    body = {
        "size": 1,
        "query": {"ids": {"values": [doc_id]}},
        "_source": SOURCE_FIELDS,
    }
    payload = post_json("/" + safe_index + "/_search", body)
    hits = ((payload or {}).get("hits") or {}).get("hits") or []
    return hits, 1 if hits else 0


@api_v1_alerts.patch("/alerts/status")
@api_v1_alerts.doc(
    summary="Mettre à jour le statut d'une alerte",
    tags=["Alertes"],
    description="Enregistre En cours ou Résolu avec une note facultative dans MongoDB.",
    responses={200: SUCCESS_JSON, 400: ERROR_RESPONSE, 503: ERROR_RESPONSE},
)
def update_alert_status():
    payload = request.get_json(silent=True) or {}
    index = str(payload.get("index", "") or "").strip()
    doc_id = str(payload.get("id", "") or "").strip()
    status = str(payload.get("status", "") or "").strip().lower()
    note = str(payload.get("note", "") or "")
    if not index or not doc_id:
        return error_response("INVALID_ALERT_PARAMS", "index and id are required", 400)
    if status not in STATUS_VALUES:
        return error_response("INVALID_ALERT_PARAMS", "status must be open or resolved", 400)
    alert_id = str(payload.get("alert_id", "") or "")
    try:
        result = set_status(index, doc_id, status, note, alert_id)
    except ValueError as exc:
        return error_response("INVALID_ALERT_PARAMS", str(exc), 400)
    except AlertStatusBackendError as exc:
        return error_response("ALERT_BACKEND_UNAVAILABLE", str(exc), 503)
    return jsonify({"status": result}), 200
