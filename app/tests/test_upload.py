import io
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from bson.objectid import ObjectId
from pymongo.errors import DuplicateKeyError, PyMongoError

from app.api import files as files_api
from app.utils.upload_validation import UploadValidationError, validate_upload


CSV_CONTENT = (
    "@timestamp,log_type,message,sensor_id,zone,measure,value,unit\n"
    "2026-01-01T00:00:00Z,capteurs,temperature elevee,CAP-1,Z1,temperature,25.5,C\n"
)
TXT_CONTENT = (
    "@timestamp|log_type|message|sensor_id|zone|measure|value|unit\n"
    "2026-01-01T00:00:00Z|capteurs|temperature elevee|CAP-1|Z1|temperature|25.5|C\n"
)
JSON_CONTENT = (
    '{"@timestamp":"2026-01-01T00:00:00Z","log_type":"capteurs","message":"ok",'
    '"sensor_id":"CAP-1","zone":"Z1","measure":"temperature","value":25.5,"unit":"C"}\n'
)


class FakeInsertResult:
    inserted_id = ObjectId()


class FakeCollection:
    def __init__(self, document=None, insert_error=None):
        self.document = document
        self.insert_error = insert_error
        self.inserted = []
        self.updated = []
        self.lookups = []

    def insert_one(self, document):
        if self.insert_error:
            raise self.insert_error
        self.inserted.append(document)
        return FakeInsertResult()

    def update_one(self, query, update):
        self.updated.append((query, update))
        return SimpleNamespace(modified_count=1)

    def find_one(self, query):
        self.lookups.append(query)
        if self.document and query.get("_id") == self.document.get("_id"):
            return self.document
        return None


def test_validate_upload_csv_txt_and_json():
    csv_result = validate_upload("capteurs_test.csv", CSV_CONTENT.encode(), 1000)
    assert csv_result["format"] == "csv"
    assert csv_result["log_type"] == "capteurs"
    assert csv_result["logs_count"] == 1
    assert csv_result["records"][0]["measure"] == "temperature"
    assert len(csv_result["sha256"]) == 64
    assert csv_result["size_bytes"] == len(CSV_CONTENT.encode())
    assert csv_result["preview"] == [line.strip() for line in CSV_CONTENT.splitlines()]

    txt_result = validate_upload("capteurs_test.txt", TXT_CONTENT.encode(), 1000)
    assert txt_result["format"] == "txt"
    assert txt_result["records"][0]["sensor_id"] == "CAP-1"

    json_result = validate_upload("capteurs_test.json", JSON_CONTENT.encode(), 1000)
    assert json_result["format"] == "json"
    assert json_result["log_type"] == "capteurs"
    assert json_result["records"][0]["value"] == 25.5


def test_validate_upload_detects_log_type_from_filename_and_preview_limit():
    header = "@timestamp,alert_id,sensor_id,severity,rule,threshold\n"
    rows = "".join(
        "2026-01-01T00:00:%02dZ,ALT-1,CAP-1,critical,rule-%d,30\n" % (index, index)
        for index in range(12)
    )
    result = validate_upload("alertes_2026.csv", (header + rows).encode(), 10000)
    assert result["log_type"] == "alertes"
    assert result["logs_count"] == 12
    assert len(result["preview"]) == 10


@pytest.mark.parametrize(
    "filename, content, max_bytes, status, message",
    [
        ("a.csv", b"", 10, 400, "empty"),
        ("a.csv", b"x" * 11, 10, 413, "too large"),
        ("a.exe", b"data", 10000, 415, "Unsupported file format"),
        ("a.csv", b"\xff\xfe\x00", 10000, 400, "UTF-8"),
        ("a.csv", b"   \n", 10000, 400, "contains no log records"),
        ("a.json", b'{"@timestamp":"bad"', 10000, 400, "Invalid JSON on line 1"),
        ("a.json", b"[]", 10000, 400, "Line 1 must be a JSON object"),
        (
            "a.csv",
            b"@timestamp,sensor_id\n2026-01-01T00:00:00Z,CAP-1\n",
            10000,
            400,
            "Unknown or missing log_type",
        ),
        (
            "capteurs.csv",
            b"@timestamp,log_type,sensor_id\n2026-01-01T00:00:00Z,capteurs,CAP-1\n",
            10000,
            400,
            "missing required field 'zone'",
        ),
        (
            "a.csv",
            b"@timestamp,log_type,sensor_id,zone,measure,value,unit\n"
            b"bad,capteurs,CAP-1,Z1,temperature,1,C\n",
            10000,
            400,
            "invalid @timestamp",
        ),
        (
            "capteurs.csv",
            b"@timestamp,log_type,sensor_id,zone,measure,value,unit\n"
            b"2026-01-01T00:00:00Z,capteurs,CAP-1,Z1,temperature,1,C\n"
            b"2026-01-01T00:00:01Z,alertes,CAP-1,Z1,temperature,1,C\n",
            10000,
            400,
            "declares log_type 'alertes', expected 'capteurs'",
        ),
    ],
)
def test_validate_upload_rejects_invalid_files(filename, content, max_bytes, status, message):
    with pytest.raises(UploadValidationError, match=message) as exc_info:
        validate_upload(filename, content, max_bytes)
    assert exc_info.value.status_code == status


def test_upload_endpoint_success_csv(client, app, storage, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_UPLOAD_BYTES", 10000)
    collection = FakeCollection()
    monkeypatch.setattr(files_api, "get_files_collection", lambda: collection)
    response = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(CSV_CONTENT.encode()), "capteurs_test.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 201
    payload = response.get_json()
    assert payload["original_name"] == "capteurs_test.csv"
    assert payload["log_type"] == "capteurs"
    assert payload["format"] == "csv"
    assert payload["logs_count"] == 1
    assert payload["status"] == "ingesting"
    assert payload["stored_name"] == payload["source_file_id"] + ".csv"
    assert len(payload["file_id"]) == 24
    assert payload["upload_path"] == "uploads/" + payload["stored_name"]
    assert payload["stored_name"].endswith(".csv")
    staged = storage / "staging" / payload["stored_name"]
    published = storage / "inbox" / payload["stored_name"]
    assert staged.read_bytes() == CSV_CONTENT.encode()
    assert published.read_bytes() == CSV_CONTENT.encode()
    assert len(collection.inserted) == 1
    assert collection.inserted[0]["status"] == "validated"
    assert collection.inserted[0]["sha256"] == payload["sha256"]
    assert len(collection.updated) == 1
    update_set = collection.updated[0][1]["$set"]
    assert update_set["status"] == "ingesting"
    assert "sent_at" in update_set


def test_upload_endpoint_txt_is_published_as_csv(client, app, storage, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_UPLOAD_BYTES", 10000)
    collection = FakeCollection()
    monkeypatch.setattr(files_api, "get_files_collection", lambda: collection)
    response = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(TXT_CONTENT.encode()), "capteurs_test.txt")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 201
    payload = response.get_json()
    assert payload["format"] == "txt"
    assert payload["stored_name"].endswith(".txt")
    published = storage / "inbox" / (payload["source_file_id"] + ".csv")
    assert published.exists()
    assert published.read_text(encoding="utf-8").splitlines() == [
        "@timestamp,log_type,message,sensor_id,zone,measure,value,unit",
        "2026-01-01T00:00:00Z,capteurs,temperature elevee,CAP-1,Z1,temperature,25.5,C",
    ]
    assert payload["upload_path"] == "uploads/" + payload["source_file_id"] + ".csv"


def test_upload_endpoint_missing_and_invalid_file(client, app, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_UPLOAD_BYTES", 10000)
    missing = client.post("/api/v1/upload", data={}, content_type="multipart/form-data")
    assert missing.status_code == 400
    assert missing.get_json()["error"]["code"] == "MISSING_FILE"

    unsupported = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(b"data"), "capteurs_test.exe")},
        content_type="multipart/form-data",
    )
    assert unsupported.status_code == 415
    assert unsupported.get_json()["error"]["code"] == "INVALID_UPLOAD"

    too_big = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(b"x" * 10001), "capteurs_test.csv")},
        content_type="multipart/form-data",
    )
    assert too_big.status_code == 413
    assert too_big.get_json()["error"]["code"] == "INVALID_UPLOAD"


def test_upload_endpoint_duplicate_removes_staged_file(client, app, storage, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_UPLOAD_BYTES", 10000)
    collection = FakeCollection(insert_error=DuplicateKeyError("duplicate"))
    monkeypatch.setattr(files_api, "get_files_collection", lambda: collection)
    response = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(CSV_CONTENT.encode()), "capteurs_test.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 409
    assert response.get_json()["error"]["code"] == "DUPLICATE_FILE"
    assert list((storage / "staging").iterdir()) == []


def test_upload_endpoint_database_failure_removes_staged_file(client, app, storage, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_UPLOAD_BYTES", 10000)
    collection = FakeCollection(insert_error=PyMongoError("mongo down"))
    monkeypatch.setattr(files_api, "get_files_collection", lambda: collection)
    response = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(CSV_CONTENT.encode()), "capteurs_test.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"
    assert list((storage / "staging").iterdir()) == []


def test_upload_endpoint_publish_failure_marks_document_failed(client, app, storage, monkeypatch):
    monkeypatch.setitem(app.config, "MAX_UPLOAD_BYTES", 10000)
    collection = FakeCollection()
    monkeypatch.setattr(files_api, "get_files_collection", lambda: collection)

    def fail_publish(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(files_api, "_publish_to_inbox", fail_publish)
    response = client.post(
        "/api/v1/upload",
        data={"file": (io.BytesIO(CSV_CONTENT.encode()), "capteurs_test.csv")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "PUBLISH_FAILED"
    assert len(collection.updated) == 1
    failed = collection.updated[0][1]["$set"]
    assert failed["status"] == "failed"
    assert "disk full" in failed["error_message"]


def test_serialize_file_handles_dates_and_preview():
    now = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    document = {
        "_id": ObjectId(),
        "original_name": "a.csv",
        "uploaded_at": now,
        "updated_at": now,
        "sent_at": None,
    }
    payload = files_api._serialize_file(document)
    assert payload["file_id"] == str(document["_id"])
    assert payload["uploaded_at"] == "2026-01-01T00:00:00+00:00"
    assert payload["updated_at"] == "2026-01-01T00:00:00+00:00"
    assert payload["sent_at"] is None
    assert payload["preview"] == []


def test_get_file_success_and_errors(client, monkeypatch):
    object_id = ObjectId()
    now = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    document = {
        "_id": object_id,
        "original_name": "capteurs.csv",
        "uploaded_at": now,
        "updated_at": now,
        "preview": ["ligne 1"],
    }
    collection = FakeCollection(document=document)
    monkeypatch.setattr(files_api, "get_files_collection", lambda: collection)
    response = client.get("/api/v1/files/" + str(object_id))
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["file_id"] == str(object_id)
    assert payload["preview"] == ["ligne 1"]
    assert payload["uploaded_at"] == "2026-01-01T00:00:00+00:00"

    invalid = client.get("/api/v1/files/not-an-object-id")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_FILE_ID"

    missing = client.get("/api/v1/files/" + str(ObjectId()))
    assert missing.status_code == 404
    assert missing.get_json()["error"]["code"] == "FILE_NOT_FOUND"

    class BrokenCollection:
        def find_one(self, query):
            raise PyMongoError("mongo down")

    monkeypatch.setattr(files_api, "get_files_collection", lambda: BrokenCollection())
    unavailable = client.get("/api/v1/files/" + str(ObjectId()))
    assert unavailable.status_code == 503
    assert unavailable.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"
