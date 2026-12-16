import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import generate_logs as gl
from app.utils.upload_validation import REQUIRED_FIELDS


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 1, 1, 12, 0, 0, tzinfo=tz or timezone.utc)


def test_iso_formats_utc_timestamp():
    value = datetime(2026, 1, 1, 2, 3, 4, tzinfo=timezone.utc)
    assert gl.iso(value) == "2026-01-01T02:03:04Z"


def test_build_records_generates_consistent_valid_logs(monkeypatch):
    monkeypatch.setattr(gl, "datetime", FixedDateTime)
    args = SimpleNamespace(seed=42, sensors=5, hours=2)
    records = gl.build_records(args)
    assert set(records) == set(gl.LOG_TYPES)
    assert len(records["capteurs"]) == 10
    assert len(records["energie"]) == 6
    assert len(records["occupation"]) == 6
    assert len(records["maintenance"]) <= 5
    assert all(row["log_type"] == "capteurs" for row in records["capteurs"])
    assert all(row["log_type"] == "energie" for row in records["energie"])
    assert all(row["log_type"] == "occupation" for row in records["occupation"])
    assert all(row["log_type"] == "maintenance" for row in records["maintenance"])
    assert all(row["log_type"] == "alertes" for row in records["alertes"])

    for log_type, rows in records.items():
        for row in rows:
            for field in REQUIRED_FIELDS[log_type]:
                assert field in row and row[field] not in (None, "")
            datetime.fromisoformat(row["@timestamp"].replace("Z", "+00:00"))

    alert_ids = [row["alert_id"] for row in records["alertes"]]
    assert len(alert_ids) == len(set(alert_ids))
    for row in records["alertes"]:
        assert row["severity"] in ("warning", "critical")
        assert row["rule"] == row["measure"] + "_" + row["severity"]
        assert row["threshold"] > 0

    again = gl.build_records(SimpleNamespace(seed=42, sensors=5, hours=2))
    assert again == records


def test_write_records_all_formats_and_inbox(tmp_path):
    rows = [
        {
            "@timestamp": "2026-01-01T00:00:00Z",
            "log_type": "capteurs",
            "message": " température élevée ",
        }
    ]
    records = {"capteurs": rows, "alertes": []}
    out = tmp_path / "out"
    inbox = tmp_path / "inbox"
    args = SimpleNamespace(out=str(out), inbox=str(inbox), format="all")
    gl.write_records(records, "STAMP", args)

    json_path = out / "capteurs_STAMP.json"
    csv_path = out / "capteurs_STAMP.csv"
    txt_path = out / "capteurs_STAMP.txt"
    assert json_path.exists() and csv_path.exists() and txt_path.exists()
    assert not (out / "alertes_STAMP.json").exists()
    assert json.loads(json_path.read_text(encoding="utf-8"))["message"] == " température élevée "
    assert (inbox / "capteurs_STAMP.json").read_text(encoding="utf-8") == json_path.read_text(encoding="utf-8")
    assert not (inbox / "capteurs_STAMP.csv").exists()

    with csv_path.open(encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))
    assert csv_rows[0]["message"] == " température élevée "
    with txt_path.open(encoding="utf-8", newline="") as handle:
        txt_rows = list(csv.DictReader(handle, delimiter="|"))
    assert txt_rows[0]["log_type"] == "capteurs"


def test_write_records_single_format(tmp_path):
    records = {"capteurs": [{"a": "1", "b": "2"}]}
    out = tmp_path / "csv"
    gl.write_records(
        records,
        "S",
        SimpleNamespace(out=str(out), inbox=None, format="csv"),
    )
    assert sorted(p.name for p in out.iterdir()) == ["capteurs_S.csv"]

    out_json = tmp_path / "json"
    gl.write_records(
        {"capteurs": [{"a": 1}]},
        "S",
        SimpleNamespace(out=str(out_json), inbox="", format="json"),
    )
    assert sorted(p.name for p in out_json.iterdir()) == ["capteurs_S.json"]
    assert json.loads((out_json / "capteurs_S.json").read_text(encoding="utf-8")) == {"a": 1}

    out_txt = tmp_path / "txt"
    gl.write_records(
        {"capteurs": [{"a": "1", "b": "2"}]},
        "S",
        SimpleNamespace(out=str(out_txt), inbox=None, format="txt"),
    )
    assert sorted(p.name for p in out_txt.iterdir()) == ["capteurs_S.txt"]
    assert (out_txt / "capteurs_S.txt").read_text(encoding="utf-8").splitlines() == [
        "a|b",
        "1|2",
    ]


def test_write_records_skips_empty_and_creates_directories(tmp_path):
    out = tmp_path / "nested" / "out"
    gl.write_records(
        {"capteurs": []},
        "S",
        SimpleNamespace(out=str(out), inbox=None, format="all"),
    )
    assert out.is_dir()
    assert list(out.iterdir()) == []
