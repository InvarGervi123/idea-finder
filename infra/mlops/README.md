# Local Ollama model operations

Use the MLOps CLI from the repository root. It reuses the existing Ollama adapter,
evaluation fixtures, scoring, and performance instrumentation. It stores frozen
assessments and deployment history in SQLite and requires no additional service.
Set `OLLAMA_BASE_URL` in the process environment if the server is elsewhere.

## Evaluate a candidate

```sh
python -m idea_finder.mlops evaluate --dataset evaluation/held-out.json --model gemma3:1b
python -m idea_finder.mlops show "$CANDIDATE_ID"
```

Use the pilot split for prompt development. Use the held-out split once the
candidate settings are fixed. The default `--profile 106` uses the municipal
106 prompt for `telaviv106-sample`. The `general` profile is for the other ingestion
sources and needs a representative held-out dataset in the evaluator's format.
The profile constrains managed ingestion to the configured source family.

The evaluation command prints an assessment ID and always makes live calls.
`--options` accepts a JSON file with `temperature`, `num_predict`, `num_ctx`, and
`seed`. Defaults are 0, 900, 4096, and 42 respectively. `--prompt` accepts full
UTF-8 system instructions. The Ollama JSON schema still constrains the response.
Record and review candidate prompt and options files alongside the fixture revision.

An assessment preserves the installed model tag and manifest digest, Ollama server
version, complete request template including the system prompt, JSON schema and
inference options, canonical dataset digest and snapshot, anonymized input
distribution, predictions, metrics, and UTC timestamp. Preserve the exact Ollama
model blobs and tag independently. Registry backup contains metadata and evaluation
evidence. It does not contain model weights. Hardware, server environment,
concurrency, model residency and software changes can affect reproducibility,
so record them separately alongside performance measurements.

## Correct a label

Inspect the source row and have a reviewer choose the expected label. Use a new
output path and review the diff before using it as a new evaluation version.

```sh
python -m idea_finder.mlops correct --dataset evaluation/held-out.json \
  --output data/held-out-reviewed.json --source-row "$SOURCE_ROW" \
  --category 'Transport & parking'
```

Use `--irrelevant information` or `--irrelevant ambiguous` for negative labels.
Corrected rows become `human_validated`. Keep representative positive and negative
examples in both provenance groups when both are present. A group without positive
cases cannot establish the category accuracy floor. This workflow changes reference
labels for evaluation. Previously stored ingestion results retain their recorded
prediction and provider.

## Review the full held-out set

Run this from an interactive terminal. A reviewer should read each original Hebrew
record and explicitly keep its reference, change its category, or mark it irrelevant
as informational or ambiguous. Model predictions are hidden during review.

```sh
.venv/bin/python -m idea_finder.mlops review \
  --dataset evaluation/held-out.json \
  --checkpoint data/held-out-review-progress.json \
  --output data/held-out-reviewed.json
```

Use one reviewer process per checkpoint. Type `q` or press Ctrl+C to pause. Repeat
the same command to resume. The checkpoint stores explicit choices against the
original dataset digest. The output is written only after all 24 records have a
decision and the reviewer types `finalize`. Both confirmed and corrected decisions
then carry `human_validated`. The original fixture stays intact. Keep the completed
checkpoint as an audit artifact and hand off the reviewed JSON for evaluation.

Run both installed models against that exact reviewed file with the default 106
prompt and settings. Point each command at the local Ollama server that has the
specified model installed. Record both returned IDs in the same registry.

```sh
python -m idea_finder.mlops evaluate --dataset data/held-out-reviewed.json --model qwen3:4b-instruct
python -m idea_finder.mlops evaluate --dataset data/held-out-reviewed.json --model gemma3:1b
```

Compare the `human_validated` group and live measurements. Use the existing
promotion command for the selected candidate only if it meets the gates below.
If a release is already active, its comparison assessment must use the reviewed
dataset too.

## Promote and roll back

```sh
python -m idea_finder.mlops promote "$CANDIDATE_ID"
python -m idea_finder.mlops status
idea-finder ingest --source telaviv106-sample --provider ollama --managed
python -m idea_finder.mlops rollback
```

The promotion gate requires a complete uncached held-out run, zero inference errors,
and at least one model memory sample. Each label provenance group needs accuracy
and F1 of at least 0.75 and end-to-end category accuracy of at least 0.65. The latter
is the fraction of reference-relevant cases for which the predicted category is
correct, counting missed relevant cases as incorrect. With an active assessment,
the gate also rejects drops greater than 0.05 in any of those three metrics on
the same dataset revision. The thresholds are repository policy in
`src/idea_finder/mlops.py`. Review them against human-validated data before using
them for an operational release.

For a corrected dataset, run a fresh evaluation of the active model, prompt and
settings on that dataset. Pass its ID with `promote "$CANDIDATE_ID" --baseline "$ACTIVE_RUN_ID"`.
Keep the active and candidate tags installed. Managed ingestion checks the installed
manifest digest and server version around inference, so a retagged model or an
Ollama upgrade requires re-evaluation. Avoid changing the model store during an
evaluation or ingestion run. Endpoint identity comes from the trusted local Ollama
API.

Promotion switches subsequent managed ingestion invocations atomically. Stop or
drain any active ingestion invocation when an immediate cutover is required.
Rollback selects the prior distinct deployment, so a second rollback can return
to the just-replaced deployment. Verify `status` after each change. Rollback
changes future inference and keeps previously written rows. Results are deduplicated
per model and request-template identity. Existing classifications under other
identities may remain visible in the dashboard.

The registry defaults to `mlops.sqlite3` beside `IDEA_FINDER_DB`. Set
`IDEA_FINDER_MLOPS_REGISTRY` consistently for ingestion and dashboard processes
to override it. Compose and Helm can use the default sibling path on the existing
app volume. In Compose, run the MLOps CLI and managed ingestion from the app
container with `docker compose exec app ...`. Copy candidate files into the writable
app volume and pass their container paths. Pass a cache path on that volume or
under `/tmp` with `evaluate --cache` in a read-only container. The bundled HTTP
and aggregate collection paths continue to run as before.

Restrict write access to the registry and fixture/assessment artifacts to trusted
operators. They contain evaluation input text and may contain sensitive data if
private fixtures are used. Include the registry in backups separately from the
application database, for example with SQLite's online `.backup` command.
Verify the copy with `PRAGMA integrity_check` and rehearse restoration offline.
Stop all writers before restoring. Then verify the active ID, installed model and
server version, and the next ingestion run.

## Monitoring and CI

The existing app `/metrics` endpoint exposes `idea_finder_mlops_*` gauges to
Prometheus. The existing Idea Finder dashboard in both Compose and Helm graphs
held-out quality, evaluation latency, throughput and model allocation, as well as
recent managed attempts, errors, latency and input drift. Registry read failures
emit `idea_finder_mlops_registry_readable 0`. A missing registry is valid for
unmanaged deployments and has no model metrics.

The most recent 200 managed inference attempts across the installation are stored
as coarse feature buckets, durations and failure flags. The active assessment's
attempts are compared with its fixture using total variation distance over joint
text-length and Hebrew-presence buckets after contact redaction. Drift gauges
appear after 20 active-assessment attempts and flag scores at or above 0.25.
Repeated records skipped by ingestion do not contribute. The window is count-based
and can persist through quiet periods. A drift flag calls for sample and label
review. It can reflect a source mix shift, and it does not directly measure quality
loss. Live accuracy and F1 require fresh reviewed labels.

CI runs deterministic lifecycle and monitoring checks with an in-process Ollama
substitute, including rejected regressions, rebaselining, rollback, model-digest
mismatch, and the scraped metrics. Live evaluation remains an explicit release step.
See the [measured results](../../reports/mlops-pipeline.md).
