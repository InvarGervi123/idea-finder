import json
from pathlib import Path

import httpx

from idea_finder import cli
from idea_finder.analyzer import OllamaAnalyzer
from idea_finder.data_quality import run
from idea_finder.evaluation import Dataset
from idea_finder.mlops import assess, deploy
from idea_finder.mlops_registry import Registry
from idea_finder.operations import production_app
from idea_finder.storage import Store


def test_quality_to_managed_inference_and_dashboard(tmp_path, monkeypatch, capsys):
    fixture = Dataset.model_validate_json(Path("evaluation/held-out.json").read_bytes())
    cases = [
        case.model_copy(update={"text": f"Synthetic evaluation record {i}"})
        for i, case in enumerate(fixture.cases)
    ]
    fixture = fixture.model_copy(update={"cases": cases})
    expected = {case.text: case.expected_category for case in cases}
    database = tmp_path / "ideas.sqlite3"
    registry = Registry(tmp_path / "mlops.sqlite3")
    store = Store(database)
    source = tmp_path / "input.json"
    post = {
        "source": "Synthetic integration",
        "external_id": "source-private-id",
        "url": "https://example.invalid/private-source",
        "published_at": "2025-01-15T10:00:00+02:00",
        "text": "A tree blocks the sidewalk. Email person@example.invalid.",
    }
    source.write_text(json.dumps([post]))
    accepted = run(source, tmp_path, store)
    source.write_text(json.dumps([post, post]))
    rejected = run(source, tmp_path, store)
    live = False
    sent = []

    def ollama(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "synthetic"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "synthetic:integration", "digest": "f" * 64}]}
            )
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"digest": "f" * 64, "size": 100}]})
        assert request.url.path == "/api/chat"
        text = json.loads(json.loads(request.content)["messages"][1]["content"])["source_text"]
        if text not in expected:
            sent.append(text)
            if not live:
                return httpx.Response(503)
        category = expected.get(text, "Transport & parking")
        insight = (
            {
                "summary": "A tree blocks the sidewalk.",
                "category": category,
                "item_type": "Problem or complaint",
                "city": None,
                "potential": 2,
                "technology_suggestion": None,
            }
            if category
            else None
        )
        return httpx.Response(
            200,
            json={
                "done": True,
                "done_reason": "stop",
                "message": {"content": json.dumps({"insight": insight})},
            },
        )

    client_factory = httpx.Client
    with client_factory(transport=httpx.MockTransport(ollama)) as client:
        analyzer = OllamaAnalyzer(client, "http://synthetic", "synthetic:integration")
        candidate = assess(registry, fixture, analyzer, pilot=False, cache=tmp_path / "cache")
    deploy(registry, candidate)
    monkeypatch.setattr(
        cli.httpx,
        "Client",
        lambda **kwargs: client_factory(transport=httpx.MockTransport(ollama), **kwargs),
    )
    monkeypatch.setenv("IDEA_FINDER_DB", str(database))
    monkeypatch.setenv("IDEA_FINDER_MLOPS_REGISTRY", str(registry.path))
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://synthetic")

    def ingest(batch):
        monkeypatch.setattr(
            "sys.argv",
            [
                "idea-finder",
                "ingest",
                "--provider",
                "ollama",
                "--managed",
                "--batch",
                batch,
            ],
        )
        return cli.main()

    assert ingest(rejected["batch_id"]) == 1
    assert "did not pass the data quality gate" in capsys.readouterr().err
    assert sent == []
    assert ingest(accepted["batch_id"]) == 1
    assert store.results() == []
    live = True
    assert ingest(accepted["batch_id"]) == 0
    assert ingest(accepted["batch_id"]) == 0
    assert sent == ["A tree blocks the sidewalk. Email [redacted]."] * 2
    assert len(store.results()) == 1
    assert store.results()[0]["url"].startswith("urn:idea-finder:record:")

    dashboard = production_app().test_client()
    page = dashboard.get("/?lang=en")
    assert b"A tree blocks the sidewalk." in page.data
    assert b"example.invalid" not in page.data
    assert b'href="urn:' not in page.data
    metrics = dashboard.get("/metrics").data
    assert b"idea_finder_mlops_window_errors 1.0" in metrics
    assert b"idea_finder_data_quality_latest_duplicate_rejects 1.0" in metrics
