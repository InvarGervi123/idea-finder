"""Real broker assertions, executed in a disposable Compose application container."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event

import httpx
from confluent_kafka import Consumer, KafkaException, Message, TopicPartition
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from idea_finder import tracing
from idea_finder.analyzer import DemoAnalyzer
from idea_finder.models import Analysis
from idea_finder.scrapers.sample import SampleSource
from idea_finder.storage import Store
from idea_finder.streaming import PostEvent, Settings, Worker, ensure_topics, producer, publish


class Synthetic(DemoAnalyzer):
    name = "kafka-check"


class Failing(Synthetic):
    calls = 0

    def analyze(self, text: str) -> Analysis:
        self.calls += 1
        raise httpx.ConnectError("synthetic failure")


def store() -> Store:
    return Store.configured(Path(os.environ["IDEA_FINDER_DB"]))


def read(client: Consumer) -> Message:
    messages = client.consume(1, timeout=35)
    assert len(messages) == 1
    message = messages[0]
    assert message.error() is None, message.error()
    return message


def put(settings: Settings, event: PostEvent, partition: int) -> None:
    client = producer(settings)
    delivered = []
    client.produce(
        settings.topic,
        event.model_dump_json().encode(),
        partition=partition,
        on_delivery=lambda error, _: delivered.append(error),
    )
    assert client.flush(9) == 0 and delivered == [None]


def count(db: Store, table: str) -> int:
    assert table in {"results", "stream_receipts"}
    with db.connect() as conn:
        return conn.execute(
            f"SELECT count(*) AS n FROM {table} WHERE provider = ?", (Synthetic.name,)
        ).fetchone()["n"]


def offsets(settings: Settings, group: str, values: list[int]) -> None:
    client = Consumer({**settings.config(), "group.id": group, "enable.auto.commit": False})
    try:
        actual = client.committed(
            [TopicPartition(settings.topic, i) for i in range(len(values))], 8
        )
        assert [p.offset for p in actual] == values
    finally:
        client.close()


def parallel_and_replay(settings: Settings, db: Store, events: list[PostEvent]) -> None:
    group = replace(settings, group="kafka-check-parallel")
    assigned = [Event(), Event()]
    committed = Barrier(2, timeout=15)

    def consume(index: int) -> int:
        worker = Worker(group, db, Synthetic())

        def on_assign(_client: Consumer, partitions: list[TopicPartition]) -> None:
            if len(partitions) == 1:
                assigned[index].set()

        try:
            worker.client.subscribe([group.topic], on_assign=on_assign)
            message = read(worker.client)
            assert worker.process(message)
            worker.commit(message)
            committed.wait()
            return message.partition()
        finally:
            worker.client.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(consume, index) for index in range(2)]
        assert all(event.wait(15) for event in assigned)
        for index in range(2):
            put(settings, events[index], index)
        assert sorted(task.result(timeout=35) for task in tasks) == [0, 1]
    offsets(settings, group.group, [1, 1])
    assert count(db, "results") == count(db, "stream_receipts") == 2

    replay = Worker(replace(settings, group="kafka-check-replay"), db, Synthetic())
    replay.client.subscribe([settings.topic])
    try:
        # Use the same group after a fresh earliest replay; both events are already durable.
        for _ in range(2):
            message = read(replay.client)
            assert replay.process(message)
            replay.commit(message)
        metrics = {
            sample.name: sample.value
            for sample in replay.events.labels("replayed").collect()[0].samples
        }
        assert metrics["idea_finder_kafka_events_total"] == 2
    finally:
        replay.client.close()
    assert count(db, "results") == count(db, "stream_receipts") == 2
    print("Two group members consumed separate partitions; two replayed events were deduplicated.")


CRASH = """
import os
from pathlib import Path
from idea_finder.analyzer import DemoAnalyzer
from idea_finder.storage import Store
from idea_finder.streaming import Settings, Worker

class Synthetic(DemoAnalyzer):
    name = "kafka-check"

settings = Settings.from_env()
worker = Worker(settings, Store.configured(Path(os.environ["IDEA_FINDER_DB"])), Synthetic())
worker.client.subscribe([settings.topic])
messages = worker.client.consume(1, timeout=25)
assert len(messages) == 1 and messages[0].error() is None
assert worker.process(messages[0])
os._exit(77)
"""


def crash_and_dlq(settings: Settings, db: Store, event: PostEvent) -> None:
    crash = replace(
        settings,
        topic="kafka-check-crash",
        dead_letter="kafka-check-crash-dlq",
        group="kafka-check-crash",
        partitions=1,
    )
    ensure_topics(crash)
    put(crash, event, 0)
    child = subprocess.run(
        [sys.executable, "-c", CRASH],
        env=os.environ
        | {
            "IDEA_KAFKA_TOPIC": crash.topic,
            "IDEA_KAFKA_DLQ": crash.dead_letter,
            "IDEA_KAFKA_GROUP": crash.group,
        },
        check=False,
        timeout=35,
    )
    assert child.returncode == 77
    offsets(crash, crash.group, [-1001])
    assert count(db, "stream_receipts") == 3
    restarting = Worker(crash, db, Synthetic())
    restarting.client.subscribe([crash.topic])
    try:
        message = read(restarting.client)
        assert restarting.process(message)
        restarting.commit(message)
    finally:
        restarting.client.close()
    offsets(crash, crash.group, [1])
    assert count(db, "results") == count(db, "stream_receipts") == 3

    failing = Failing()
    worker = Worker(crash, db, failing)
    client = producer(crash)
    # A distinct identity makes the model run instead of matching an existing result.
    post = event.post.model_copy(
        update={"external_id": "failed", "url": SampleSource().fetch(4)[3].url}
    )
    put(crash, PostEvent.from_post(post), 0)
    provider = TracerProvider(shutdown_on_exit=False)
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracing.tracer = lambda: provider.get_tracer("kafka-check")
    publish(client, crash.topic, "invalid", b"private-invalid-payload")
    malformed = event.post.model_copy(update={"external_id": "invalid\0id"})
    put(crash, PostEvent.from_post(malformed), 0)
    worker.client.subscribe([crash.topic])
    try:
        for _ in range(3):
            message = read(worker.client)
            assert worker.process(message)
            worker.commit(message)
        assert failing.calls == settings.attempts
    finally:
        worker.client.close()
    sent = exporter.get_finished_spans()[0]
    children = [item for item in exporter.get_finished_spans() if item.name == "kafka.consume"]
    assert any(
        item.parent
        and item.parent.span_id == sent.context.span_id
        and item.context.trace_id == sent.context.trace_id
        for item in children
    )
    provider.shutdown()
    print("A real Kafka message propagated its W3C parent to the consumer span.")
    dlq = Consumer(
        {
            **crash.config(),
            "group.id": "kafka-check-dlq",
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
        }
    )
    try:
        dlq.subscribe([crash.dead_letter])
        messages = [read(dlq) for _ in range(3)]
        payloads = [json.loads(m.value()) for m in messages]
        assert [(p["reason"], p["attempts"]) for p in payloads] == [
            ("analysis_failed", settings.attempts),
            ("invalid_event", 0),
            ("invalid_event", 0),
        ]
        assert all(len(p["sha256"]) == 64 for p in payloads)
        assert all(b"private-invalid-payload" not in m.value() for m in messages)
    finally:
        dlq.close()
    assert count(db, "stream_receipts") == 3
    offsets(crash, crash.group, [4])
    print("Crash recovered without re-analysis; failed and invalid events reached the DLQ.")


def main() -> None:
    base = Settings.from_env()
    if sys.argv[1] == "outage":
        try:
            publish(producer(base), base.topic, "outage", b"unavailable")
        except KafkaException:
            print("Broker outage rejected publish within the delivery deadline.")
            return
        raise AssertionError("publish unexpectedly succeeded during outage")
    db = store()
    assert db.postgres is not None
    try:
        if sys.argv[1] == "recovery":
            offsets(replace(base, topic="kafka-check-crash"), "kafka-check-crash", [4])
            assert count(db, "results") == count(db, "stream_receipts") == 3
            print("Recreated broker preserved group offsets and PostgreSQL results.")
            return
        settings = replace(
            base, topic="kafka-check-parallel", dead_letter="kafka-check-parallel-dlq", partitions=2
        )
        ensure_topics(settings)
        events = [PostEvent.from_post(post) for post in SampleSource().fetch(3)]
        parallel_and_replay(settings, db, events)
        crash_and_dlq(settings, db, events[2])
    finally:
        db.postgres.pool.close()


if __name__ == "__main__":
    main()
