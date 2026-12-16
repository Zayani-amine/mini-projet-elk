#!/usr/bin/env python3
import json
import os
import urllib.request
import base64
from pathlib import Path

ES_URL = os.environ.get("ES_URL", "http://localhost:9200").rstrip("/")
ES_USER = os.environ.get("ELASTIC_USERNAME", "elastic")
ES_PASSWORD = os.environ.get("ELASTIC_PASSWORD")
INDEX = "sb-logs-log_type-2026.11"
DUMP = Path(__file__).resolve().parents[1] / "docs" / "sb-logs-log_type-2026.11-dump.json"

if not ES_PASSWORD:
    raise SystemExit("ELASTIC_PASSWORD is required")

auth = base64.b64encode(f"{ES_USER}:{ES_PASSWORD}".encode()).decode()
headers = {"Authorization": "Basic " + auth, "Content-Type": "application/json"}

def req(method, path, body=None, ok=(200,)):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(ES_URL + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read().decode()
            return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        if e.code in ok:
            return e.code, raw
        raise SystemExit(f"{method} {path} -> {e.code}: {raw[:500]}")

status, raw = req("GET", f"/{INDEX}", ok=(200,404))
if status == 404:
    print("INDEX_ABSENT")
    raise SystemExit(0)

mapping = json.loads(raw)[INDEX]["mappings"]["properties"]
is_bad = mapping.get("unit", {}).get("type") == "text" and mapping.get("quantity", {}).get("type") == "text"
if not is_bad:
    print("INDEX_OK")
    raise SystemExit(0)

status, raw = req("GET", f"/{INDEX}/_search?size=100")
dump = json.loads(raw)
DUMP.write_text(json.dumps(dump, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
req("DELETE", f"/{INDEX}", ok=(200,))
print("INDEX_DELETED")
