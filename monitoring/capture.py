"""Collect evidence on the dedicated Linux VM. Run from the Compose directory."""
from argparse import ArgumentParser
import base64
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import subprocess
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request


PROMETHEUS = "http://127.0.0.1:9090"
GRAFANA = "http://127.0.0.1:3000"
TARGETS_UP = {"prometheus": 1, "node": 1, "cadvisor": 1}
OUT = Path("evidence")
HTTP = build_opener(ProxyHandler({}))
LOAD = """
import time
buf = bytearray(64 * 1024 * 1024)
for i in range(0, len(buf), 4096):
    buf[i] = 1
deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    pass
"""


def save(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def log(name, value):
    (OUT / name).write_text(value, encoding="utf-8")


def get(url, headers=None, posted=None, decode=True):
    payload = None if posted is None else json.dumps(posted).encode()
    request = Request(url, data=payload, headers=headers or {})
    with HTTP.open(request, timeout=12) as response:
        contents = response.read()
    return json.loads(contents) if decode else contents.decode()


def until(operation, description, timeout=150):
    deadline = time.monotonic() + timeout
    latest = "no response"
    while time.monotonic() < deadline:
        try:
            result = operation()
            if result:
                return result
            latest = "condition still unmet"
        except (URLError, TimeoutError) as error:
            latest = str(error)
        time.sleep(3)
    raise SystemExit(f"{description}: {latest}")


def cmd(*args, capture=True):
    return subprocess.run(args, text=True, capture_output=capture, check=True).stdout


def compose(*args, capture=True):
    return cmd("sudo", "docker", "compose", *args, capture=capture)


def prom(expression, interval=None):
    params = {"query": expression}
    endpoint = "query"
    if interval:
        endpoint = "query_range"
        params.update(start=interval[0], end=interval[1], step=15)
    response = get(f"{PROMETHEUS}/api/v1/{endpoint}?{urlencode(params)}")
    if response["status"] != "success":
        raise RuntimeError(response)
    return response["data"]["result"]


def up():
    return {entry["metric"]["job"]: int(entry["value"][1]) for entry in prom("up")}


def target_snapshot(phase, expected):
    until(lambda: up() == expected, f"Targets for {phase}")
    response = get(f"{PROMETHEUS}/api/v1/targets")["data"]["activeTargets"]
    actual = {target["labels"]["job"]: int(target["health"] == "up") for target in response}
    assert actual == expected, (actual, expected)
    save(f"{phase}.targets.json", response)
    save(f"{phase}.up.json", up())
    return response


def grafana_api():
    match = re.search(r"^GRAFANA_ADMIN_PASSWORD=(.+)$", Path(".env").read_text(), re.M)
    if not match:
        raise SystemExit("Set GRAFANA_ADMIN_PASSWORD in the local .env")
    encoded = base64.b64encode(f"admin:{match[1].strip()}".encode()).decode()
    return {"Authorization": f"Basic {encoded}", "Content-Type": "application/json"}


def query_snapshot(phase, queries):
    result = {title: prom(expression) for title, expression in queries.items()}
    save(f"{phase}.queries.json", result)
    selected = {}
    for title, rows in result.items():
        if title.startswith("Container "):
            rows = [row for row in rows if row["metric"].get("name") == "monitoring-demo"]
        if title == "Targets up":
            continue
        if not rows:
            raise SystemExit(f"No {title} sample in phase {phase}")
        value = float(rows[0]["value"][1])
        if not math.isfinite(value):
            raise SystemExit(f"Nonfinite {title} in phase {phase}")
        selected[title] = value
    return selected


def verify_exporters():
    node = get("http://127.0.0.1:9100/metrics", decode=False)
    log("node-metrics.txt", "\n".join(line for line in node.splitlines()
                                     if line.startswith(("node_memory_MemAvailable_bytes ", "node_memory_MemTotal_bytes "))) + "\n")
    lines = get("http://127.0.0.1:18080/metrics", decode=False).splitlines()
    cadvisor = [
        line for line in lines if line.startswith(("container_memory_working_set_bytes{", "container_cpu_usage_seconds_total{"))
        and 'name="monitoring-demo"' in line
    ]
    log("cadvisor-metrics.txt", "\n".join(cadvisor) + "\n")
    return cadvisor


def experiments(dashboard, queries, auth):
    print("Checking listeners and readiness", flush=True)
    until(lambda: "Ready" in get(f"{PROMETHEUS}/-/ready", decode=False), "Prometheus readiness")
    until(lambda: get(f"{GRAFANA}/api/health").get("database") == "ok", "Grafana readiness")
    target_snapshot("before", TARGETS_UP)
    log("compose-ps.txt", compose("ps"))
    listeners = [
        line for line in cmd("sudo", "ss", "-tlnp").splitlines()
        if re.search(r":(?:3000|9090|9100|18080)\b", line)
    ]
    log("listeners.txt", "\n".join(listeners) + "\n")
    actual = sorted(line.split()[3] for line in listeners)
    expected = sorted(f"127.0.0.1:{port}" for port in (3000, 9090, 9100, 18080))
    if actual != expected:
        raise SystemExit(f"Check listener bindings against evidence/listeners.txt: {actual}")
    get(f"{GRAFANA}/api/dashboards/db", auth, {"dashboard": dashboard, "overwrite": True})
    stored = get(f"{GRAFANA}/api/dashboards/uid/{dashboard['uid']}", auth)["dashboard"]
    assert len(stored["panels"]) == 5
    save("dashboard-export.json", stored)
    source = get(f"{GRAFANA}/api/datasources/uid/prometheus-lab", auth)
    save("grafana-source.json", {key: source[key] for key in ("name", "uid", "url", "type", "isDefault")})
    proxy = get(f"{GRAFANA}/api/datasources/proxy/uid/prometheus-lab/api/v1/query?query=up", auth)
    save("grafana-proxy-up.json", proxy)

    until(verify_exporters, "cAdvisor Docker labels")
    print("60 seconds baseline, then 120 seconds of bounded load", flush=True)
    baseline_start = int(time.time())
    time.sleep(65)
    before = query_snapshot("before", queries)
    started_at = time.monotonic()
    compose("exec", "-T", "-d", "demo", "python", "-c", LOAD)
    time.sleep(75)
    during = query_snapshot("during", queries)
    log("docker-stats.txt", cmd("sudo", "docker", "stats", "--no-stream", "monitoring-demo"))
    time.sleep(max(0, 185 - (time.monotonic() - started_at)))
    after = query_snapshot("after", queries)
    load_end = int(time.time())
    load_range = {title: prom(expression, (baseline_start, load_end)) for title, expression in queries.items()}
    save("load.query-range.json", load_range)
    save("phases.json", {"baseline_start_epoch": baseline_start, "load_end_epoch": load_end,
                         "before": before, "during": during, "after": after,
                         "timezone": "UTC", "timestamp": datetime.now(timezone.utc).isoformat()})

    print("Node Exporter outage and recovery", flush=True)
    incident_start = int(time.time()) - 45
    compose("stop", "node-exporter")
    try:
        log("compose-node-stopped.txt", compose("ps", "-a"))
        down = target_snapshot("node-down", dict(TARGETS_UP, node=0))
        node_target = next(target for target in down if target["labels"]["job"] == "node")
        log("node-target-error.txt", node_target["lastError"] + "\n")
        time.sleep(20)
    finally:
        compose("start", "node-exporter", capture=False)
    target_snapshot("recovered", TARGETS_UP)
    time.sleep(20)
    incident_end = int(time.time())
    save("incident.query-range.json", prom("up", (incident_start, incident_end)))
    save("incident-window.json", {"start_epoch": incident_start, "end_epoch": incident_end})
    print(f"Evidence captured in {OUT}", flush=True)


def persistence(dashboard, auth):
    phases = json.loads((OUT / "phases.json").read_text(encoding="utf-8"))
    interval = phases["baseline_start_epoch"], phases["load_end_epoch"]
    before_metrics = prom("up", interval)
    before_dash = get(f"{GRAFANA}/api/dashboards/uid/{dashboard['uid']}", auth)["dashboard"]
    before_containers = compose("ps", "-q").split()
    print("Recreating only the PR14 Compose project, retaining its named volumes", flush=True)
    compose("down", capture=False)
    compose("up", "-d", capture=False)
    target_snapshot("after-recreate", TARGETS_UP)
    until(lambda: get(f"{GRAFANA}/api/health").get("database") == "ok", "Grafana readiness")
    after_dash = get(f"{GRAFANA}/api/dashboards/uid/{dashboard['uid']}", auth)["dashboard"]
    after_metrics = prom("up", interval)
    after_containers = compose("ps", "-q").split()
    result = {
        "distinct_containers": len(before_containers) == len(after_containers) == 5
        and not set(before_containers).intersection(after_containers),
        "historical_samples_match": bool(before_metrics) and before_metrics == after_metrics,
        "dashboard_matches": before_dash == after_dash and len(after_dash["panels"]) == 5,
        "saved_dashboard_uid": after_dash["uid"],
        "volumes": cmd("sudo", "docker", "volume", "ls", "--filter",
                       "label=com.docker.compose.project=devops-monitoring", "--format", "{{.Name}}").split(),
    }
    save("volume-persistence.json", result)
    assert all(result[field] for field in ("distinct_containers", "historical_samples_match", "dashboard_matches")), result
    print(f"Both volumes verified. Evidence in {OUT}", flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("experiments", "persistence"))
    options = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    dashboard = json.loads(Path("dashboard.json").read_text(encoding="utf-8"))
    queries = {panel["title"]: panel["targets"][0]["expr"] for panel in dashboard["panels"]}
    auth = grafana_api()
    if options.mode == "experiments":
        experiments(dashboard, queries, auth)
    else:
        persistence(dashboard, auth)


if __name__ == "__main__":
    main()
