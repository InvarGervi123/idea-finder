"""Explicit, payload-free tracing for application boundaries."""

import atexit
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from urllib.parse import urlsplit

from flask import Flask, Response, g, request
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanLimits, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Span, SpanKind, StatusCode, Tracer
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

_log = logging.getLogger(__name__)
_propagator = TraceContextTextMapPropagator()
_noop = trace.NoOpTracer()


@lru_cache(maxsize=1)
def tracer() -> Tracer:
    # Initialized in the worker/CLI process. The SDK drains its bounded queue on normal exit.
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "")
    if not endpoint:
        return _noop
    try:
        url = urlsplit(endpoint)
        ratio = float(os.getenv("IDEA_FINDER_TRACE_SAMPLE_RATIO", "0.05"))
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or not 0 <= ratio <= 1
        ):
            raise ValueError("Invalid trace settings")
        provider = TracerProvider(
            resource=Resource({"service.name": "idea-finder"}),
            sampler=ParentBased(TraceIdRatioBased(ratio)),
            span_limits=SpanLimits(
                max_attributes=8, max_attribute_length=64, max_events=0, max_links=0
            ),
            shutdown_on_exit=False,
        )
        provider.add_span_processor(
            BatchSpanProcessor(
                OTLPSpanExporter(endpoint=endpoint, timeout=2),
                max_queue_size=512,
                max_export_batch_size=64,
                schedule_delay_millis=500,
            )
        )
    except Exception:
        _log.warning("Tracing initialization failed")
        return _noop

    atexit.register(provider.shutdown)
    return provider.get_tracer("idea_finder")


@contextmanager
def span(
    name: str, *, kind: SpanKind = SpanKind.INTERNAL, parent: Context | None = None
) -> Iterator[Span]:
    with tracer().start_as_current_span(
        name, context=parent, kind=kind, record_exception=False, set_status_on_exception=False
    ) as current:
        try:
            yield current
        except Exception:
            current.set_status(StatusCode.ERROR)
            raise


@contextmanager
def database_span(name: str, *, system: str = "sqlite") -> Iterator[None]:
    # Metrics and health checks use the database too. Keep their untraced calls silent.
    if not trace.get_current_span().is_recording():
        yield
        return
    with span(name, kind=SpanKind.CLIENT) as current:
        current.set_attribute("db.system.name", system)
        yield


def http_status(current: Span, status: int, *, client: bool = False) -> None:
    current.set_attribute("http.response.status_code", status)
    if status >= 500 or (client and status >= 400):
        current.set_status(StatusCode.ERROR)


def downstream_headers() -> dict[str, str]:
    carrier: dict[str, str] = {}
    _propagator.inject(carrier)
    traceparent = carrier.get("traceparent")
    return {"traceparent": traceparent} if traceparent else {}


def instrument_flask(app: Flask) -> None:
    # Resolve settings before the threaded server accepts requests.
    if tracer() is _noop:
        return
    trust_parent = os.getenv("IDEA_FINDER_TRUST_TRACEPARENT") == "1"

    @app.before_request
    def start_trace() -> None:
        if request.endpoint in {"live", "ready", "metrics", "static"}:
            return
        parent = Context()
        traceparent = request.headers.get("traceparent", "")
        if trust_parent and 0 < len(traceparent) <= 256:
            parent = _propagator.extract({"traceparent": traceparent})
        route = request.url_rule.rule if request.url_rule else "unmatched"
        scope = span(f"HTTP {route}", kind=SpanKind.SERVER, parent=parent)
        current = scope.__enter__()
        g.request_trace = (scope, current)
        current.set_attribute("http.route", route)
        method = request.method
        current.set_attribute(
            "http.request.method", method if method in {"GET", "HEAD", "OPTIONS"} else "_OTHER"
        )

    @app.after_request
    def trace_response(response: Response) -> Response:
        if item := g.get("request_trace"):
            http_status(item[1], response.status_code)
        return response

    @app.teardown_request
    def end_trace(error: BaseException | None) -> None:
        if item := g.pop("request_trace", None):
            scope, current = item
            if error is not None:
                current.set_status(StatusCode.ERROR)
            scope.__exit__(None, None, None)
