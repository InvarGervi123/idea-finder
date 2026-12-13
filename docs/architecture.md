# Idea Finder architecture

Compose runs the local stack. Helm packages equivalent workloads for Kubernetes.
Both use the same application image, SQLite schema, health endpoints and metrics.

```mermaid
flowchart LR
    subgraph inputs["Inputs and operators"]
        snapshot["Local Post JSON snapshot"]
        publisher["Municipal feeds and aggregate publications"]
        reviewer["Human reviewer"]
        browser["Dashboard browser"]
    end
    subgraph application["Python application and operational commands"]
        quality["Data quality CLI"]
        adapters["Direct source adapters"]
        collection["Aggregate collection"]
        ingest["Ingestion CLI"]
        evaluation["Offline evaluation and promotion gate"]
        web["Gunicorn and Flask"]
        recovery["Backup and recovery tools"]
    end
    subgraph state["Local and recovery state"]
        artifacts["Restricted raw, processed and quarantine artifacts"]
        appDb["App SQLite: validated posts, results, evidence"]
        modelDb["Model registry SQLite"]
        fixtures["Versioned evaluation fixtures"]
        backupStore["External app database and deployment configuration"]
    end
    subgraph services["Inference and monitoring"]
        ollama["Local Ollama"]
        openAi["Optional OpenAI API"]
        prometheus["Prometheus"]
        grafana["Grafana"]
    end
    snapshot --> quality
    quality --> artifacts
    quality --> appDb
    publisher --> adapters
    publisher --> collection
    collection --> appDb
    adapters --> ingest
    appDb -->|"Batch gate and redacted rows"| ingest
    modelDb -->|"Active managed model and prompt"| ingest
    ingest -->|"Local inference"| ollama
    ingest -.->|"Optional direct provider"| openAi
    ingest -->|"Classifications"| appDb
    ingest -->|"Managed inference observations"| modelDb
    reviewer -->|"Explicit decisions"| fixtures
    fixtures --> evaluation
    evaluation -->|"Fresh assessment requests"| ollama
    evaluation -->|"Assessment and gated promotion"| modelDb
    browser <-->|"HTTP"| web
    appDb --> web
    modelDb -->|"Model telemetry"| web
    prometheus -->|"Scrape /metrics"| web
    grafana -->|"Query metrics"| prometheus
    appDb <-->|"Snapshot and offline restore"| recovery
    recovery <-->|"Publish or select generation"| backupStore
```

The data-quality CLI archives exact input bytes and commits the quality report and
redacted rows in one database transaction. The strict gate requires a nonempty
valid batch with zero rejects. The batch ID binds the transform version to the
bytes. The offline evaluator runs independent fixtures and versions the Ollama
manifest, prompts, settings, metrics and provenance in a local registry.

Managed batch ingestion applies the existing data gate, then resolves a promoted
general-profile model. It sends processed text to Ollama and stores results under
an internal identifier. The dashboard suppresses private source links. The direct
adapters retain their existing ingestion paths, while aggregate collection writes
official statistics directly to the evidence table. Both remain useful for sources
outside the local Post JSON importer.

## Components and tradeoffs

| Component | Purpose and connections | Without it | Need, alternative and costs | Evidence |
| --- | --- | --- | --- | --- |
| Post adapters and 106 collectors | Translate external schemas into records for inference or official aggregates for SQLite | Data must be imported manually and official aggregates go stale | Needed for live feeds. Manual JSON is simpler for replay. Each new feed adds schema and privacy review | Existing source parser and fixture tests |
| Raw, processed and quarantine files | Preserve bytes, redaction, row references and hashes for audit and replay | Rejections and transformations are difficult to investigate | Needed for controlled batch ingestion. Object storage can isolate the failure domain at higher operational cost. Raw files require restricted access | Prior mixed batch accepted 5 and quarantined 9 |
| App SQLite | Stores validated rows, classifications and evidence on the app volume | Durable state, deduplication and dashboard reads fail | Needed now. A server database could support more writers and replicas but adds management and migration | Compose restore preserved four quality rows and three demo findings |
| Ollama and provider adapters | Local structured inference powers evaluation and managed runs. Optional OpenAI supports direct inference | Managed inference pauses while existing views and aggregate collection remain available | Needed for the local model path. External inference changes privacy, cost and availability | Both installed models completed 24 calls in the prior quality test |
| Evaluator and registry | Version fixtures and releases, apply gates, track drift and support model rollback | Managed inference has no verified active version | Needed for model changes. A hosted registry adds credentials and service overhead. A separate local database requires backup coordination | Both installed models failed live relevance gates. Synthetic promotion and rollback passed |
| Human review | Produces explicit confirmations and corrections in a reviewed fixture | AI references remain provisional | Needed before reporting human-reviewed quality. Automated suggestions cannot verify labels | All 24 decisions are pending |
| Flask and Gunicorn | Serve Hebrew and English views, probes and metrics from local state | Operators can import data, but users lose the browser interface | Needed for interactive use. Static exports are smaller but lose filtering and freshness. Workers cost memory | Compose dashboard and runtime isolation passed |
| Prometheus and Grafana | Scrape and plot HTTP, data-quality and model metrics | Operators rely on logs and ad hoc inspection | Useful for monitored deployments. Minimal profiles defer both. Logs cost less but lose time-series visibility | Compose queried four accepted rows through Grafana's Prometheus proxy |
| Compose and Ansible | Wire single-host services. Ansible stages secrets, configuration and timers | Manual deployment is harder to repeat reliably | Compose is the current local default. Ansible is useful for repeated Linux installs and adds host and credential setup | Compose smoke and local Ansible syntax checks |
| Kubernetes, Helm and Argo CD templates | Package cluster workloads, policies and optional reconciliation | Compose still runs on one machine | Cluster option for orchestration and future scaling. Control plane and storage add overhead. App remains singleton | See the Kind results in the integration report |
| CI and security boundaries | Repeat checks and control workload privileges, access and exposure | Regressions and policy drift are easier to ship | Needed for releases. Local-only checks are cheaper but easier to skip. Scanner verdicts depend on advisory availability | See CI and security verification in the integration report |
| Backup, recovery and Terraform | Preserve the app database and config, choose a verified generation and rehearse replacement | A container restart cannot bring back a lost volume | Needed for state. Offline copies interrupt writers. Terraform provisions disposable Kind for recovery rehearsals | Compose restore and local drill metrics in the integration report |

See the [integration results](../reports/system-integration.md), [decisions](adr/),
and [Hebrew guide](architecture.he.md).
