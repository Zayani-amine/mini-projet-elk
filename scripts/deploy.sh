#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

require_command() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "Missing required command: $1" >&2
    exit 1
  }
}

require_command docker
require_command python3
require_command curl

if ! docker compose version >/dev/null 2>&1; then
  echo "Docker Compose v2 (docker compose) is required." >&2
  exit 1
fi

if [ ! -f .env ]; then
  cp .env.example .env
  python3 - <<'PY'
from pathlib import Path
import secrets

path = Path(".env")
lines = path.read_text(encoding="utf-8").splitlines()

values = {}
for line in lines:
    if "=" in line and not line.lstrip().startswith("#"):
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()

mongo_user = values.get("MONGO_INITDB_ROOT_USERNAME", "admin")
replacements = {
    "ELASTIC_PASSWORD": secrets.token_hex(16),
    "KIBANA_SYSTEM_PASSWORD": secrets.token_hex(16),
    "MONGO_INITDB_ROOT_PASSWORD": secrets.token_hex(16),
    "KIBANA_ENCRYPTION_KEY": secrets.token_hex(32),
    "GRAFANA_ADMIN_PASSWORD": secrets.token_hex(16),
}
mongo_password = replacements["MONGO_INITDB_ROOT_PASSWORD"]
replacements["MONGODB_URI"] = (
    "mongodb://%s:%s@mongodb:27017/?authSource=admin" % (mongo_user, mongo_password)
)

updated = []
for line in lines:
    key = None
    if "=" in line and not line.lstrip().startswith("#"):
        key = line.split("=", 1)[0].strip()
    if key in replacements:
        updated.append("%s=%s" % (key, replacements[key]))
    else:
        updated.append(line)

path.write_text("\n".join(updated) + "\n", encoding="utf-8")
print("Generated .env with fresh secrets.")
PY
fi

if [ "${DEPLOY_DRY_RUN:-0}" = "1" ]; then
  docker compose config --quiet
  echo "DRY_RUN_OK: .env ready and docker-compose.yml is valid."
  exit 0
fi

docker compose up -d --build

expected="elasticsearch kibana logstash mongodb redis webapp"
ready=0

for _ in $(seq 1 90); do
  ready="$(docker compose ps --format json | python3 -c '
import json
import sys

raw = sys.stdin.read().strip()
if not raw:
    print(0)
    raise SystemExit(0)

if raw.startswith("["):
    items = json.loads(raw)
else:
    items = [json.loads(line) for line in raw.splitlines() if line.strip()]

expected = {"elasticsearch", "kibana", "logstash", "mongodb", "redis", "webapp"}
found = {}
for item in items:
    name = item.get("Service") or item.get("Name") or ""
    if name in expected:
        found[name] = item

def is_healthy(item):
    health = str(item.get("Health") or "")
    status = str(item.get("Status") or "")
    return health == "healthy" or "(healthy)" in status

print(1 if expected.issubset(found) and all(is_healthy(v) for v in found.values()) else 0)
')"

  if [ "$ready" = "1" ]; then
    break
  fi
  sleep 2
done

docker compose ps

if [ "$ready" != "1" ]; then
  echo "ERROR: all six services did not become healthy in time." >&2
  exit 1
fi

set -a
. ./.env
set +a

ES_URL="${ES_URL:-http://localhost:9200}"
KIBANA_URL="${KIBANA_URL:-http://localhost:5601}"
export ES_URL KIBANA_URL
python3 scripts/repair_sb_logs_log_type_index.py
bash elasticsearch/load_templates.sh
bash kibana/setup_data_view.sh
bash kibana/import_dashboard.sh

if docker compose ps --services --filter status=running | grep -qx proxy; then
  docker compose --profile proxy restart proxy
  for _ in $(seq 1 15); do
    if curl -fsS http://localhost:8088/health >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
fi

if [ "${DEPLOY_OBSERVABILITY:-0}" = "1" ]; then
  echo "Starting observability profile (Prometheus, Alertmanager, Grafana)..."
  docker compose --profile observability up -d
  for _ in $(seq 1 30); do
    healthy_count="$((docker compose --profile observability ps --format json || true) | grep -o '"Health":"healthy"' | wc -l)"
    if [ "$healthy_count" -ge 3 ]; then
      break
    fi
    sleep 2
  done
  docker compose --profile observability ps
  echo "Prometheus:   http://localhost:${PROMETHEUS_PORT:-9090}"
  echo "Alertmanager: http://localhost:${ALERTMANAGER_PORT:-9093}"
  echo "Grafana:      http://localhost:${GRAFANA_PORT:-3000}"
fi

webapp_port="${WEBAPP_PORT:-5000}"
ready=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${webapp_port}/health/ready" >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done

if [ "$ready" != "1" ]; then
  echo "ERROR: webapp /health/ready did not return 200 in time." >&2
  exit 1
fi

echo
echo "Stack deployed."
echo "Kibana: http://localhost:5601"
echo "Flask:  http://localhost:${webapp_port}/health"
