import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import psycopg
import pytest
from psycopg_pool import PoolTimeout

from idea_finder.analyzer import DemoAnalyzer
from idea_finder.data_quality import run
from idea_finder.models import Evidence
from idea_finder.pipeline import ingest
from idea_finder.postgresql import Postgres
from idea_finder.scrapers.sample import SampleSource
from idea_finder.storage import Store

pytestmark = pytest.mark.skipif(
    not os.getenv("IDEA_FINDER_TEST_POSTGRES"), reason="requires an empty disposable PostgreSQL DB"
)


def test_postgresql_transactions(tmp_path: Path) -> None:
    dsn = os.environ["IDEA_FINDER_TEST_POSTGRES"]
    password = Path(os.environ["POSTGRES_APP_PASSWORD_FILE"]).read_text().strip()
    path = tmp_path / "registry.sqlite3"

    def open_store() -> Store:
        return Store(path, postgres=Postgres(dsn, password=password, size=2))

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.map(lambda _: open_store(), range(2))

    assert first.postgres and second.postgres
    try:
        with first.connect() as conn:
            assert list(conn.execute("SELECT version FROM schema_migrations ORDER BY version")) == [
                {"version": 1},
                {"version": 2},
            ]
            assert conn.execute(
                "SELECT rolsuper FROM pg_roles WHERE rolname=current_user"
            ).fetchone() == {"rolsuper": False}

        post = SampleSource().fetch(1)[0]
        with ThreadPoolExecutor(max_workers=4) as executor:
            outcomes = list(
                executor.map(
                    lambda n: (first if n % 2 else second).record(post, DemoAnalyzer()),
                    range(32),
                )
            )
        assert outcomes.count("relevant") == 1
        assert outcomes.count("skipped") == 31
        assert first.record(post.model_copy(update={"likes": 10}), DemoAnalyzer()) == "skipped"
        assert second.results()[0]["likes"] == 10
        assert ingest(SampleSource(), DemoAnalyzer(), first, 10)["relevant"] == 2
        assert first.record(post, DemoAnalyzer(), event_id="0" * 64) == "skipped"
        assert second.record(post, DemoAnalyzer(), event_id="0" * 64) == "replayed"

        evidence = Evidence(
            key="test",
            source="test",
            url=post.url,
            city="Haifa",
            period="2025",
            topic="Crossings",
            category="Transport & parking",
            requests=1,
            suggestion_en="Improve the crossing",
            suggestion_he="שיפור מעבר החציה",
        )
        with ThreadPoolExecutor(max_workers=2) as executor:
            assert sorted(
                executor.map(
                    lambda store: store.replace_evidence("test", 0, "etag", [evidence]),
                    (first, second),
                )
            ) == [False, True]
        assert second.evidence() == [evidence]
        assert second.snapshot("test") == ("etag", 1)

        fixture = Path(__file__).parents[1] / "src/idea_finder/scrapers/sample.json"
        run(fixture, tmp_path / "quality", first)
        assert second.quality_snapshot()["latest_accepted_records"] == 4
        with pytest.raises(psycopg.errors.UniqueViolation), first.connect() as conn:
            conn.execute("INSERT INTO snapshots VALUES (?, ?, ?)", ("rollback", None, 1))
            conn.execute("INSERT INTO snapshots VALUES (?, ?, ?)", ("test", None, 1))
        assert second.snapshot("rollback") == (None, 0)

        held = Event()
        release = Event()

        def hold_connection() -> None:
            with first.connect():
                held.set()
                assert release.wait(4)

        with ThreadPoolExecutor(max_workers=1) as executor:
            task = executor.submit(hold_connection)
            assert held.wait(2)
            try:
                with first.connect():
                    with pytest.raises(PoolTimeout), first.connect():
                        pytest.fail("Pool exceeded configured limit")
            finally:
                release.set()
            task.result(timeout=2)
        assert first.postgres.pool.get_stats()["pool_size"] == 2
        assert not path.exists()
    finally:
        first.postgres.pool.close()
        second.postgres.pool.close()
