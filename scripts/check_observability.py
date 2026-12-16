import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
MONITORING = ROOT / "monitoring"
PROMETHEUS = MONITORING / "prometheus"
ALERTMANAGER = MONITORING / "alertmanager"
GRAFANA = MONITORING / "grafana"


def fail(message):
    raise SystemExit(message)


def load_yaml(path):
    if not path.is_file():
        fail("Missing YAML file: %s" % path.relative_to(ROOT))
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        fail("Invalid YAML in %s: %s" % (path.relative_to(ROOT), error))


def check_prometheus():
    config = load_yaml(PROMETHEUS / "prometheus.yml")
    scrapes = {job.get("job_name"): job for job in config.get("scrape_configs", [])}
    if "webapp" not in scrapes or "prometheus" not in scrapes:
        fail("Prometheus must scrape webapp and itself")
    webapp_job = scrapes["webapp"]
    if webapp_job.get("metrics_path") != "/metrics":
        fail("Prometheus webapp job must use /metrics")
    targets = [
        target
        for static in webapp_job.get("static_configs", [])
        for target in static.get("targets", [])
    ]
    if targets != ["webapp:5000"]:
        fail("Prometheus webapp target must be webapp:5000: %s" % targets)
    if "/etc/prometheus/alerts.yml" not in config.get("rule_files", []):
        fail("Prometheus must load /etc/prometheus/alerts.yml")
    managers = [
        target
        for manager in (config.get("alerting", {}) or {}).get("alertmanagers", [])
        for static in manager.get("static_configs", [])
        for target in static.get("targets", [])
    ]
    if managers != ["alertmanager:9093"]:
        fail("Prometheus must notify alertmanager:9093: %s" % managers)


def check_alerts():
    config = load_yaml(PROMETHEUS / "alerts.yml")
    groups = config.get("groups", [])
    if len(groups) != 1 or groups[0].get("name") != "elk-sprint5":
        fail("Prometheus alert rules must define the elk-sprint5 group")
    rules = {rule.get("alert"): rule for rule in groups[0].get("rules", [])}
    expected = {
        "TemperatureCritique": ("elk_temperature_max_celsius", "> 30", "ELK-48", "critical"),
        "Co2Critique": ("elk_co2_max_ppm", "> 1200", "ELK-48", "critical"),
        "SurconsommationEnergie": ("elk_energy_overconsumption", "> 0", "ELK-48", "warning"),
        "DependanceIndisponible": ("elk_dependency_up == 0", None, "ELK-47", "critical"),
        "MetriquesPerimees": ("elk_metrics_last_refresh_timestamp_seconds", None, "ELK-47", "warning"),
    }
    for name, (expression, threshold, ticket, severity) in expected.items():
        rule = rules.get(name)
        if not rule:
            fail("Missing Prometheus alert rule: %s" % name)
        expr = str(rule.get("expr", ""))
        if expression not in expr or (threshold and threshold not in expr):
            fail("Alert rule %s has an unexpected expression: %s" % (name, expr))
        labels = rule.get("labels", {})
        if labels.get("ticket") != ticket or labels.get("severity") != severity:
            fail("Alert rule %s has unexpected labels: %s" % (name, labels))
        if not rule.get("annotations", {}).get("summary"):
            fail("Alert rule %s is missing a summary" % name)
        if not rule.get("for"):
            fail("Alert rule %s is missing a for duration" % name)


def check_alertmanager():
    config = load_yaml(ALERTMANAGER / "alertmanager.yml")
    receivers = {receiver.get("name"): receiver for receiver in config.get("receivers", [])}
    route = config.get("route", {})
    if route.get("receiver") != "noop" or "noop" not in receivers:
        fail("Alertmanager must route to the noop receiver")
    if "alertname" not in route.get("group_by", []):
        fail("Alertmanager must group alerts by alertname")


def check_provisioning():
    datasources = load_yaml(GRAFANA / "provisioning" / "datasources" / "prometheus.yml")
    items = datasources.get("datasources", [])
    if len(items) != 1:
        fail("Grafana must provision exactly one datasource")
    datasource = items[0]
    if datasource.get("uid") != "prometheus" or datasource.get("type") != "prometheus":
        fail("Grafana datasource must be Prometheus with uid prometheus")
    if datasource.get("url") != "http://prometheus:9090" or not datasource.get("isDefault"):
        fail("Grafana datasource URL/default is incorrect")
    providers = load_yaml(GRAFANA / "provisioning" / "dashboards" / "dashboards.yml")
    provider_items = providers.get("providers", [])
    if len(provider_items) != 1:
        fail("Grafana must provision dashboards from one provider")
    options = provider_items[0].get("options", {})
    if options.get("path") != "/var/lib/grafana/dashboards":
        fail("Grafana dashboard provider path is incorrect")


def check_dashboards():
    files = sorted((GRAFANA / "dashboards").glob("*.json"))
    if len(files) != 3:
        fail("Grafana must contain exactly 3 dashboard JSON files: %s" % [f.name for f in files])
    expected_uids = {"elk-api-health", "elk-smart-building", "elk-alerting"}
    uids = set()
    expressions = []
    for path in files:
        try:
            dashboard = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            fail("Invalid dashboard JSON %s: %s" % (path.name, error))
        uid = dashboard.get("uid")
        if uid not in expected_uids or uid in uids:
            fail("Unexpected or duplicate dashboard uid in %s: %s" % (path.name, uid))
        uids.add(uid)
        if not dashboard.get("title"):
            fail("Dashboard %s is missing a title" % path.name)
        panels = dashboard.get("panels", [])
        if len(panels) < 6:
            fail("Dashboard %s must contain at least 6 panels" % path.name)
        for panel in panels:
            datasource = panel.get("datasource", {})
            if datasource.get("uid") != "prometheus" or datasource.get("type") != "prometheus":
                fail("Dashboard %s panel %s must use the prometheus datasource" % (path.name, panel.get("title")))
            for target in panel.get("targets", []):
                expr = str(target.get("expr", "")).strip()
                if not expr:
                    fail("Dashboard %s panel %s has an empty expression" % (path.name, panel.get("title")))
                expressions.append(expr)
    if uids != expected_uids:
        fail("Missing Grafana dashboards: %s" % sorted(expected_uids - uids))
    joined = "\n".join(expressions)
    required_markers = (
        "elk_http_requests_total",
        "elk_http_request_duration_seconds_bucket",
        "elk_dependency_up",
        "elk_temperature_max_celsius",
        "elk_co2_max_ppm",
        "elk_energy_overconsumption",
        "elk_energy_max_kwh",
        "elk_critical_alerts_window",
        "elk_metrics_last_refresh_timestamp_seconds",
        "ALERTS",
    )
    for marker in required_markers:
        if marker not in joined:
            fail("Grafana dashboards are missing a panel expression for %s" % marker)


def main():
    check_prometheus()
    check_alerts()
    check_alertmanager()
    check_provisioning()
    check_dashboards()
    print("OBSERVABILITY_CONFIG_OK dashboards=3 alerts=5")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as error:
        sys.exit("OBSERVABILITY_CONFIG_FAILED: %s" % error)
