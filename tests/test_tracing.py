import sqlite3
from pathlib import Path

import httpx
import pytest
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import StatusCode, get_current_span

from idea_finder import tracing
from idea_finder.analyzer import OllamaAnalyzer
from idea_finder.collection import collect
from idea_finder.operations import production_app
from idea_finder.pipeline import ingest
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.sample import SampleSource
from idea_finder.scrapers.tel_aviv import TelAviv106
from idea_finder.storage import Store

TRACE_ID = "93cd120c5dcf4db9af66d8aa42b74f1e"
PARENT_ID = "10a01332cecbe231"
MARKER = "private-test-marker"


@pytest.fixture
def exported(monkeypatch: pytest.MonkeyPatch) -> InMemorySpanExporter:
    provider = TracerProvider(
        resource=Resource({"service.name": "test"}),
        sampler=ParentBased(TraceIdRatioBased(1)),
        shutdown_on_exit=False,
    )
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(tracing, "tracer", lambda: provider.get_tracer("test"))
    return exporter


def test_http_context_database_error_and_privacy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exported: InMemorySpanExporter
) -> None:
    path = tmp_path / f"{MARKER}.sqlite3"
    monkeypatch.setenv("IDEA_FINDER_DB", str(path))
    monkeypatch.setenv("IDEA_FINDER_TRUST_TRACEPARENT", "1")
    client = production_app().test_client()
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TABLE results")
    response = client.get(
        f"/?q={MARKER}",
        headers={
            "traceparent": f"00-{TRACE_ID}-{PARENT_ID}-01",
            "tracestate": f"example={MARKER}",
            "baggage": f"example={MARKER}",
            "Authorization": f"Bearer {MARKER}",
        },
    )
    assert response.status_code == 500
    child, root = exported.get_finished_spans()
    assert root.name == "HTTP /"
    assert root.context.trace_id == int(TRACE_ID, 16)
    assert root.parent.span_id == int(PARENT_ID, 16)
    assert child.name == "sqlite.transaction"
    assert child.parent.span_id == root.context.span_id
    assert all(s.status.status_code == StatusCode.ERROR for s in (root, child))
    assert all(MARKER not in s.to_json() and not s.events for s in (root, child))
    assert not get_current_span().get_span_context().is_valid

    client.get("/readyz")
    client.get("/metrics")
    assert len(exported.get_finished_spans()) == 2
    # A trusted, unsampled parent suppresses the entire request tree.
    client.get("/", headers={"traceparent": f"00-{TRACE_ID}-{PARENT_ID}-00"})
    assert len(exported.get_finished_spans()) == 2

    monkeypatch.delenv("IDEA_FINDER_TRUST_TRACEPARENT")
    production_app().test_client().get(
        f"/{MARKER}", headers={"traceparent": f"00-{TRACE_ID}-{PARENT_ID}-01"}
    )
    last = exported.get_finished_spans()[-1]
    assert last.context.trace_id != int(TRACE_ID, 16)
    assert last.parent is None and last.name == "HTTP unmatched"
    assert MARKER not in last.to_json()


def test_ingest_inference_propagates_only_client_context(
    tmp_path: Path, exported: InMemorySpanExporter
) -> None:
    received = []

    def respond(request: httpx.Request) -> httpx.Response:
        received.append(request.headers["traceparent"])
        assert "baggage" not in request.headers
        return httpx.Response(503, text=MARKER)

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        analyzer = OllamaAnalyzer(http, f"http://ollama/{MARKER}", MARKER)
        with pytest.raises(httpx.HTTPStatusError):
            ingest(SampleSource(), analyzer, Store(tmp_path / "ideas.sqlite3"), 1)

    spans = {s.name: s for s in exported.get_finished_spans()}
    chain = [
        "ingest.source",
        "ingest.posts",
        "ingest.record",
        "analysis.classify",
        "inference.ollama",
        "HTTP ollama.chat",
    ]
    for parent, child in zip(chain, chain[1:], strict=False):
        assert spans[child].parent.span_id == spans[parent].context.span_id
    for name in chain:
        assert spans[name].status.status_code == StatusCode.ERROR
    client_context = spans["HTTP ollama.chat"].context
    assert received == [f"00-{client_context.trace_id:032x}-{client_context.span_id:016x}-01"]
    assert spans["collection.fetch"].parent.span_id == spans["ingest.source"].context.span_id
    assert spans["sqlite.transaction"].parent.span_id == spans["ingest.record"].context.span_id
    assert all(MARKER not in s.to_json() and not s.events for s in spans.values())


def test_collection_records_handled_failure_without_public_propagation(
    tmp_path: Path, exported: InMemorySpanExporter
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert "traceparent" not in request.headers
        return httpx.Response(429, text=MARKER)

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        assert not collect(Store(tmp_path / "ideas.sqlite3"), [TelAviv106(PublicHTTP(http))])

    spans = {s.name: s for s in exported.get_finished_spans()}
    root, source, client = (
        spans[n] for n in ("collection.refresh", "collection.source", "HTTP public.download")
    )
    assert client.parent.span_id == source.context.span_id
    assert source.parent.span_id == root.context.span_id
    assert all(s.status.status_code == StatusCode.ERROR for s in (root, source, client))
    assert all(MARKER not in s.to_json() for s in spans.values())


def test_invalid_settings_disable_tracing(monkeypatch: pytest.MonkeyPatch) -> None:
    tracing.tracer.cache_clear()
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", f"https://{MARKER}@collector/v1/traces"
    )
    try:
        with tracing.span("test") as current:
            assert not current.is_recording()
    finally:
        tracing.tracer.cache_clear()
