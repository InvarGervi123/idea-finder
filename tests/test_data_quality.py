import json
from pathlib import Path

from idea_finder.data_quality import main, run
from idea_finder.operations import production_app
from idea_finder.storage import Store

SAMPLE = Path("src/idea_finder/scrapers/sample.json")


def mixed_records():
    original = json.loads(SAMPLE.read_bytes())
    template = original[0]

    def record(index, text, **updates):
        return {
            **template,
            "external_id": str(index),
            "url": f"https://example.invalid/posts/{index}",
            "text": text,
            **updates,
        }

    missing = record(6, "There is a flooded pedestrian crossing.")
    del missing["published_at"]
    return [
        *original,
        record(
            5,
            "Crosswalk flooded near 123 Main Street. Email example@example.invalid "
            "or phone +1 212 555 0100.",
        ),
        original[0],
        {**original[1], "text": "Different information for the same source ID."},
        missing,
        record(7, "Road issue"),
        record(8, "Unknown"),
        record(9, "Pothole"),
        record(10, "The tree on the sidewalk has fallen.", published_at="2025-01-15T10:00:00"),
        record(11, "The public light near the intersection is broken.", likes="2"),
        record(12, "The street contains a broken light\x00."),
    ]


def test_data_quality_import_gate_metrics_and_replay(tmp_path, monkeypatch):
    root = tmp_path / "data"
    db = root / "ideas.sqlite3"
    store = Store(db)
    source = tmp_path / "mixed.json"
    original = json.dumps(mixed_records(), ensure_ascii=False).encode()
    source.write_bytes(original)
    args = ["--root", str(root), "--db", str(db), "--gate"]

    assert main([str(SAMPLE), *args]) == 0
    report_path = tmp_path / "report.json"
    assert main([str(source), *args, "--report", str(report_path)]) == 2
    report = json.loads(report_path.read_bytes())
    assert report["input_records"] == 14
    assert report["accepted_records"] == 5
    assert report["quarantined_records"] == 9
    assert report["redacted_records"] == 1
    assert report["reasons"] == dict.fromkeys(
        (
            "duplicate",
            "identity_conflict",
            "missing_field",
            "ambiguous",
            "incomplete",
            "insufficient",
            "inconsistent",
            "schema",
            "encoding",
        ),
        1,
    )
    snapshot = root / "raw" / f"{report['raw_sha256']}.json"
    batch = report["batch_id"]
    clean = (root / "processed" / f"{batch}.json").read_text()
    held = (root / "quarantine" / f"{batch}.json").read_text()
    assert snapshot.read_bytes() == original
    assert snapshot.stat().st_mode & 0o077 == 0
    assert "[redacted]" in clean
    for private in ("123 Main", "example.invalid", "212 555"):
        assert private not in clean + held + report_path.read_text()
    assert [item["row"] for item in json.loads(held)] == list(range(6, 15))
    assert run(source, root, store) == report
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM data_quality_batches").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM validated_posts").fetchone()[0] == 9
        assert (
            "[redacted]"
            in conn.execute(
                "SELECT payload FROM validated_posts WHERE batch_id = ? AND source_row = 5",
                (batch,),
            ).fetchone()[0]
        )

    monkeypatch.setenv("IDEA_FINDER_DB", str(db))
    metrics = production_app().test_client().get("/metrics")
    assert metrics.status_code == 200
    assert b"idea_finder_data_quality_latest_input_records 14.0" in metrics.data
    assert b"idea_finder_data_quality_latest_duplicate_rejects 1.0" in metrics.data

    source.write_bytes(b"\xff")
    assert main([str(source), *args]) == 2
    assert sorted(path.read_bytes() for path in (root / "raw").iterdir())[-1] == b"\xff"
    assert store.quality_snapshot()["latest_batch_error"] == 1
