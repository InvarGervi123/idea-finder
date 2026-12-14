"""Independent Kafka producer, worker, and topic administration commands."""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import signal
import sys
from pathlib import Path
from threading import Thread

import httpx
from confluent_kafka import KafkaException
from dotenv import load_dotenv
from flask import Flask, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from werkzeug.serving import make_server

from idea_finder.analyzer import Analyzer, DemoAnalyzer, OllamaAnalyzer, OpenAIAnalyzer
from idea_finder.config import secret
from idea_finder.postgresql import POSTGRES_ERRORS
from idea_finder.scrapers import Source
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.nyc311 import NYC311Source
from idea_finder.scrapers.sample import SampleSource
from idea_finder.scrapers.tel_aviv_sample import TelAviv106Sample
from idea_finder.storage import Store
from idea_finder.streaming import PostEvent, Settings, Worker, ensure_topics, producer, publish
from idea_finder.tracing import span


def serve_worker(worker: Worker, port: int) -> None:
    app = Flask(__name__)

    @app.get("/healthz")
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def ready() -> tuple[dict[str, str], int]:
        return (
            ({"status": "ok"}, 200) if worker.ready.is_set() else ({"status": "unavailable"}, 503)
        )

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(worker.registry), content_type=CONTENT_TYPE_LATEST)

    def stop(_signum: int, _frame: object) -> None:
        worker.stopping.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    server = make_server("0.0.0.0", port, app)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        worker.run()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def run(args: argparse.Namespace) -> None:
    settings = Settings.from_env()
    if args.command == "topics":
        ensure_topics(settings)
        return
    with httpx.Client(timeout=httpx.Timeout(35, connect=5)) as http:
        if args.command == "produce":
            source: Source = SampleSource()
            if args.source == "nyc311":
                source = NYC311Source(http, secret("NYC_OPEN_DATA_APP_TOKEN"))
            elif args.source == "telaviv106-sample":
                source = TelAviv106Sample(PublicHTTP(http))
            client = producer(settings)
            with span("stream.collect"):
                for post in source.fetch(args.limit):
                    event = PostEvent.from_post(post)
                    key = hashlib.sha256(str(post.url).encode()).hexdigest()
                    publish(client, settings.topic, key, event.model_dump_json().encode())
            return
        if os.getenv("IDEA_FINDER_DB_BACKEND") != "postgresql":
            raise ValueError("The Kafka worker requires PostgreSQL.")
        db = Path(os.getenv("IDEA_FINDER_DB", "data/ideas.sqlite3"))
        store = Store.configured(db)
        analyzer: Analyzer
        if args.provider == "demo":
            analyzer = DemoAnalyzer()
        elif args.provider == "ollama":
            analyzer = OllamaAnalyzer(
                http,
                os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
                os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
                pilot=os.getenv("IDEA_KAFKA_PILOT") == "1",
            )
        else:
            api_key = secret("OPENAI_API_KEY")
            if not api_key:
                raise ValueError("Configure the OpenAI API key.")
            analyzer = OpenAIAnalyzer(api_key, os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
        try:
            serve_worker(Worker(settings, store, analyzer), args.port)
        finally:
            if store.postgres is not None:
                store.postgres.pool.close()


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Idea Finder Kafka pipeline")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("topics", help="Create and verify Kafka topics")
    collect = commands.add_parser("produce", help="Fetch posts and publish Kafka events")
    collect.add_argument(
        "--source", choices=["sample", "nyc311", "telaviv106-sample"], default="sample"
    )
    collect.add_argument("--limit", type=int, choices=range(1, 101), default=25, metavar="1–100")
    worker = commands.add_parser("consume", help="Process Kafka events into PostgreSQL")
    worker.add_argument("--provider", choices=["demo", "ollama", "openai"], default="ollama")
    worker.add_argument("--port", type=int, default=8081)
    try:
        run(parser.parse_args())
        return 0
    except (KafkaException, OSError, ValueError, httpx.HTTPError, *POSTGRES_ERRORS) as error:
        print(f"Streaming operation failed ({type(error).__name__}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
