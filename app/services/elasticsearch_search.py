import os
from datetime import datetime, timezone

from app.services.elasticsearch_client import ElasticsearchError, post_json
from app.utils.upload_validation import LOG_TYPES

SEARCH_INDEX_PATTERN = os.environ.get("SEARCH_INDEX_PATTERN", "sb-logs-*,logs-*")
SEARCH_FIELDS_EXACT = [
    "entity_id^5",
    "message.keyword^4",
    "message^3",
    "zone^2",
    "measure^2",
    "status^2",
    "severity^2",
    "rule^2",
    "equipment_type^2",
    "energy_type^2",
]
SEARCH_FIELDS_FUZZY = [
    "message^3",
    "entity_id^2",
    "zone",
    "measure",
    "status",
    "severity",
    "rule",
    "equipment_type",
    "energy_type",
]
SUGGEST_AGG_FIELDS = [
    ("log_type", "log_type"),
    ("severity", "severity"),
    ("zone", "zone"),
    ("measure", "measure"),
    ("status", "status"),
    ("rule", "rule"),
    ("equipment_type", "equipment_type"),
    ("energy_type", "energy_type"),
    ("sensor_id", "sensor_id"),
    ("meter_id", "meter_id"),
    ("room_id", "room_id"),
    ("equipment_id", "equipment_id"),
    ("message_keyword", "message.keyword"),
]
SUGGEST_FUZZY_FIELDS = [
    "message^3",
    "sensor_id^2",
    "meter_id^2",
    "room_id^2",
    "zone",
    "measure",
    "status",
    "severity",
    "rule",
    "equipment_type",
    "energy_type",
    "log_type",
]
SORT_VALUES = {"recent": "desc", "oldest": "asc"}


class SearchValidationError(ValueError):
    pass


class SearchBackendError(RuntimeError):
    pass


def _clean(value, name, max_length=256):
    text = str(value or "").strip()
    if len(text) > max_length:
        raise SearchValidationError("%s is too long (max %d characters)" % (name, max_length))
    return text


def _integer(value, name, default, minimum, maximum=None):
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise SearchValidationError("%s must be an integer" % name) from exc
    if number < minimum or (maximum is not None and number > maximum):
        if maximum is None:
            raise SearchValidationError("%s must be at least %d" % (name, minimum))
        raise SearchValidationError("%s must be between %d and %d" % (name, minimum, maximum))
    return number


def _date(value, name):
    text = _clean(value, name, 64)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SearchValidationError("%s must be an ISO-8601 date" % name) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_search_params(args, max_size=100):
    q = _clean(args.get("q"), "q")
    log_type = _clean(args.get("log_type"), "log_type", 64).lower() or None
    if log_type and log_type not in LOG_TYPES:
        raise SearchValidationError("Unknown log_type '%s'" % log_type)

    date_from = _date(args.get("from"), "from")
    date_to = _date(args.get("to"), "to")
    if date_from and date_to and date_from > date_to:
        raise SearchValidationError("from must be before to")

    sort = _clean(args.get("sort"), "sort", 16).lower() or "recent"
    if sort not in SORT_VALUES:
        raise SearchValidationError("Unknown sort '%s'" % sort)

    return {
        "q": q,
        "log_type": log_type,
        "source_file_id": _clean(args.get("source_file_id"), "source_file_id", 128) or None,
        "severity": _clean(args.get("severity"), "severity", 64).lower() or None,
        "zone": _clean(args.get("zone"), "zone", 128) or None,
        "entity_id": _clean(args.get("entity_id"), "entity_id", 128) or None,
        "date_from": date_from,
        "date_to": date_to,
        "page": _integer(args.get("page"), "page", 1, 1),
        "size": _integer(args.get("size"), "size", 20, 1, max_size),
        "sort": sort,
    }


def parse_suggest_params(args, max_size=8):
    params = parse_search_params(args, max_size=max_size)
    params.pop("page", None)
    params.pop("sort", None)
    if params["q"] and len(params["q"]) < 2:
        params["q"] = ""
    return params


def build_query(params):
    should = []
    filters = []
    if params["q"]:
        should.extend(
            [
                {
                    "multi_match": {
                        "query": params["q"],
                        "fields": SEARCH_FIELDS_EXACT,
                        "type": "best_fields",
                        "operator": "and",
                        "boost": 3,
                    }
                },
                {
                    "multi_match": {
                        "query": params["q"],
                        "fields": SEARCH_FIELDS_FUZZY,
                        "type": "best_fields",
                        "operator": "or",
                        "fuzziness": "AUTO",
                        "prefix_length": 1,
                        "max_expansions": 50,
                        "boost": 1,
                    }
                },
            ]
        )
        for field in ("entity_id", "zone", "sensor_id", "meter_id", "room_id", "equipment_id", "severity", "status", "measure", "log_type", "rule", "equipment_type", "energy_type", "source_file"):
            should.append({"term": {field: {"value": params["q"], "case_insensitive": True, "boost": 2}}})

    for key, field in (
        ("log_type", "log_type"),
        ("source_file_id", "source_file_id"),
        ("severity", "severity"),
        ("zone", "zone"),
        ("entity_id", "entity_id"),
    ):
        if params[key]:
            filters.append({"term": {field: {"value": params[key], "case_insensitive": True}}})

    if params["date_from"] or params["date_to"]:
        bounds = {}
        if params["date_from"]:
            bounds["gte"] = params["date_from"].isoformat()
        if params["date_to"]:
            bounds["lte"] = params["date_to"].isoformat()
        filters.append({"range": {"@timestamp": bounds}})

    if should or filters:
        query = {"bool": {"filter": filters}}
        if should:
            query["bool"]["should"] = should
            query["bool"]["minimum_should_match"] = 1
        return query
    return {"match_all": {}}


def build_history_document(params, result, cache_hit=False):
    return {
        "created_at": datetime.now(timezone.utc),
        "query": params["q"],
        "filters": {
            "log_types": [params["log_type"]] if params["log_type"] else [],
            "severity": params["severity"],
            "zone": params["zone"],
            "entity_id": params["entity_id"],
            "date_from": params["date_from"],
            "date_to": params["date_to"],
            "source_file_id": params["source_file_id"],
            "size": params["size"],
        },
        "sort": params["sort"],
        "page": params["page"],
        "results_count": result["total"],
        "took_ms": result["took_ms"],
        "cache_hit": bool(cache_hit),
    }


def search_logs(params):
    body = {
        "query": build_query(params),
        "from": (params["page"] - 1) * params["size"],
        "size": params["size"],
        "sort": [{"@timestamp": SORT_VALUES[params["sort"]]}],
        "track_total_hits": True,
    }
    try:
        payload = post_json("/" + SEARCH_INDEX_PATTERN + "/_search", body)
    except ElasticsearchError as exc:
        raise SearchBackendError(str(exc)) from exc
    except Exception as exc:
        if getattr(exc, "code", None) == 404:
            payload = {"took": 0, "hits": {"total": {"value": 0}, "hits": []}}
        else:
            raise SearchBackendError("Elasticsearch search failed: %s" % exc) from exc

    hits = payload.get("hits", {})
    total = hits.get("total", {})
    if isinstance(total, dict):
        total = total.get("value", 0)
    results = []
    for hit in hits.get("hits", []):
        source = dict(hit.get("_source") or {})
        source["_index"] = hit.get("_index")
        source["_id"] = hit.get("_id")
        results.append(source)
    return {
        "results": results,
        "total": int(total),
        "page": params["page"],
        "size": params["size"],
        "took_ms": int(payload.get("took", 0)),
    }


def _suggest_filters(params):
    filters = []
    for key, field in (
        ("log_type", "log_type"),
        ("source_file_id", "source_file_id"),
        ("severity", "severity"),
        ("zone", "zone"),
        ("entity_id", "entity_id"),
    ):
        if params.get(key):
            filters.append({"term": {field: {"value": params[key], "case_insensitive": True}}})
    if params.get("date_from") or params.get("date_to"):
        bounds = {}
        if params.get("date_from"):
            bounds["gte"] = params["date_from"].isoformat()
        if params.get("date_to"):
            bounds["lte"] = params["date_to"].isoformat()
        filters.append({"range": {"@timestamp": bounds}})
    return filters


def build_suggest_query(params):
    q = params.get("q", "")
    if not q:
        return {"size": 0, "track_total_hits": False, "aggs": {}}

    filters = _suggest_filters(params)
    aggs = {}
    for name, field in SUGGEST_AGG_FIELDS:
        aggs["prefix_" + name] = {
            "filter": {"prefix": {field: {"value": q, "case_insensitive": True}}},
            "aggs": {"values": {"terms": {"field": field, "size": 3}}},
        }

    fuzzy_bool = {
        "should": [
            {
                "multi_match": {
                    "query": q,
                    "fields": SUGGEST_FUZZY_FIELDS,
                    "type": "best_fields",
                    "operator": "or",
                    "fuzziness": "AUTO",
                    "prefix_length": 1,
                    "max_expansions": 20,
                    "boost": 1,
                }
            }
        ],
        "minimum_should_match": 1,
    }
    if filters:
        fuzzy_bool["filter"] = filters

    for name, field in SUGGEST_AGG_FIELDS:
        aggs["fuzzy_" + name] = {
            "filter": {"bool": fuzzy_bool},
            "aggs": {"values": {"terms": {"field": field, "size": 3}}},
        }

    return {"size": 0, "track_total_hits": False, "aggs": aggs}


def suggest_values(params):
    body = build_suggest_query(params)
    if not body["aggs"]:
        return {"suggestions": [], "took_ms": 0}

    try:
        payload = post_json("/" + SEARCH_INDEX_PATTERN + "/_search", body)
    except ElasticsearchError as exc:
        raise SearchBackendError(str(exc)) from exc
    except Exception as exc:
        if getattr(exc, "code", None) == 404:
            return {"suggestions": [], "took_ms": 0}
        raise SearchBackendError("Elasticsearch suggestions failed: %s" % exc) from exc

    aggregations = payload.get("aggregations", {})
    suggestions = []
    seen = set()
    for phase in ("prefix", "fuzzy"):
        for name, field in SUGGEST_AGG_FIELDS:
            aggregation = aggregations.get(phase + "_" + name, {})
            buckets = aggregation.get("values", {}).get("buckets", [])
            for bucket in buckets:
                value = str(bucket.get("key", "")).strip()
                if not value or value in seen:
                    continue
                seen.add(value)
                suggestions.append(
                    {
                        "value": value,
                        "field": "message" if field == "message.keyword" else field,
                        "count": int(bucket.get("doc_count", 0)),
                    }
                )
                if len(suggestions) >= params["size"]:
                    return {
                        "suggestions": suggestions,
                        "took_ms": int(payload.get("took", 0)),
                    }
    return {"suggestions": suggestions, "took_ms": int(payload.get("took", 0))}
