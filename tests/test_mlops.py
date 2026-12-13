import json
from pathlib import Path

import httpx
import pytest

from idea_finder.analyzer import OllamaAnalyzer
from idea_finder.evaluation import Dataset, digest
from idea_finder.mlops import ManagedAnalyzer, assess, correct, deploy, review_labels
from idea_finder.mlops_registry import Registry
from idea_finder.operations import production_app


def test_managed_lifecycle_and_metrics(tmp_path, monkeypatch):
    registry = Registry(tmp_path / "mlops.sqlite3")
    fixture = Dataset.model_validate_json(Path("evaluation/held-out.json").read_bytes())
    expected = {case.text: case.expected_category for case in fixture.cases}
    model_digest = "a" * 64

    def ollama(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "test"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "local:test", "digest": model_digest}]}
            )
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"digest": model_digest, "size": 100}]})
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        text = json.loads(payload["messages"][1]["content"])["source_text"]
        category = expected.get(text) if payload["options"]["seed"] != 3 else None
        insight = (
            {
                "category": category,
                "city": None,
                "item_type": "Problem or complaint",
                "summary": "Fixture output",
                "potential": 1,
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

    with httpx.Client(transport=httpx.MockTransport(ollama)) as client:

        def evaluate(seed, dataset=fixture):
            analyzer = OllamaAnalyzer(
                client, "http://ollama", "local:test", pilot=True, options={"seed": seed}
            )
            return assess(registry, dataset, analyzer, pilot=True, cache=tmp_path / "cache")

        first = evaluate(1)
        assert deploy(registry, first) == first
        wrong = evaluate(3)
        with pytest.raises(ValueError, match="regressed"):
            deploy(registry, wrong)

        # Correct both relevance classes, preserving the original dataset and source row IDs.
        relevant = next(case for case in fixture.cases if case.expected_category is not None)
        irrelevant = next(case for case in fixture.cases if case.expected_category is None)
        revised = correct(fixture, relevant.source_row, relevant.expected_category, False)
        revised = correct(revised, irrelevant.source_row, None, False)
        assert fixture != revised
        candidate = evaluate(2, revised)
        with pytest.raises(ValueError, match="same dataset"):
            deploy(registry, candidate)
        baseline = evaluate(1, revised)
        assert deploy(registry, candidate, baseline) == candidate
        with registry.connect(read_only=True) as conn:
            assert registry.assessment(conn, candidate)["dataset_digest"] == digest(
                revised.model_dump(mode="json")
            )

        managed = ManagedAnalyzer(registry, client, "http://ollama", pilot=True)
        for _ in range(20):
            assert managed.analyze("z" * 300).insight is None
        monkeypatch.setenv("IDEA_FINDER_DB", str(tmp_path / "ideas.sqlite3"))
        metrics = production_app().test_client().get("/metrics")
        assert metrics.status_code == 200
        assert b"idea_finder_mlops_drift_alert 1.0" in metrics.data
        assert b"idea_finder_mlops_evaluation_human_validated_f1 1.0" in metrics.data
        model_digest = "b" * 64
        with pytest.raises(ValueError, match="differs"):
            managed.analyze("other input")
        assert registry.snapshot()["window_errors"] == 1
        assert deploy(registry, None) == first
        assert "drift" not in registry.snapshot()


def test_review_resumes_and_finalizes_explicit_decisions(tmp_path, monkeypatch):
    source = tmp_path / "fixture.json"
    checkpoint = tmp_path / "checkpoint.json"
    output = tmp_path / "reviewed.json"
    fixture = Dataset.model_validate_json(Path("evaluation/held-out.json").read_bytes())
    first, second = fixture.cases[:2]
    fixture = fixture.model_copy(
        update={
            "cases": [
                first.model_copy(update={"text": "Synthetic example 1"}),
                second.model_copy(update={"text": "Synthetic example 2"}),
            ],
        }
    )
    source.write_text(fixture.model_dump_json())
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter(["", "k", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert review_labels(source, output, checkpoint) is False
    assert not output.exists()
    assert json.loads(checkpoint.read_text())["decisions"] == {str(first.source_row): "k"}

    answers = iter(["a", "finalize"])
    assert review_labels(source, output, checkpoint) is True
    reviewed = Dataset.model_validate_json(output.read_bytes())
    assert all(case.label_provenance == "human_validated" for case in reviewed.cases)
    assert reviewed.cases[0].expected_category == first.expected_category
    assert reviewed.cases[1].stratum == "ambiguous"
    assert reviewed.cases[1].expected_category is None
    assert Dataset.model_validate_json(source.read_bytes()) == fixture
