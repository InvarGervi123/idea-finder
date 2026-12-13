"""SQLite registry and bounded input telemetry shared by ingestion and monitoring."""

import json
import os
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from idea_finder.tracing import database_span

WINDOW = 200
MIN_SAMPLES = 20
DRIFT_LIMIT = 0.25


def registry_path(db: Path) -> Path:
    configured = os.getenv("IDEA_FINDER_MLOPS_REGISTRY")
    return Path(configured) if configured else db.with_name("mlops.sqlite3")


def input_bucket(text: str) -> str:
    length = sum(len(text) >= edge for edge in (32, 64, 128, 256))
    hebrew = any("\u0590" <= char <= "\u05ff" for char in text)
    return f"{length}:{int(hebrew)}"


def drift(reference: dict[str, int], observed: dict[str, int]) -> float | None:
    size = sum(observed.values())
    if size < MIN_SAMPLES:
        return None
    baseline = sum(reference.values())
    return 0.5 * sum(
        abs(reference.get(key, 0) / baseline - observed.get(key, 0) / size)
        for key in reference.keys() | observed.keys()
    )


class Registry:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self, *, read_only: bool = False) -> Iterator[sqlite3.Connection]:
        if read_only:
            target = self.path.resolve().as_uri() + "?mode=ro"
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            target = str(self.path)
        with (
            database_span("sqlite.registry"),
            closing(sqlite3.connect(target, uri=read_only, timeout=2)) as conn,
            conn,
        ):
            if not read_only:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS assessments (
                        id TEXT PRIMARY KEY, payload TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS deployments (
                        sequence INTEGER PRIMARY KEY, id TEXT NOT NULL, action TEXT NOT NULL,
                        at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    );
                    CREATE TABLE IF NOT EXISTS observations (
                        sequence INTEGER PRIMARY KEY, assessment TEXT NOT NULL,
                        bucket TEXT NOT NULL, seconds REAL NOT NULL, failed INTEGER NOT NULL
                    );
                    """)
            yield conn

    @staticmethod
    def assessment(conn: sqlite3.Connection, identifier: str) -> dict[str, Any]:
        row = conn.execute("SELECT payload FROM assessments WHERE id = ?", (identifier,)).fetchone()
        if row is None:
            raise ValueError(f"Unknown assessment {identifier}")
        payload: dict[str, Any] = json.loads(row[0])
        return payload

    @staticmethod
    def active(conn: sqlite3.Connection) -> str | None:
        row = conn.execute("SELECT id FROM deployments ORDER BY sequence DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def observe(self, identifier: str, bucket: str, seconds: float, failed: bool) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO observations(assessment,bucket,seconds,failed) VALUES(?,?,?,?)",
                (identifier, bucket, seconds, failed),
            )
            conn.execute(
                "DELETE FROM observations WHERE sequence <= last_insert_rowid() - ?", (WINDOW,)
            )

    def snapshot(self) -> dict[str, float]:
        if not self.path.exists():
            return {}
        with self.connect(read_only=True) as conn:
            conn.execute("BEGIN")
            active = self.active(conn)
            if active is None:
                return {}
            entry = self.assessment(conn, active)
            rows = conn.execute(
                "SELECT bucket, seconds, failed FROM observations WHERE assessment = ?", (active,)
            ).fetchall()
        performance = entry["run"]["performance"]
        metrics: dict[str, float] = {
            "window_samples": len(rows),
            "window_errors": sum(row[2] for row in rows),
        }
        score = drift(entry["reference"], Counter(row[0] for row in rows))
        if score is not None:
            metrics.update(drift=score, drift_alert=float(score >= DRIFT_LIMIT))
        if rows:
            metrics["window_mean_latency_seconds"] = sum(row[1] for row in rows) / len(rows)
        for key in (
            "mean_latency_seconds",
            "throughput_records_per_second",
            "peak_observed_model_memory_bytes",
        ):
            if performance[key] is not None:
                metrics[f"evaluation_{key}"] = performance[key]
        for provenance, group in entry["run"]["label_groups"].items():
            for key in ("accuracy", "f1", "end_to_end_category_accuracy"):
                value = (group["metrics"] or {}).get(key)
                if value is not None:
                    metrics[f"evaluation_{provenance}_{key}"] = value
        return metrics
