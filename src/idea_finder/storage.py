from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from idea_finder.models import Analysis, Evidence, Insight, Post, ValidatedPost
from idea_finder.postgresql import Postgres, PostgresConnection
from idea_finder.tracing import database_span, span

if TYPE_CHECKING:
    from idea_finder.analyzer import Analyzer


class Result(TypedDict):
    source: str
    url: str
    published_at: str
    provider: str
    comments: int | None
    likes: int | None
    insight: Insight


SCHEMA_V1 = (
    """
    CREATE TABLE IF NOT EXISTS results (
        source TEXT NOT NULL,
        external_id TEXT NOT NULL,
        provider TEXT NOT NULL,
        url TEXT NOT NULL,
        published_at TEXT NOT NULL,
        comments INTEGER,
        likes INTEGER,
        insight TEXT,
        PRIMARY KEY (source, external_id, provider),
        UNIQUE (url, provider)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS snapshots (
        source TEXT PRIMARY KEY,
        etag TEXT,
        generation INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS evidence (
        source TEXT NOT NULL,
        key TEXT NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY (source, key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS data_quality_batches (
        sequence INTEGER PRIMARY KEY,
        batch_id TEXT NOT NULL UNIQUE,
        report TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS validated_posts (
        batch_id TEXT NOT NULL,
        source_row INTEGER NOT NULL,
        payload TEXT NOT NULL,
        PRIMARY KEY (batch_id, source_row)
    )
    """,
)


class Store:
    def __init__(self, path: Path, *, timeout: float = 5, postgres: Postgres | None = None) -> None:
        self.path = path
        self.timeout = timeout
        self.postgres = postgres
        if postgres is not None:
            try:
                postgres.migrate(SCHEMA_V1)
            except BaseException:
                postgres.pool.close()
                raise
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            with self.connect() as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                for statement in SCHEMA_V1:
                    conn.execute(statement)

    @classmethod
    def configured(cls, path: Path, *, timeout: float = 5) -> Store:
        return cls(path, timeout=timeout, postgres=Postgres.configured())

    def save_quality_batch(
        self, batch_id: str, report: str, records: list[tuple[int, str]]
    ) -> None:
        with self.connect() as conn:
            added = conn.execute(
                "INSERT INTO data_quality_batches(batch_id, report) VALUES (?, ?) "
                "ON CONFLICT(batch_id) DO NOTHING",
                (batch_id, report),
            )
            if added.rowcount:
                conn.executemany(
                    "INSERT INTO validated_posts VALUES (?, ?, ?)",
                    [(batch_id, row, payload) for row, payload in records],
                )

    def quality_batch_report(self, batch_id: str) -> str:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT report FROM data_quality_batches WHERE batch_id = ?", (batch_id,)
            ).fetchone()
        if row is None:
            raise ValueError("Unknown data quality batch.")
        return str(row["report"])

    def validated_posts(self, batch_id: str, limit: int, offset: int) -> list[ValidatedPost]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT payload FROM validated_posts WHERE batch_id = ? "
                "ORDER BY source_row LIMIT ? OFFSET ?",
                (batch_id, limit, offset),
            )
            return [ValidatedPost.model_validate_json(row["payload"]) for row in rows]

    def quality_snapshot(self) -> dict[str, float]:
        with self.connect() as conn:
            latest = conn.execute(
                "SELECT report FROM data_quality_batches ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
        if latest is None:
            return {}
        report = json.loads(latest["report"])
        data = {
            f"latest_{key}": float(report[key])
            for key in (
                "input_records",
                "accepted_records",
                "quarantined_records",
                "redacted_records",
            )
        }
        data["latest_batch_error"] = float(report["batch_error"] is not None)
        for reason in (
            "duplicate",
            "identity_conflict",
            "insufficient",
            "ambiguous",
            "incomplete",
            "missing_field",
            "schema",
            "inconsistent",
            "encoding",
        ):
            data[f"latest_{reason}_rejects"] = float(report["reasons"].get(reason, 0))
        return data

    def snapshot(self, source: str) -> tuple[str | None, int]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT etag, generation FROM snapshots WHERE source = ?", (source,)
            ).fetchone()
            return (row["etag"], row["generation"]) if row else (None, 0)

    def replace_evidence(
        self, source: str, generation: int, etag: str | None, rows: list[Evidence]
    ) -> bool:
        if not rows or any(row.source != source for row in rows):
            raise ValueError("Invalid or empty evidence snapshot")
        with self.connect() as conn:
            if isinstance(conn, PostgresConnection):
                conn.lock("snapshot", source)
            else:
                conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT generation FROM snapshots WHERE source = ?", (source,)
            ).fetchone()
            if generation != (current["generation"] if current else 0):
                return False
            conn.execute("DELETE FROM evidence WHERE source = ?", (source,))
            conn.executemany(
                "INSERT INTO evidence VALUES (?, ?, ?)",
                [(source, row.key, row.model_dump_json()) for row in rows],
            )
            conn.execute(
                """INSERT INTO snapshots VALUES (?, ?, ?)
                   ON CONFLICT(source) DO UPDATE SET etag=excluded.etag,
                                                     generation=excluded.generation""",
                (source, etag, generation + 1),
            )
            return True

    def evidence(self) -> list[Evidence]:
        with self.connect() as conn:
            return [
                Evidence.model_validate_json(row["payload"])
                for row in conn.execute("SELECT payload FROM evidence ORDER BY source, key")
            ]

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection | PostgresConnection]:
        if self.postgres is not None:
            with self.postgres.connect() as postgres_conn:
                yield postgres_conn
            return
        with database_span("sqlite.transaction"):
            conn = sqlite3.connect(self.path, timeout=self.timeout)
            conn.row_factory = sqlite3.Row
            try:
                with conn:
                    yield conn
            finally:
                conn.close()

    @span("ingest.record")
    def record(
        self, post: Post | ValidatedPost, analyzer: Analyzer, *, event_id: str | None = None
    ) -> str:
        if self.postgres is not None:
            with self.postgres.connect() as conn:
                if event_id is not None:
                    receipt = conn.execute(
                        "INSERT INTO stream_receipts VALUES (?, ?) ON CONFLICT DO NOTHING",
                        (analyzer.name, event_id),
                    )
                    if not receipt.rowcount:
                        return "replayed"
                # Lock both identities in consistent order across all ingestion paths.
                conn.lock("result-id", json.dumps([analyzer.name, post.source, post.external_id]))
                conn.lock("result-url", json.dumps([analyzer.name, str(post.url)]))
                return self._record(post, analyzer, conn)
        if event_id is not None:
            raise ValueError("Streaming analysis requires PostgreSQL.")
        # Coordinate ingestion across processes without holding the SQLite writer lock.
        lock_path = self.path.resolve().with_suffix(self.path.suffix + ".ingest.lock")
        with closing(sqlite3.connect(lock_path, timeout=130)) as lock, lock:
            lock.execute("BEGIN IMMEDIATE")
            return self._record(post, analyzer)

    def _record(
        self,
        post: Post | ValidatedPost,
        analyzer: Analyzer,
        transaction: PostgresConnection | None = None,
    ) -> str:
        identity = (analyzer.name, post.source, post.external_id, str(post.url))
        predicate = "provider = ? AND ((source = ? AND external_id = ?) OR url = ?)"
        with nullcontext(transaction) if transaction else self.connect() as conn:
            existing = conn.execute(f"SELECT 1 FROM results WHERE {predicate}", identity).fetchone()
        analysis = None
        if not existing:
            with span("analysis.classify"):
                analysis = Analysis.model_validate_json(
                    analyzer.analyze(post.text).model_dump_json()
                )
        with nullcontext(transaction) if transaction else self.connect() as conn:
            comparison = "IS DISTINCT FROM" if transaction else "IS NOT"
            if transaction is None:
                conn.execute("BEGIN IMMEDIATE")
            duplicate = conn.execute(
                f"""UPDATE results SET comments = ?, likes = ? WHERE {predicate}
                    AND (comments {comparison} ? OR likes {comparison} ?)""",
                (post.comments, post.likes, *identity, post.comments, post.likes),
            )
            if (
                duplicate.rowcount
                or conn.execute(f"SELECT 1 FROM results WHERE {predicate}", identity).fetchone()
            ):
                return "skipped"
            # An offline restore or external deletion may have invalidated the initial lookup.
            if analysis is None:
                raise RuntimeError("Existing classification disappeared. Retry ingestion.")
            insight = analysis.insight
            conn.execute(
                """INSERT INTO results
                   (source, external_id, provider, url, published_at, comments, likes, insight)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    post.source,
                    post.external_id,
                    analyzer.name,
                    str(post.url),
                    post.published_at.isoformat(),
                    post.comments,
                    post.likes,
                    insight.model_dump_json() if insight else None,
                ),
            )
            return "relevant" if insight else "irrelevant"

    def results(self) -> list[Result]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT source, url, published_at, provider, comments, likes, insight
                   FROM results WHERE insight IS NOT NULL
                   ORDER BY published_at DESC, url, provider"""
            )
            return [
                Result(
                    source=row["source"],
                    url=row["url"],
                    published_at=row["published_at"],
                    provider=row["provider"],
                    comments=row["comments"],
                    likes=row["likes"],
                    insight=Insight.model_validate_json(row["insight"]),
                )
                for row in rows
            ]
