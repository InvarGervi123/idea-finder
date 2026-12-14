"""Expose LocalStack's service status on the private Compose network."""

import json
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer

SERVICES = ("s3", "sqs", "iam", "sts")


def service_status() -> dict[str, str]:
    connection = HTTPConnection("localstack", 4566, timeout=2)
    try:
        connection.request("GET", "/_localstack/health")
        response = connection.getresponse()
        if response.status == 200:
            return json.loads(response.read())["services"]
    except (OSError, HTTPException, ValueError, KeyError):
        pass
    finally:
        connection.close()
    return {}


class MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/metrics":
            self.send_error(404)
            return
        status = service_status()
        lines = [
            "# HELP idea_localstack_service_ready Whether LocalStack can serve a service.",
            "# TYPE idea_localstack_service_ready gauge",
        ]
        for service in SERVICES:
            ready = int(status.get(service) in ("available", "running"))
            lines.append(f'idea_localstack_service_ready{{service="{service}"}} {ready}')
        body = ("\n".join(lines) + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


if __name__ == "__main__":
    with HTTPServer(("0.0.0.0", 9100), MetricsHandler) as server:
        server.serve_forever()
