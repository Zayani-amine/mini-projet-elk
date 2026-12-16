"""Inject test critical alerts straight into Elasticsearch.

Useful to exercise the live notifications (WebSocket + polling) and the
"Alertes critiques en direct" feed without touching production data.

Examples
--------
    python scripts/send_test_alert.py
    python scripts/send_test_alert.py --count 3 --zone Z7 --message "Test capteur"
    python scripts/send_test_alert.py --count 100 --zone Z3 --spacing 0
    python scripts/send_test_alert.py --base-url http://localhost:9200 --index sb-logs-alertes-prototype

With --spacing 0 (or --now) every document gets the current timestamp with a
unique millisecond offset, so all of them are "new" for the live WebSocket feed.

The script reads ELASTIC_USERNAME / ELASTIC_PASSWORD from the environment,
falling back to the repository .env file. It never prints the credentials.
"""

import argparse
import base64
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone


def read_dotenv(path):
    values = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def resolve_config():
    root = pathlib.Path(__file__).resolve().parent.parent
    dotenv = read_dotenv(root / ".env")
    username = os.environ.get("ELASTIC_USERNAME") or dotenv.get("ELASTIC_USERNAME", "elastic")
    password = os.environ.get("ELASTIC_PASSWORD") or dotenv.get("ELASTIC_PASSWORD", "")
    base_url = (
        os.environ.get("ELASTICSEARCH_URL")
        or os.environ.get("ELASTICSEARCH_HOST")
        or "http://localhost:9200"
    )
    return username, password, base_url.rstrip("/")


def request(method, url, username, password, payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    token = base64.b64encode(("%s:%s" % (username, password)).encode("utf-8")).decode("ascii")
    headers["Authorization"] = "Basic " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", "replace")
        raise SystemExit("HTTP %s on %s: %s" % (error.code, url, detail))
    except urllib.error.URLError as error:
        raise SystemExit("Cannot reach %s: %s" % (url, error.reason))


def main():
    parser = argparse.ArgumentParser(description="Inject test critical alerts into Elasticsearch.")
    parser.add_argument("--index", default="sb-logs-alertes-prototype", help="target index")
    parser.add_argument("--count", type=int, default=1, help="number of alerts to inject")
    parser.add_argument("--zone", default="Z1", help="zone value")
    parser.add_argument("--sensor", default="", help="sensor id (default derived from zone)")
    parser.add_argument("--severity", default="critical", help="severity value")
    parser.add_argument("--message", default="Test alerte critique", help="alert message")
    parser.add_argument("--rule", default="test-prototype", help="rule name")
    parser.add_argument("--spacing", type=int, default=10, help="seconds between alert timestamps (0 = all now)")
    parser.add_argument("--now", action="store_true", help="alias for --spacing 0 (current-time alerts)")
    parser.add_argument("--base-url", default="", help="Elasticsearch URL (default from env)")
    parser.add_argument("--no-refresh", action="store_true", help="skip index refresh")
    args = parser.parse_args()

    username, password, base_url = resolve_config()
    if args.base_url:
        base_url = args.base_url.rstrip("/")
    if not password:
        raise SystemExit("ELASTIC_PASSWORD is not set (environment or .env).")

    now = datetime.now(timezone.utc)
    stamp = int(now.timestamp())
    spacing = 0 if args.now else args.spacing
    if spacing < 0:
        raise SystemExit("--spacing must be zero or positive")
    sensor = args.sensor or ("sensor-%s-01" % args.zone.lower())
    created = []
    for index in range(args.count):
        moment = now - timedelta(seconds=spacing * (args.count - index - 1))
        if spacing == 0:
            offset_ms = int(moment.timestamp() * 1000) + index
            stamp_ms = datetime.fromtimestamp(offset_ms / 1000, tz=timezone.utc)
            timestamp = stamp_ms.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (offset_ms % 1000)
        else:
            timestamp = moment.strftime("%Y-%m-%dT%H:%M:%SZ")
        document = {
            "@timestamp": timestamp,
            "log_type": "alertes",
            "severity": args.severity,
            "zone": args.zone,
            "sensor_id": sensor,
            "message": args.message,
            "rule": args.rule,
            "alert_id": "test-%d-%d" % (stamp, index + 1),
        }
        result = request("POST", "%s/%s/_doc" % (base_url, args.index), username, password, document)
        created.append(result.get("_id", "?"))
        print("indexed %s zone=%s ts=%s" % (result.get("_id", "?"), args.zone, document["@timestamp"]))

    if not args.no_refresh:
        request("POST", "%s/%s/_refresh" % (base_url, args.index), username, password)
        print("refreshed %s" % args.index)
    print("done created=%d index=%s" % (len(created), args.index))


if __name__ == "__main__":
    main()
