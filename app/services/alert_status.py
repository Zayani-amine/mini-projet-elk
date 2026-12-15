import os
from datetime import datetime, timezone

from pymongo.errors import PyMongoError

from app.services.mongo import get_database

STATUS_OPEN = "open"
STATUS_RESOLVED = "resolved"
STATUS_VALUES = (STATUS_OPEN, STATUS_RESOLVED)


class AlertStatusBackendError(RuntimeError):
    pass


def alert_key(index, doc_id):
    return "%s:%s" % (index or "", doc_id or "")


def _collection():
    database_name = os.environ.get("MONGODB_DATABASE", "elk_logs")
    collection_name = os.environ.get("ALERT_STATUS_COLLECTION", "alert_states")
    return get_client_database(database_name).get_collection(collection_name)


def get_client_database(name):
    from app.services.mongo import get_client

    return get_client().get_database(name)


def get_status_map(keys):
    wanted = [str(key) for key in keys if key]
    if not wanted:
        return {}
    try:
        documents = _collection().find(
            {"key": {"$in": wanted}},
            {"_id": 0, "key": 1, "status": 1, "note": 1, "updated_at": 1},
        )
        result = {}
        for document in documents:
            result[document["key"]] = {
                "status": document.get("status") or STATUS_OPEN,
                "note": document.get("note") or "",
                "updated_at": document.get("updated_at"),
            }
        return result
    except PyMongoError as exc:
        raise AlertStatusBackendError("MongoDB alert status is unavailable: %s" % exc) from exc


def set_status(index, doc_id, status, note, alert_id=""):
    if status not in STATUS_VALUES:
        raise ValueError("status must be open or resolved")
    key = alert_key(index, doc_id)
    document = {
        "key": key,
        "alert_id": str(alert_id or ""),
        "status": status,
        "note": str(note or "")[:1000],
        "updated_at": datetime.now(timezone.utc),
    }
    try:
        _collection().update_one({"key": key}, {"$set": document}, upsert=True)
    except PyMongoError as exc:
        raise AlertStatusBackendError("MongoDB alert status is unavailable: %s" % exc) from exc
    return {
        "key": key,
        "index": index,
        "id": doc_id,
        "status": status,
        "note": document["note"],
        "updated_at": document["updated_at"],
    }
