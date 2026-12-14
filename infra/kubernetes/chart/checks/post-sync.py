"""Run inside the restricted PostSync Job using the standard application image."""

import json
import os
import subprocess
from pathlib import Path
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


def read(host: str, port: int, path: str) -> bytes:
    release = os.environ["RELEASE_NAME"]
    with urlopen(f"http://{release}-{host}:{port}{path}", timeout=3) as response:
        return response.read()


def check_monitoring() -> None:
    deadline = monotonic() + 65
    expression = 'up{job="idea-finder"}'
    if os.environ.get("VERIFY_KAFKA") == "true":
        expression += ' and on() (idea_finder_kafka_ready{job="idea-finder-kafka"} == 1)'
    if os.environ.get("VERIFY_KEDA") == "true":
        expression += ' and on() (up{job="idea-finder-keda"} == 1)'
    query = urlencode({"query": expression})
    while monotonic() < deadline:
        try:
            signal = json.loads(read("prometheus", 9090, f"/api/v1/query?{query}"))
            if any(sample["value"][1] == "1" for sample in signal["data"]["result"]):
                break
        except (URLError, ValueError, KeyError):
            pass
        sleep(2)
    else:
        raise RuntimeError("Prometheus never observed the expected application and worker scrapes")
    assert json.loads(read("grafana", 3000, "/api/health"))["database"] == "ok"
    try:
        read("grafana", 3000, "/api/dashboards/uid/idea-finder")
    except HTTPError as error:
        assert error.code == 401
    else:
        raise RuntimeError("Grafana unexpectedly allowed an unauthenticated dashboard read")


def main() -> None:
    assert not Path("/var/run/secrets/kubernetes.io/serviceaccount/token").exists()
    assert json.loads(read("app", 8000, "/healthz"))["status"] == "ok"
    assert json.loads(read("app", 8000, "/readyz"))["status"] == "ok"
    assert b"Idea" in read("app", 8000, "/?lang=en")
    metrics = read("app", 8000, "/metrics")
    assert b"idea_finder_http_requests_total" in metrics
    if os.environ.get("VERIFY_POSTGRESQL") == "true":
        assert b"idea_finder_postgresql_pool_limit" in metrics
        assert b"idea_finder_data_quality_readable 1.0" in metrics
    if os.environ.get("VERIFY_KAFKA") == "true":
        assert json.loads(read("kafka-worker", 8081, "/readyz"))["status"] == "ok"
        assert b"idea_finder_kafka_ready 1.0" in read("kafka-worker", 8081, "/metrics")
    if os.environ["VERIFY_OLLAMA"] == "true":
        assert isinstance(json.loads(read("ollama", 11434, "/api/tags"))["models"], list)
    if os.environ["VERIFY_MONITORING"] == "true":
        check_monitoring()
    command = ["idea-finder", "--db", "/tmp/synthetic.sqlite3"]
    subprocess.run([*command, "ingest", "--provider", "demo"], check=True, timeout=10)
    rows = json.loads(subprocess.check_output([*command, "export"], timeout=10))
    assert len(rows) == 3
    print("PostSync passed: readiness, dashboard, metrics and synthetic SQLite round-trip")


if __name__ == "__main__":
    main()
