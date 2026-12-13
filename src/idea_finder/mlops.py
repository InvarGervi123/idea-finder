"""Evaluate, promote and monitor local Ollama classifiers."""

import argparse
import json
import logging
import os
import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any, get_args

import httpx
from pydantic import BaseModel, ConfigDict, Field

from idea_finder.analyzer import OllamaAnalyzer, redact_contacts
from idea_finder.evaluation import Case, Dataset, digest, evaluate, get_api, write_json
from idea_finder.mlops_registry import Registry, input_bucket, registry_path
from idea_finder.models import Analysis, Category

FLOORS = {"accuracy": 0.75, "f1": 0.75, "end_to_end_category_accuracy": 0.65}
MAX_DROP = 0.05


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    temperature: float = Field(default=0, ge=0, le=1)
    num_predict: int = Field(default=900, ge=1, le=4096)
    num_ctx: int = Field(default=4096, ge=2048, le=32768)
    seed: int = Field(default=42, ge=0, le=2**31 - 1)


def identity(analyzer: OllamaAnalyzer) -> dict[str, str]:
    base = analyzer.endpoint.removesuffix("/api/chat")
    version = get_api(analyzer.client, base + "/api/version").json()["version"]
    tags = get_api(analyzer.client, base + "/api/tags").json()["models"]
    model_digest = next((tag["digest"] for tag in tags if tag["name"] == analyzer.model), None)
    if not model_digest:
        raise ValueError(f"Ollama model {analyzer.model!r} is not installed.")
    return {"digest": model_digest, "server_version": version}


def assess(
    registry: Registry,
    dataset: Dataset,
    analyzer: OllamaAnalyzer,
    *,
    pilot: bool,
    cache: Path,
) -> str:
    model = identity(analyzer)
    run = evaluate(dataset, analyzer, model["digest"], model["server_version"], cache, fresh=True)
    if identity(analyzer) != model:
        raise ValueError("Ollama model or server changed during evaluation.")
    version = {
        "model": analyzer.model,
        **model,
        "pilot": pilot,
        "template": analyzer.request_payload(""),
    }
    fixture = dataset.model_dump(mode="json")
    entry = {
        "schema_version": 1,
        "created_at": datetime.now(UTC).isoformat(),
        "version": version,
        "dataset_digest": digest(fixture),
        "dataset": fixture,
        "reference": dict(
            Counter(input_bucket(redact_contacts(case.text)) for case in dataset.cases)
        ),
        "run": run,
    }
    identifier = digest(entry)
    with registry.connect() as conn:
        conn.execute("INSERT INTO assessments VALUES (?, ?)", (identifier, json.dumps(entry)))
    return identifier


def gate(entry: dict[str, Any], baseline: dict[str, Any] | None = None) -> list[str]:
    if entry["dataset"]["split"] != "held-out":
        return ["Promotion requires a held-out assessment."]
    if baseline and entry["dataset_digest"] != baseline["dataset_digest"]:
        return ["Evaluate the active version on the same dataset before comparing."]
    perf = entry["run"]["performance"]
    if (
        perf["cache_hits"]
        or perf["failed_live_calls"]
        or perf["successful_live_calls"] != len(entry["dataset"]["cases"])
        or not perf["model_memory_samples"]
    ):
        return ["Promotion requires a complete live run with sampled memory."]

    problems = []
    groups = entry["run"]["label_groups"]
    if not groups:
        return ["Assessment has no scored cases."]
    for provenance, group in groups.items():
        metrics = group["metrics"]
        if group["errors"] or metrics is None:
            problems.append(f"{provenance} has unscored cases.")
            continue
        previous = baseline["run"]["label_groups"][provenance]["metrics"] if baseline else None
        for key, floor in FLOORS.items():
            value = metrics[key]
            if value is None or value < floor:
                problems.append(f"{provenance} {key} is missing or below {floor:.2f}.")
            if (
                previous
                and previous[key] is not None
                and (value is None or previous[key] - value > MAX_DROP + 1e-12)
            ):
                problems.append(f"{provenance} {key} regressed by more than {MAX_DROP:.2f}.")
    return problems


def deploy(registry: Registry, identifier: str | None, baseline_id: str | None = None) -> str:
    with registry.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        active = registry.active(conn)
        if identifier is None:
            previous = conn.execute(
                "SELECT id FROM deployments WHERE id != ? ORDER BY sequence DESC LIMIT 1",
                (active,),
            ).fetchone()
            if previous is None:
                raise ValueError("There is no prior deployment to roll back to.")
            identifier = str(previous[0])
            action = "rollback"
        else:
            entry = registry.assessment(conn, identifier)
            baseline = registry.assessment(conn, baseline_id or active) if active else None
            if baseline:
                deployed = registry.assessment(conn, str(active))
                if baseline["version"] != deployed["version"]:
                    raise ValueError(
                        "Baseline must use the active model and inference configuration."
                    )
                performance = baseline["run"]["performance"]
                if (
                    performance["failed_live_calls"]
                    or performance["cache_hits"]
                    or performance["successful_live_calls"] != len(baseline["dataset"]["cases"])
                ):
                    raise ValueError("Baseline must be a complete live evaluation.")
            elif baseline_id:
                raise ValueError("There is no active deployment to rebaseline.")
            problems = gate(entry, baseline)
            if problems:
                raise ValueError(" ".join(problems))
            if identifier == active:
                return identifier
            action = "promote"
        conn.execute("INSERT INTO deployments(id, action) VALUES (?, ?)", (identifier, action))
    return identifier


def correct(
    dataset: Dataset, source_row: int, category: Category | None, ambiguous: bool
) -> Dataset:
    cases = dataset.model_dump()["cases"]
    for index, case in enumerate(dataset.cases):
        if case.source_row == source_row:
            cases[index] = Case.model_validate(
                {
                    **case.model_dump(),
                    "expected_category": category,
                    "stratum": "relevant"
                    if category
                    else "ambiguous"
                    if ambiguous
                    else "information",
                    "label_provenance": "human_validated",
                }
            ).model_dump()
            return Dataset.model_validate({**dataset.model_dump(), "cases": cases})
    raise ValueError(f"Unknown source row {source_row}.")


class LabelReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    fixture_digest: str
    decisions: dict[int, str] = Field(default_factory=dict)


def review_labels(source: Path, output: Path, checkpoint: Path) -> bool:
    if len({path.resolve() for path in (source, output, checkpoint)}) != 3:
        raise ValueError("Fixture, reviewed output and checkpoint must be distinct paths.")
    if output.exists():
        raise ValueError(f"Reviewed output already exists: {output}")
    if not sys.stdin.isatty():
        raise ValueError("Label review requires a human reviewer at an interactive terminal.")

    dataset = Dataset.model_validate_json(source.read_bytes())
    fixture_hash = digest(dataset.model_dump(mode="json"))
    review = (
        LabelReview.model_validate_json(checkpoint.read_bytes())
        if checkpoint.exists()
        else LabelReview(fixture_digest=fixture_hash)
    )
    choices: dict[str, Category] = {
        str(index): category for index, category in enumerate(get_args(Category), 1)
    }
    actions = {"k", "i", "a"} | choices.keys()
    source_rows = {case.source_row for case in dataset.cases}
    if (
        review.fixture_digest != fixture_hash
        or review.decisions.keys() - source_rows
        or set(review.decisions.values()) - actions
    ):
        raise ValueError(
            "Review checkpoint does not match this fixture or contains invalid choices."
        )

    print("Review each record for an explicit municipal problem or need.")
    print("k Keep the reference label | i Irrelevant (information) | a Irrelevant (ambiguous)")
    print(" | ".join(f"{key} {category}" for key, category in choices.items()))
    print("q Pause and save progress. Blank answers never accept a label.")
    for index, case in enumerate(dataset.cases, 1):
        if case.source_row in review.decisions:
            continue
        reference = case.expected_category or case.stratum
        print(f"\n{index}/{len(dataset.cases)}  Source row {case.source_row}")
        print(f"{case.text}\nReference ({case.label_provenance}) — {reference}")
        while True:
            try:
                action = input("Decision: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                action = "q"
            if action == "q":
                print(f"\nReview paused at {len(review.decisions)}/{len(dataset.cases)} records.")
                return False
            if action in actions:
                break
            print("Enter k, i, a, a category number, or q.")
        review.decisions[case.source_row] = action
        write_json(checkpoint, review.model_dump(mode="json"))

    confirmation = f"Finalize all {len(dataset.cases)} human decisions? Type 'finalize': "
    try:
        if input(confirmation).strip() != "finalize":
            return False
    except (EOFError, KeyboardInterrupt):
        return False

    corrected = dataset
    for case in dataset.cases:
        action = review.decisions[case.source_row]
        category = case.expected_category if action == "k" else choices.get(action)
        ambiguous = action == "a" or (action == "k" and case.stratum == "ambiguous")
        corrected = correct(corrected, case.source_row, category, ambiguous)
    with output.open("x", encoding="utf-8") as stream:
        stream.write(corrected.model_dump_json(indent=2) + "\n")
    print(f"Wrote {len(corrected.cases)} reviewed labels to {output}.")
    return True


class ManagedAnalyzer:
    def __init__(
        self, registry: Registry, client: httpx.Client, endpoint: str, *, pilot: bool
    ) -> None:
        self.registry = registry
        with registry.connect(read_only=True) as conn:
            self.identifier = registry.active(conn)
            if self.identifier is None:
                raise ValueError("No promoted Ollama assessment.")
            entry = registry.assessment(conn, self.identifier)
        version = entry["version"]
        if version["pilot"] != pilot:
            raise ValueError("The promoted prompt profile does not match the ingestion source.")
        template = version["template"]
        self.analyzer = OllamaAnalyzer(
            client,
            endpoint,
            version["model"],
            pilot=pilot,
            options=template["options"],
            instructions=template["messages"][0]["content"],
        )
        self.expected_identity = {key: version[key] for key in ("digest", "server_version")}
        if self.analyzer.request_payload("") != version["template"]:
            raise ValueError("Deployed request template differs from the promoted revision.")
        self.verify()
        self.name = f"ollama:managed:{digest(version)}"

    def verify(self) -> None:
        if identity(self.analyzer) != self.expected_identity:
            raise ValueError("Installed model or server differs from the promoted revision.")

    def analyze(self, text: str) -> Analysis:
        started = perf_counter()
        failed = True
        try:
            self.verify()
            started = perf_counter()
            result = self.analyzer.analyze(text)
            elapsed = perf_counter() - started
            self.verify()
            failed = False
            return result
        finally:
            try:
                self.registry.observe(
                    str(self.identifier),
                    input_bucket(redact_contacts(text)),
                    elapsed if not failed else perf_counter() - started,
                    failed,
                )
            except sqlite3.Error as exc:
                logging.getLogger(__name__).warning(
                    "MLOps observation failed: %s", type(exc).__name__
                )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--registry",
        type=Path,
        default=registry_path(Path(os.getenv("IDEA_FINDER_DB") or "data/ideas.sqlite3")),
    )
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("evaluate")
    check.add_argument("--dataset", type=Path, required=True)
    check.add_argument("--model", required=True)
    check.add_argument("--endpoint", default=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"))
    check.add_argument("--profile", choices=("106", "general"), default="106")
    check.add_argument("--options", type=Path, help="JSON Ollama inference settings")
    check.add_argument("--prompt", type=Path, help="Complete UTF-8 system instructions")
    check.add_argument("--cache", type=Path, default=Path("data/mlops-cache"))
    promote = commands.add_parser("promote")
    promote.add_argument("id")
    promote.add_argument(
        "--baseline", help="Active version freshly assessed on the candidate dataset"
    )
    commands.add_parser("rollback")
    commands.add_parser("status")
    show = commands.add_parser("show")
    show.add_argument("id")
    review = commands.add_parser("review", help="Review all labels interactively")
    review.add_argument("--dataset", type=Path, required=True)
    review.add_argument("--output", type=Path, required=True)
    review.add_argument("--checkpoint", type=Path, required=True)
    correction = commands.add_parser("correct")
    correction.add_argument("--dataset", type=Path, required=True)
    correction.add_argument("--output", type=Path, required=True)
    correction.add_argument("--source-row", type=int, required=True)
    label = correction.add_mutually_exclusive_group(required=True)
    label.add_argument("--category", choices=get_args(Category))
    label.add_argument("--irrelevant", choices=("information", "ambiguous"))

    args = parser.parse_args(argv)
    registry = Registry(args.registry)
    try:
        if args.command in {"evaluate", "correct"}:
            dataset = Dataset.model_validate_json(args.dataset.read_bytes())
        if args.command == "evaluate":
            options = (
                Options.model_validate_json(args.options.read_bytes())
                if args.options
                else Options()
            )
            model = args.model if ":" in args.model.rsplit("/", 1)[-1] else args.model + ":latest"
            pilot = args.profile == "106"
            instructions = args.prompt.read_text(encoding="utf-8") if args.prompt else None
            if instructions is not None and not instructions.strip():
                raise ValueError("System instructions cannot be empty.")
            with httpx.Client(timeout=httpx.Timeout(120, connect=10)) as client:
                analyzer = OllamaAnalyzer(
                    client,
                    args.endpoint,
                    model,
                    pilot=pilot,
                    options=options.model_dump(),
                    instructions=instructions,
                )
                print(assess(registry, dataset, analyzer, pilot=pilot, cache=args.cache))
        elif args.command == "review":
            return 0 if review_labels(args.dataset, args.output, args.checkpoint) else 2
        elif args.command == "correct":
            corrected = correct(
                dataset, args.source_row, args.category, args.irrelevant == "ambiguous"
            )
            with args.output.open("x", encoding="utf-8") as output:
                output.write(corrected.model_dump_json(indent=2) + "\n")
        elif args.command == "promote":
            print(deploy(registry, args.id, args.baseline))
        elif args.command == "rollback":
            print(deploy(registry, None))
        else:
            with registry.connect(read_only=True) as conn:
                if args.command == "show":
                    print(
                        json.dumps(registry.assessment(conn, args.id), ensure_ascii=False, indent=2)
                    )
                else:
                    print(
                        json.dumps(
                            {"active": registry.active(conn), "metrics": registry.snapshot()}
                        )
                    )
    except (httpx.HTTPError, OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"MLOps operation failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
