import argparse
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path
from time import sleep

import httpx
from dotenv import load_dotenv
from openai import OpenAIError
from pydantic import ValidationError

from idea_finder.analyzer import Analyzer, DemoAnalyzer, OllamaAnalyzer, OpenAIAnalyzer
from idea_finder.collection import SOURCES, collect
from idea_finder.config import secret
from idea_finder.dashboard import create_app
from idea_finder.data_quality import passes_gate
from idea_finder.pipeline import ingest, ingest_posts
from idea_finder.postgresql import POSTGRES_ERRORS
from idea_finder.scrapers import Source
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.nyc311 import NYC311Source
from idea_finder.scrapers.sample import SampleSource
from idea_finder.scrapers.tel_aviv_sample import TelAviv106Sample
from idea_finder.storage import Store
from idea_finder.tracing import span


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Municipal Idea & Pain-Point Finder")
    parser.add_argument(
        "--db", type=Path, default=os.getenv("IDEA_FINDER_DB") or "data/ideas.sqlite3"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("ingest", help="Analyze public records or synthetic samples")
    scan.add_argument(
        "--source", choices=["sample", "nyc311", "telaviv106-sample"], default="sample"
    )
    inputs = scan.add_mutually_exclusive_group()
    inputs.add_argument("--file", type=Path, help="Local JSON file in the sample format")
    inputs.add_argument("--batch", help="Validated data quality batch ID from this database")
    scan.add_argument("--offset", type=int, default=0, help="Skip this many rows of a batch")
    scan.add_argument(
        "--provider",
        choices=["openai", "ollama", "demo"],
        default=os.getenv("IDEA_FINDER_PROVIDER") or "openai",
    )
    scan.add_argument("--managed", action="store_true", help="Use a promoted Ollama revision")
    scan.add_argument("--limit", type=int, choices=range(1, 101), default=25, metavar="1–100")
    commands.add_parser("migrate", help="Apply pending database schema migrations")
    export = commands.add_parser("export", help="Write relevant rows as JSON to stdout")
    export.add_argument("--evidence", action="store_true", help="Export aggregate evidence")
    for command in ("collect", "scheduler"):
        public = commands.add_parser(command, help="Collect official Israeli 106 statistics")
        public.add_argument("--sources", default=os.getenv("IDEA_FINDER_SOURCES") or "haifa106")
        if command == "scheduler":
            public.add_argument(
                "--interval", type=int, default=os.getenv("IDEA_FINDER_INTERVAL") or "86400"
            )
    serve = commands.add_parser("serve", help="Start the local dashboard")
    serve.add_argument("--port", type=int, default=8000)

    args = parser.parse_args()
    if args.command == "ingest" and args.provider not in {"openai", "ollama", "demo"}:
        parser.error("Choose an analysis provider from openai, ollama or demo.")
    try:
        if args.command == "ingest":
            with span("ingest.command"):
                return run(args, parser)
        return run(args, parser)
    except ValidationError:
        print("Source data or model output failed schema validation.", file=sys.stderr)
    except OpenAIError as exc:
        print(
            f"OpenAI request failed ({type(exc).__name__}). Check model and key.", file=sys.stderr
        )
    except httpx.HTTPError as exc:
        print(f"Public source request failed ({type(exc).__name__}).", file=sys.stderr)
    except POSTGRES_ERRORS as exc:
        print(f"PostgreSQL operation failed ({type(exc).__name__}).", file=sys.stderr)
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(str(exc), file=sys.stderr)
    return 1


def run(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.command == "ingest":
        if args.managed and args.provider != "ollama":
            parser.error("--managed requires --provider ollama")
        if args.file and args.source != "sample":
            parser.error("--file is supported only with the sample adapter")
        if args.offset < 0 or (args.offset and not args.batch):
            parser.error("--offset must be nonnegative and applies only to --batch")
        if args.batch and (not args.managed or args.source != "sample"):
            parser.error("--batch requires managed Ollama with the general prompt profile")

        store = Store.configured(args.db)
        if args.batch and not passes_gate(json.loads(store.quality_batch_report(args.batch))):
            raise ValueError("Validated batch did not pass the data quality gate.")
        analyzer: Analyzer
        if args.provider == "demo":
            if args.source != "sample" or args.file:
                parser.error("The demo classifier works only with the bundled synthetic records.")
            analyzer = DemoAnalyzer()
        elif args.provider == "openai":
            key = secret("OPENAI_API_KEY")
            if not key:
                parser.error(
                    "Set OPENAI_API_KEY or OPENAI_API_KEY_FILE before using the OpenAI provider."
                )
            analyzer = OpenAIAnalyzer(key, os.getenv("OPENAI_MODEL") or "gpt-4o-mini")
        with httpx.Client(
            timeout=httpx.Timeout(120, connect=10),
            headers={"User-Agent": "OpenTechIL-IdeaFinder/0.1"},
        ) as client:
            if args.managed:
                from idea_finder.mlops import ManagedAnalyzer
                from idea_finder.mlops_registry import Registry, registry_path

                analyzer = ManagedAnalyzer(
                    Registry(registry_path(args.db)),
                    client,
                    os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434",
                    pilot=args.source == "telaviv106-sample",
                )
            elif args.provider == "ollama":
                analyzer = OllamaAnalyzer(
                    client,
                    os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434",
                    os.getenv("OLLAMA_MODEL") or "qwen2.5:3b",
                    pilot=args.source == "telaviv106-sample",
                )
            if args.batch:
                posts = store.validated_posts(args.batch, args.limit, args.offset)
                print(json.dumps(ingest_posts(posts, analyzer, store)))
                return 0
            source: Source = SampleSource(args.file)
            if args.source == "nyc311":
                source = NYC311Source(client, secret("NYC_OPEN_DATA_APP_TOKEN"))
            elif args.source == "telaviv106-sample":
                source = TelAviv106Sample(PublicHTTP(client))
            print(json.dumps(ingest(source, analyzer, store, args.limit)))
        return 0

    store = Store.configured(args.db)
    if args.command == "migrate":
        return 0
    if args.command in {"collect", "scheduler"}:
        names = list(dict.fromkeys(name.strip() for name in args.sources.split(",")))
        if any(name not in SOURCES for name in names):
            parser.error(f"Choose sources from {', '.join(SOURCES)}")
        if args.command == "scheduler" and args.interval < 3600:
            parser.error("Set a polling interval of at least 3600 seconds.")
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        with httpx.Client(
            timeout=httpx.Timeout(45, connect=10),
            headers={"User-Agent": "OpenTechIL-IdeaFinder/0.2"},
        ) as client:
            http = PublicHTTP(client)
            sources = [SOURCES[name](http) for name in names]
            try:
                while True:
                    success = collect(store, sources)
                    if args.command == "collect":
                        return 0 if success else 1
                    sleep(args.interval)
            except KeyboardInterrupt:
                return 130
    if args.command == "serve":
        create_app(store).run(host="127.0.0.1", port=args.port)
    elif args.evidence:
        print(
            json.dumps(
                [row.model_dump(mode="json") for row in store.evidence()], ensure_ascii=False
            )
        )
    else:
        results = [
            {**row, "insight": row["insight"].model_dump(mode="json")} for row in store.results()
        ]
        print(json.dumps(results, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
