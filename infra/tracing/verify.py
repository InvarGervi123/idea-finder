"""Check real Jaeger API data by exact trace ID."""

import argparse
import json
from base64 import b64decode
from pathlib import Path
from secrets import token_hex
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import Request, urlopen

MARKER = "private-tracing-smoke-marker"


def request_app(url):
    trace_id, parent_id = token_hex(16), token_hex(8)
    request = Request(
        f"{url}/?q={MARKER}",
        headers={
            "traceparent": f"00-{trace_id}-{parent_id}-01",
            "tracestate": f"private={MARKER}",
            "baggage": f"private={MARKER}",
            "Authorization": f"Bearer {MARKER}",
        },
    )
    with urlopen(request, timeout=3) as response:
        assert response.status == 200
    return trace_id, parent_id


def query(jaeger, trace_id, required):
    deadline = monotonic() + 35
    while monotonic() < deadline:
        try:
            with urlopen(f"{jaeger}/api/v3/traces/{trace_id}", timeout=2) as response:
                groups = [
                    group
                    for line in response
                    for group in json.loads(line).get("result", {}).get("resourceSpans", [])
                ]
            assert MARKER not in json.dumps(groups)
            spans = [
                span for group in groups for scope in group["scopeSpans"] for span in scope["spans"]
            ]
            if set(required) <= {span["name"] for span in spans}:
                assert all(hex_id(span["traceId"], 32) == trace_id for span in spans)
                assert {
                    attr["value"]["stringValue"]
                    for group in groups
                    for attr in group["resource"]["attributes"]
                    if attr["key"] == "service.name"
                } == {"idea-finder"}
                return spans
        except URLError:
            pass
        sleep(0.5)
    raise RuntimeError(f"Trace {trace_id} missing expected spans {required}")


def hex_id(value, width):
    return value if len(value) == width else b64decode(value).hex()


def has_parent(span, span_id):
    return hex_id(span.get("parentSpanId", ""), 16) == hex_id(span_id, 16)


def status(span):
    return span.get("status", {}).get("code") in {2, "STATUS_CODE_ERROR"}


def check_dashboard(app, jaeger):
    trace_id, parent_id = request_app(app)
    spans = query(jaeger, trace_id, ["HTTP /", "sqlite.transaction"])
    root = next(span for span in spans if span["name"] == "HTTP /")
    children = [span for span in spans if span["name"] == "sqlite.transaction"]
    assert has_parent(root, parent_id)
    assert len(children) == 2 and all(has_parent(s, root["spanId"]) for s in children)
    assert not any(map(status, spans))
    print(f"Dashboard {trace_id}: remote parent -> HTTP / -> 2 SQLite spans")


def check_workload(jaeger, trace_ids):
    for scenario, trace_id in trace_ids.items():
        if scenario == "collection":
            chain = [
                "smoke.collection",
                "collection.refresh",
                "collection.source",
                "HTTP public.download",
            ]
        else:
            chain = [
                f"smoke.{scenario}",
                "ingest.source",
                "ingest.posts",
                "ingest.record",
                "analysis.classify",
                "inference.ollama",
                "HTTP ollama.chat",
                "fixture.inference",
            ]
        spans = query(jaeger, trace_id, [*chain, "sqlite.transaction"])
        by_name = {span["name"]: span for span in spans}
        for parent, child in zip(chain, chain[1:], strict=False):
            assert has_parent(by_name[child], by_name[parent]["spanId"]), (parent, child)
        for name in chain[1:]:
            assert status(by_name[name]) == (scenario != "ok"), name
        print(f"{scenario} {trace_id}: {' -> '.join(chain)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app")
    parser.add_argument("--jaeger")
    parser.add_argument("--workload", type=Path)
    args = parser.parse_args()
    if not args.jaeger:
        request_app(args.app)
        return
    check_dashboard(args.app, args.jaeger)
    if args.workload:
        check_workload(args.jaeger, json.loads(args.workload.read_text()))


if __name__ == "__main__":
    main()
