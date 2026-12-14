"""Kafka transport for public post collection and PostgreSQL-backed analysis."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass
from threading import Event
from time import monotonic
from typing import Annotated, Any, Literal, cast

import httpx
from confluent_kafka import Consumer, KafkaError, KafkaException, Message, Producer
from confluent_kafka.admin import (  # type: ignore[attr-defined]
    AdminClient,
    NewTopic,
)
from openai import OpenAIError
from opentelemetry.context import Context
from opentelemetry.trace import SpanKind
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError

from idea_finder.analyzer import Analyzer, redact_contacts
from idea_finder.config import secret
from idea_finder.models import Post
from idea_finder.storage import Store
from idea_finder.tracing import span

log = logging.getLogger(__name__)
PROPAGATOR = TraceContextTextMapPropagator()
TOPIC_ALPHABET = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-")


class PostEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1]
    event_id: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    post: Post

    @classmethod
    def from_post(cls, post: Post) -> PostEvent:
        # The producer strips contact details before material reaches Kafka.
        post = post.model_copy(update={"text": redact_contacts(post.text)})
        return cls(version=1, event_id=post_id(post), post=post)


def post_id(post: Post) -> str:
    return hashlib.sha256(post.model_dump_json().encode()).hexdigest()


@dataclass(frozen=True)
class Settings:
    brokers: str
    topic: str
    dead_letter: str
    group: str
    partitions: int
    replication: int
    attempts: int

    @classmethod
    def from_env(cls) -> Settings:
        settings = cls(
            os.getenv("IDEA_KAFKA_BROKERS", "127.0.0.1:9092"),
            os.getenv("IDEA_KAFKA_TOPIC", "idea.posts.v1"),
            os.getenv("IDEA_KAFKA_DLQ", "idea.posts.dlq.v1"),
            os.getenv("IDEA_KAFKA_GROUP", "idea-analysis-v1"),
            int(os.getenv("IDEA_KAFKA_PARTITIONS", "3")),
            int(os.getenv("IDEA_KAFKA_REPLICATION", "1")),
            int(os.getenv("IDEA_KAFKA_ATTEMPTS", "3")),
        )
        for name in (settings.topic, settings.dead_letter, settings.group):
            if not 1 <= len(name) <= 150 or name in {".", ".."} or set(name) - TOPIC_ALPHABET:
                raise ValueError("Invalid Kafka topic or consumer group name.")
        if settings.topic == settings.dead_letter:
            raise ValueError("Kafka input and dead-letter topics must be distinct.")
        if not 1 <= settings.partitions <= 64 or not 1 <= settings.replication <= 9:
            raise ValueError("Kafka partitions or replication factor is out of range.")
        if not 1 <= settings.attempts <= 5:
            raise ValueError("Kafka processing attempts must be between 1 and 5.")
        return settings

    def config(self) -> dict[str, Any]:
        raw = secret("IDEA_KAFKA_CLIENT_CONFIG")
        options = json.loads(raw) if raw else {}
        if not isinstance(options, dict) or set(options) - {
            "security.protocol",
            "sasl.mechanism",
            "sasl.username",
            "sasl.password",
            "ssl.ca.location",
            "ssl.certificate.location",
            "ssl.key.location",
            "ssl.key.password",
        }:
            raise ValueError("Kafka client configuration allows only security settings.")
        return {
            **options,
            "bootstrap.servers": self.brokers,
            "allow.auto.create.topics": False,
            "socket.timeout.ms": 5000,
        }


def ensure_topics(settings: Settings) -> None:
    admin = AdminClient(settings.config())
    topics = [
        NewTopic(
            name,
            num_partitions=settings.partitions,
            replication_factor=settings.replication,
            config={"retention.ms": str(days * 86400000), "retention.bytes": "268435456"},
        )
        for name, days in ((settings.topic, 7), (settings.dead_letter, 14))
    ]
    for future in admin.create_topics(topics, operation_timeout=8, request_timeout=12).values():
        try:
            future.result(timeout=13)
        except KafkaException as error:
            if error.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
    metadata = admin.list_topics(timeout=8)
    for topic in topics:
        info = metadata.topics.get(topic.topic)
        if info is None or info.error is not None or len(info.partitions) != settings.partitions:
            raise ValueError("Kafka topic partition count differs from configuration.")
        if any(
            len(partition.replicas) != settings.replication
            for partition in info.partitions.values()
        ):
            raise ValueError("Kafka topic replication factor differs from configuration.")


def producer(settings: Settings) -> Producer:
    return Producer(
        {
            **settings.config(),
            "enable.idempotence": True,
            "acks": "all",
            "message.timeout.ms": 7000,
            "queue.buffering.max.messages": 100,
        }
    )


def publish(client: Producer, topic: str, key: str, value: bytes) -> None:
    with span("kafka.publish", kind=SpanKind.PRODUCER):
        errors: list[KafkaError] = []
        headers: dict[str, str] = {}
        PROPAGATOR.inject(headers)

        def delivered(error: KafkaError | None, _message: Message) -> None:
            if error is not None:
                errors.append(error)

        client.produce(
            topic, key=key, value=value, headers=list(headers.items()), on_delivery=delivered
        )
        if client.flush(9) or errors:
            raise KafkaException(errors[0] if errors else KafkaError(KafkaError._TIMED_OUT))


def trace_parent(message: Message) -> Context:
    values = [
        value
        for name, value in cast(list[tuple[str, bytes | None]], message.headers() or [])
        if name == "traceparent" and value is not None and len(value) <= 128
    ]
    try:
        if len(values) == 1:
            return PROPAGATOR.extract({"traceparent": values[0].decode("ascii")}, context=Context())
    except UnicodeError:
        pass
    return Context()


class Worker:
    def __init__(self, settings: Settings, store: Store, analyzer: Analyzer) -> None:
        self.settings = settings
        self.store = store
        self.analyzer = analyzer
        self.stopping = Event()
        self.ready = Event()
        self.client = Consumer(
            {
                **settings.config(),
                "group.id": settings.group,
                "enable.auto.commit": False,
                "enable.auto.offset.store": False,
                "auto.offset.reset": "earliest",
                "session.timeout.ms": 10000,
                "max.poll.interval.ms": 900000,
            }
        )
        self.dlq = producer(settings)
        self.registry = CollectorRegistry()
        self.events = Counter(
            "idea_finder_kafka_events",
            "Streaming work outcomes",
            ["outcome"],
            registry=self.registry,
        )
        self.duration = Histogram(
            "idea_finder_kafka_process_seconds",
            "Message processing duration",
            registry=self.registry,
        )
        Gauge(
            "idea_finder_kafka_ready", "Worker broker connectivity", registry=self.registry
        ).set_function(lambda: int(self.ready.is_set()))

    def reject(self, message: Message, reason: str, attempts: int) -> None:
        # DLQ carries a locator and digest for operator replay without copying raw payloads.
        locator = f"{message.topic()}:{message.partition()}:{message.offset()}"
        value = {
            "version": 1,
            "position": locator,
            "sha256": hashlib.sha256(message.value() or b"").hexdigest(),
            "reason": reason,
            "attempts": attempts,
        }
        publish(self.dlq, self.settings.dead_letter, locator, json.dumps(value).encode())
        self.events.labels("dead_letter").inc()

    def process(self, message: Message) -> bool:
        value = message.value()
        with span("kafka.consume", kind=SpanKind.CONSUMER, parent=trace_parent(message)):
            with self.duration.time():
                try:
                    if value is None or len(value) > 128 * 1024:
                        raise ValueError("Invalid event size.")
                    event = PostEvent.model_validate_json(value)
                    if "\0" in event.post.source or "\0" in event.post.external_id:
                        raise ValueError("Invalid record identity.")
                    if post_id(event.post) != event.event_id:
                        raise ValueError("Invalid event identity.")
                except ValueError:
                    self.reject(message, "invalid_event", 0)
                    return True
                for attempt in range(1, self.settings.attempts + 1):
                    try:
                        result = self.store.record(
                            event.post, self.analyzer, event_id=event.event_id
                        )
                    except (httpx.HTTPError, OpenAIError, ValidationError):
                        if attempt == self.settings.attempts:
                            self.reject(message, "analysis_failed", attempt)
                            return True
                        self.events.labels("retry").inc()
                        if self.stopping.wait(0.25 * 2 ** (attempt - 1)):
                            return False
                    else:
                        self.events.labels(result).inc()
                        return True
        return False

    def commit(self, message: Message) -> None:
        partitions = self.client.commit(message=message, asynchronous=False)
        if not partitions:
            raise KafkaException(KafkaError(KafkaError._FAIL))
        for partition in partitions:
            if partition.error is not None:
                raise KafkaException(partition.error)
        self.events.labels("committed").inc()

    def run(self) -> None:
        self.client.subscribe([self.settings.topic])
        next_check = 0.0
        try:
            while not self.stopping.is_set():
                message = self.client.poll(1)
                if message is not None:
                    error = message.error()
                    if error is not None:
                        self.ready.clear()
                        self.events.labels("broker_error").inc()
                        if error.fatal():
                            raise KafkaException(error)
                        self.stopping.wait(1)
                    elif self.process(message):
                        self.commit(message)
                if monotonic() >= next_check:
                    try:
                        topic = self.client.list_topics(self.settings.topic, timeout=2).topics.get(
                            self.settings.topic
                        )
                        if topic and topic.error is None:
                            self.ready.set()
                        else:
                            self.ready.clear()
                    except KafkaException:
                        self.ready.clear()
                    next_check = monotonic() + 5
        finally:
            self.ready.clear()
            self.client.close()
