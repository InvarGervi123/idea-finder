"""Exercise the real Compose log pipeline via Grafana's Loki proxy."""

import argparse
import base64
import json
import os
import socket
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


def get(url: str, headers: dict[str, str] | None = None) -> Any:
    with urlopen(Request(url, headers=headers or {}), timeout=3) as response:
        if "json" in response.headers.get("Content-Type", ""):
            return json.load(response)
        return response.read()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("app")
    parser.add_argument("grafana")
    parser.add_argument("jaeger")
    parser.add_argument("--recovered", action="store_true")
    args = parser.parse_args()
    trace_id = uuid4().hex
    marker = f"synthetic-private-{trace_id[:12]}"
    auth = Path(os.environ["GRAFANA_PASSWORD_FILE"]).read_text().strip()
    basic = base64.b64encode(f"admin:{auth}".encode()).decode()
    headers = {"Authorization": f"Basic {basic}"}
    get(
        f"{args.app}/?{urlencode({'private': marker})}",
        {"traceparent": f"00-{trace_id}-abcdef0123456789-01", "Authorization": f"Bearer {marker}"},
    )
    with socket.socket(type=socket.SOCK_DGRAM) as sender:
        for service, message in (
            ("postgresql", f"2026-01-01 12:00:01 UTC [23] ERROR: password={marker}"),
            ("app", f"broken-json Authorization: Bearer {marker}"),
            (
                "app",
                json.dumps(
                    {
                        "message": "http_request",
                        "method": marker,
                        "route": f"/{marker}",
                        "duration_ms": marker,
                        "status": marker,
                        "trace_id": marker,
                    }
                ),
            ),
            ("unapproved", marker),
        ):
            frame = f"<14>1 - localhost {service} - - - {message}"
            sender.sendto(frame.encode(), ("127.0.0.1", int(os.environ["IDEA_SYSLOG_PORT"])))

    endpoint = f"{args.grafana}/api/datasources/proxy/uid/loki/loki/api/v1/query_range"
    query = urlencode({"query": '{service_name=~".+"}', "limit": 500})

    deadline = time.monotonic() + 25
    while True:
        try:
            streams = get(f"{endpoint}?{query}", headers)["data"]["result"]
            traces = get(f"{args.jaeger}/api/traces/{trace_id}")["data"]
        except OSError:
            streams, traces = [], []
        entries = [
            (stream["stream"], json.loads(line))
            for stream in streams
            for _, line in stream["values"]
        ]
        matching = [entry for _, entry in entries if entry.get("trace_id") == trace_id]
        infra = (
            {"service_name": "postgresql"},
            {"event": "service_log", "level": "error"},
        )
        malformed = (
            {"service_name": "app"},
            {"event": "service_log", "level": "unknown"},
        )
        stripped = (
            {"service_name": "app"},
            {"event": "http_request", "level": "unknown"},
        )
        if (
            matching
            and traces
            and infra in entries
            and malformed in entries
            and stripped in entries
        ):
            break
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"Incomplete logging pipeline: request={bool(matching)}, "
                f"trace={bool(traces)}, infrastructure={infra in entries}, "
                f"malformed={malformed in entries}, stripped={stripped in entries}"
            )
        time.sleep(0.5)

    assert marker not in json.dumps(entries)
    assert all(set(labels) == {"service_name"} for labels, _ in entries)
    assert all(labels["service_name"] != "unapproved" for labels, _ in entries)
    assert matching[0]["event"] == "http_request"
    assert matching[0]["status"] == 200
    assert matching[0]["route"] == "/"
    assert matching[0]["method"] == "GET"
    assert traces[0]["traceID"] == trace_id
    dashboard = get(f"{args.grafana}/api/dashboards/uid/idea-finder-logs", headers)
    assert dashboard["dashboard"]["panels"][0]["datasource"]["uid"] == "loki"
    datasource = get(f"{args.grafana}/api/datasources/uid/loki", headers)
    link = datasource["jsonData"]["derivedFields"][0]
    assert link["datasourceUid"] == "jaeger" and link["url"] == "${__value.raw}"
    if args.recovered:
        print("Logging recovered after both services stopped. The application stayed ready.")
    else:
        print("Loki queries, Grafana provisioning, Jaeger trace IDs and privacy filtering passed.")


if __name__ == "__main__":
    main()
