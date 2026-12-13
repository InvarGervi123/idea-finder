"""Run a bounded collection and model fixture inside the deployed app container."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
from opentelemetry.trace import SpanKind, get_current_span
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from idea_finder.analyzer import OllamaAnalyzer
from idea_finder.collection import collect
from idea_finder.pipeline import ingest
from idea_finder.scrapers import tel_aviv
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.sample import SampleSource
from idea_finder.storage import Store
from idea_finder.tracing import http_status, span

MARKER = "private-tracing-smoke-marker"


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, code, body):
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        assert self.headers.get("traceparent") is None
        self.reply(429, MARKER.encode())

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        parent = TraceContextTextMapPropagator().extract(
            {"traceparent": self.headers["traceparent"]}
        )
        code = 503 if self.path.startswith("/fail/") else 200
        with span("fixture.inference", kind=SpanKind.SERVER, parent=parent) as current:
            http_status(current, code)
            payload = {
                "done": True,
                "done_reason": "stop",
                "message": {"content": json.dumps({"insight": None})},
            }
            self.reply(code, (json.dumps(payload) if code == 200 else MARKER).encode())


def main():
    traces = {}
    with (
        ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server,
        TemporaryDirectory() as tmp,
        httpx.Client(timeout=3) as http,
    ):
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            root = f"http://127.0.0.1:{server.server_port}"
            store = Store(Path(tmp) / f"{MARKER}.sqlite3")
            tel_aviv.URL = f"{root}/collection?private={MARKER}"
            with span("smoke.collection"):
                traces["collection"] = f"{get_current_span().get_span_context().trace_id:032x}"
                assert not collect(store, [tel_aviv.TelAviv106(PublicHTTP(http, interval=0))])
            for scenario in ("ok", "fail"):
                with span(f"smoke.{scenario}"):
                    traces[scenario] = f"{get_current_span().get_span_context().trace_id:032x}"
                    analyzer = OllamaAnalyzer(http, f"{root}/{scenario}", f"{MARKER}-{scenario}")
                    try:
                        result = ingest(SampleSource(), analyzer, store, 1)
                    except httpx.HTTPStatusError as error:
                        assert scenario == "fail" and error.response.status_code == 503
                    else:
                        assert scenario == "ok" and result["irrelevant"] == 1
        finally:
            server.shutdown()
            worker.join()
    print(json.dumps(traces))


if __name__ == "__main__":
    main()
