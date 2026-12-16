# Municipal Idea & Pain-Point Finder

OpenTechIL's Python tool collects public municipal records, classifies problems, proposed
solutions and existing initiatives, and presents the findings in a searchable dashboard.
It supports Hebrew and English source text.

## Quick start

Requires Python 3.11 or newer. From the repository root:

```sh
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or
`source .venv/bin/activate` on macOS/Linux, then run:

```sh
python -m pip install -e .
idea-finder --db data/demo.sqlite3 ingest --provider demo
idea-finder --db data/demo.sqlite3 serve
```

Open [the dashboard](http://127.0.0.1:8000). The bundled data is synthetic. The offline
classifier recognizes these four fixtures only. A first run reports three relevant records
and one irrelevant record. Running it again against the same database skips all four.
Filter by city, category and minimum potential, or search the summary and suggestion.

## Run with OpenAI and live public data

Copy `.env.example` to `.env` and fill in `OPENAI_API_KEY`. The default `OPENAI_MODEL`
is `gpt-4o-mini`. An alternative model must support Responses API Structured Outputs.
Environment variables take precedence over `.env`. The default database is
`data/ideas.sqlite3`, configurable with `IDEA_FINDER_DB` or the global `--db` flag.

```sh
idea-finder ingest --source sample --provider openai
idea-finder ingest --source nyc311 --provider openai --limit 25
idea-finder serve
idea-finder export > data/findings.json
```

Use `--file path/to/records.json` with the sample adapter to run the POC on a local JSON
array. Each record follows [the sample format](src/idea_finder/scrapers/sample.json):
source label, stable external ID, public HTTP(S) URL, publication timestamp, and source
text. Optional nonnegative `comments` and `likes` use null when unavailable. Only submit
cleared public records and remove names, contact information, and other identifiers first.

[NYC 311](https://data.cityofnewyork.us/resource/erm2-nwe9) exposes municipal complaints
through an official public endpoint. This adapter requests the ID, creation timestamp,
complaint type and descriptor. It links to the individual public API record and converts NYC
local timestamps to UTC. The dataset does not publish discussion or engagement information.
The adapter makes one request per scan for the latest 1–100 records, waits one second before
the request, and stops on HTTP 429. Observe the reported Retry-After before rerunning. A
[optional Socrata app token](https://dev.socrata.com/docs/app-tokens.html) can be configured
with `NYC_OPEN_DATA_APP_TOKEN`. Schedule scans at a cadence appropriate for the dataset,
which updates daily. This scan window is intended for recent findings. Busy periods can
produce more records than the window captures.

## Implementation

- `scrapers/` implements the `Source` protocol, whose `fetch(limit)` yields normalized
  `Post` records. To add a source, implement the protocol and wire it into the CLI.
  Select only fields needed for classification and links. Use a stable source name,
  stable IDs, canonical public URLs, and publication dates with timezone offsets.
  Confirm the publisher's collection and reuse rules before enabling the adapter.
- `analyzer.py` implements the replaceable `Analyzer` protocol. A provider declares a
  stable `name` and returns a validated `Analysis` from `analyze(text)`. To enable a new
  provider, implement the protocol and register it in the CLI. With OpenAI, the Pydantic
  schema constrains relevance, category, item type, city, score and optional technology
  suggestion. A null insight marks an irrelevant record. Potential is a model estimate,
  with a rubric from limited impact or feasibility to severe impact or strong opportunity.
- `storage.py` caches relevant and irrelevant decisions keyed by source and ID or source URL,
  within each provider/model. Reruns refresh engagement counts. Changing the provider/model
  creates a fresh analysis. Use a separate database for demo runs. SQLite WAL lets the
  dashboard read while a scan holds a write transaction during each classification. A
  failed record rolls back, and reruns resume from previously committed records. If the
  process dies after a provider accepts a request but before SQLite commits, the next scan
  can submit that record again. Reclassification after prompt changes requires a fresh
  database or a new provider cache name.
- `dashboard.py` is a read-only Flask UI. It serves on loopback and uses Flask's local
  development server. For a shared deployment, use a production WSGI server and configure
  access controls for your environment.

Raw text and author fields stay out of SQLite and JSON export. The OpenAI adapter masks
common contact patterns and instructs the model to omit identifying details. Pattern masking
cannot reliably identify names or addresses, so review new sources and example payloads
before sending them to a hosted model. Keep `.env` and `data/` local. The Israeli adapters below process an allowlisted municipal taxonomy and aggregate
counts. See the pilot report for classification quality and coverage.

## Development

```sh
python -m pip install -e '.[dev]'
ruff check .
ruff format --check .
mypy
pytest -q
```

CI runs the same checks and the offline CLI on Python 3.11 and 3.13. Tests use synthetic
records and mocked HTTP requests. See [LICENSE](LICENSE).

## Israeli pilot with local AI

Run Ollama locally with a downloaded model. Set `OLLAMA_MODEL` to a tag shown by
`ollama list`. Set `OLLAMA_BASE_URL` to the base URL of your server if it differs
from `http://127.0.0.1:11434`. The provider runs in JSON mode and strictly validates
the resulting object against the shared analysis schema before storing it.

```sh
ollama pull qwen2.5:3b
idea-finder --db data/israel-pilot.sqlite3 ingest --source telaviv106-sample --provider ollama --limit 24
idea-finder --db data/israel-pilot.sqlite3 export
idea-finder --db data/israel-pilot.sqlite3 serve
```

The [Tel Aviv-Yafo 106 Plus dataset](https://opendatasource.tel-aviv.gov.il/he/Pages/item.aspx?ids=128)
is a public, semicolon-delimited UTF-16 CSV published under the
[municipality's open-data terms](https://opendatasource.tel-aviv.gov.il/he/Pages/faq.aspx).
The adapter picks the first row with one counted service request per reviewed taxonomy label.
These are structured municipal service-request records. It passes only the municipality
and reviewed topic label to the model. The displayed source date uses the first day of the
recorded month because exact dates are unavailable. CSV links carry a row locator for the
downloaded edition. Row order can change across editions. The index is one-based and counts
the header. The [Hebrew pilot report](reports/israeli-pilot.he.md) records the observations
and limitations. The measured run used the locally available tag `qwen3:4b-instruct`.
Use `OLLAMA_MODEL=qwen3:4b-instruct` for that run if the same tag is installed.
Telegram, Reddit, and Facebook are outside this pilot.

### Official aggregate collection

The independent statistical collection command works without an AI provider. The Haifa adapter
requires Poppler's `pdftotext` (package `poppler-utils` on Debian/Ubuntu). It reads six reviewed
department series for 2022–2024 from table 14.42 in the
[Haifa infrastructure yearbook](https://opendata.haifa.muni.il/dataset/stat_infrastructures/resource/ea9d49cb-5e7e-4299-b5e4-0735019826c7),
published under ODbL. It is pinned to the 2025 edition. The Tel Aviv adapter streams the
official CSV, groups selected municipal classifications by month and district, and omits
cells below five requests. Counts represent selected service requests and cannot establish
unique incidents, unresolved cases, or comparative rates per resident.

```sh
idea-finder collect --sources haifa106,telaviv106
idea-finder export --evidence
idea-finder scheduler --sources haifa106,telaviv106 --interval 86400
```

Conditional requests use the publisher's ETag when available. A successful fetch replaces
its source snapshot atomically. An adapter failure preserves the prior snapshot and lets
other sources finish. The worker retries selected server errors and defers rate-limited
sources to a later scan. The Tel Aviv download was about 96 MB at verification.

## Evaluate Ollama models

From the repository root, with Ollama running and the model installed:

```bash
python -m idea_finder.evaluation --split pilot --model qwen3:4b-instruct \
  --fresh --output data/evaluation/pilot
python -m idea_finder.evaluation --split held-out --model qwen3:4b-instruct \
  --fresh --output data/evaluation/held-out
```

Repeat `--model` to compare installed models in one run. The defaults use
`OLLAMA_MODEL` and `OLLAMA_BASE_URL` when set. See `--help` for cache and fixture
paths. Each output directory contains `results.json` with case-level predictions
and `comparison.md` with a summary across models.

Use the pilot for development and reserve held-out for evaluation after the
prompt and configuration are fixed. Both fixtures freeze the 24 inputs and
reference decisions per split from the [pilot report](reports/israeli-pilot.he.md).
The checked-in input text was recovered from a newer publisher snapshot by
matching the report's row positions, labels and strata. Pilot preferred categories
use the report's rubric mapped to the current production category names.
All current labels have `ai_reference` provenance. Use `human_validated` only
after independent human validation. The evaluator scores each provenance
group separately.

A non-null category predicts relevance. Category accuracy uses true positives
as its denominator. JSON also includes end-to-end category accuracy over all
expected positives and metrics by stratum. Undefined ratios are `null`.
Invalid or failed model responses are recorded as errors, suppress metrics for
the affected label group, and cause a nonzero exit after reports are written.

The cache is split-specific and keyed by input hash, installed model digest,
server version, endpoint, prompt version and request template hash. Use
`--fresh` for comparable live timings. Latency measures successful sequential
classification calls, including model loading when it occurs, and throughput
uses their total duration. Memory is the highest sampled Ollama model allocation
after a successful live call, in bytes, when the server exposes it. Temporary
inference allocations and other processes are outside that measurement. Cached
calls have no performance samples. [Ollama running-model API](https://docs.ollama.com/api/ps)

## Internal developer platform

The [developer platform guide](infra/platform/README.md) covers local Compose
development and Kind staging, including setup, deployment, health, logs, and
SQLite backup and recovery through one CLI.

The [release engineering guide](infra/release/README.md) covers versioning,
dependency inventory, signing, and Argo CD staging and rollback.

## Deployment and operations

See the [architecture guide](docs/architecture.md) for the technology inventory, diagrams,
profile compatibility and production readiness gaps. The [final validation report](reports/final-validation.md)
records the local checks behind those findings.

Use the [operations guide](infra/OPERATIONS.md) for Docker Compose with Ollama, Prometheus and
Grafana, automated SQLite backups and recovery, and Ansible deployment to a Linux server.

Use the [performance and reliability guide](infra/performance/README.md) for local benchmarks,
fault drills, SLOs, and incident response. See the [technical report](reports/performance-reliability.md)
for measured results and their limits.

The [security assessment](reports/security-hardening.md) records the trust boundaries,
local security checks, and structured classification results.

The [Kubernetes deployment guide](infra/kubernetes/README.md) covers Helm and Argo CD.
The [distributed tracing guide](infra/tracing/README.md) covers OTLP, Jaeger and smoke tests.
The [PostgreSQL operations guide](infra/postgresql/README.md) covers the optional backend, migrations, deployment, monitoring and recovery.

The [Vault operations guide](infra/vault/README.md) covers opt-in secrets, deployment profiles, rotation and recovery.
The [Kafka streaming guide](infra/kafka/README.md) covers asynchronous analysis, Kafka deployment and recovery.
The [Terraform bootstrap guide](infra/terraform/README.md) covers local platform provisioning and separate development and staging state.
The [LocalStack guide](infra/localstack/README.md) covers opt-in local S3 backup and report storage, SQS events and IAM configuration.
See the [Kind verification report](reports/kubernetes-gitops.md) for observed rollout
and recovery behavior.

Use the [minimal deployment profiles](infra/resource-optimization/README.md) for low-resource
hosts. The [resource and cost report](reports/resource-optimization.md) compares Compose and
Kubernetes, with the tested limits and cost assumptions.

## Managed Ollama releases

The [MLOps runbook](infra/mlops/README.md) covers local evaluation, reviewed labels,
model promotion and rollback, and Prometheus and Grafana monitoring. See the
[local validation report](reports/mlops-pipeline.md) for measured Gemma results.

## Validate and archive source data

Import a local, UTF-8 JSON array in the [Post format](src/idea_finder/scrapers/sample.json).
This entry point runs separately from model inference and uses the existing app
database. The bundled example exercises the strict CI gate.

```sh
python -m idea_finder.data_quality src/idea_finder/scrapers/sample.json \
  --root data --db data/ideas.sqlite3 --gate --report reports/data-quality-local.json
```

Each import prints an aggregate report. An optional report path must be new.
Select the existing application database with `--db` or `IDEA_FINDER_DB`.
Choose a local `--root` outside Git when using another workspace or a mounted
deployment volume. Inputs must fit within 16 MiB per batch.

- `data/raw/<raw_sha256>.json` preserves the exact source bytes, including malformed
  inputs within the size limit. Restrict access to this directory and its backups.
- `data/processed/<batch_id>.json` contains the normalized, redacted rows. IDs and
  source names are replaced with hashes, original URLs are omitted, and timestamps
  are converted to UTC. Optional counts remain null when absent.
- `data/quarantine/<batch_id>.json` records reasons and one-based positions in the
  raw JSON array. A null position identifies an unreadable or malformed batch.
  Inspect the corresponding raw artifact to resolve a rejection, then import a new
  source file. Retain the prior batch as evidence.
- `validated_posts` holds the accepted payloads by batch and source row.
  `data_quality_batches` stores the transform version and artifact fingerprints
  alongside the aggregate report. Replaying identical bytes under the same
  transform leaves SQLite and the artifacts unchanged. Update the transform version
  when changes affect output. Back up the local artifacts separately from SQLite.

The importer keeps the first valid row per source ID or canonical URL within each
batch. Exact repetitions and conflicting rows are quarantined separately. Different
snapshots can contain the same real-world report. Placeholder, short, vague and
truncated texts are evaluated by deterministic rules. Ambiguous or missing
details are never filled in. Detected email addresses, handles, phone-like
sequences, URLs, supported street-address patterns and explicitly labeled names
are masked. Free-text redaction is best-effort and still needs access controls
and human scrutiny before broader use.

With `--gate`, exit code 2 means the batch has a format error, any quarantined
rows, or zero accepted rows. Valid rows still persist for inspection. Treat a
passing gate as a precondition before using a batch downstream. The existing
scrapers and inference paths continue to use their own entry points. The
`idea_finder_data_quality_*` metrics and Idea Finder Grafana panels show the latest
distinct import and its quarantine counts.

See the [measured validation report](reports/data-quality.md). The held-out
model labels remain AI references pending human review.

## Launch and validate the integrated stack

From the repository root, with Docker Compose, Python and curl installed:

```sh
infra/smoke.sh --build
```

This starts a disposable Compose project with loopback ports, loads synthetic
data, checks service isolation and monitoring, and restores a SQLite snapshot.
The script removes the temporary project on exit. For persistent deployment
follow the [operations guide](infra/OPERATIONS.md).

To classify an imported clean batch, use its report's batch ID and the same
application database:

```sh
idea-finder --db data/ideas.sqlite3 ingest --provider ollama --managed --batch "$BATCH_ID"
```

This requires a promoted general-profile Ollama assessment. The command enforces
the data gate again before opening the inference path. For batches beyond the
per-invocation limit, use `--limit` and `--offset` to process successive pages.
The current live model assessments failed the quality thresholds. The integrated
managed path is verified with synthetic model responses.

[Architecture decisions](docs/adr/) · [מדריך למפתח התשתית](docs/architecture.he.md) ·
[Integration results](reports/system-integration.md)

## Local GitOps delivery

Use the [Argo CD delivery runbook](infra/kubernetes/argocd/delivery/README.md)
to exercise staging validation, gated Git promotion, self-healing, and rollback
in the existing Kind cluster. See the [reconciliation report](reports/gitops-automation.md)
for measured results and local-environment limits.
