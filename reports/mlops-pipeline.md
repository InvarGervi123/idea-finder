# Local Ollama MLOps validation

A live run on December 13, 2026 evaluated the installed `gemma3:1b` on all 24
held-out Tel Aviv 106 fixture records using Ollama 0.40.19 and the 106 pilot system
prompt. The local host used CPU inference on an Intel Core i7-1165G7. The run sent
requests sequentially at temperature 0, context 4096, a 900-token prediction cap,
and seed 42. An earlier comparison on the same server had already loaded the
model, so the following measurements do not characterize cold starts.

| Measure | Observed |
| --- | ---: |
| Successful live calls / total | 24 / 24 |
| Relevance accuracy | 33.33% |
| Relevance F1 | 50.00% |
| End-to-end category accuracy | 12.50% |
| False positives / false negatives | 16 / 0 |
| Mean inference request latency | 3.125 s |
| Median inference request latency | 3.143 s |
| Sequential inference throughput | 0.320 records/s |
| Maximum sampled Ollama model allocation | 883,173,621 bytes (842.26 MiB) |
| Model allocation samples | 24 |

The promotion command rejected the assessment on all three quality metrics.
Status confirmed the registry had no active deployment. The model marked all 24
records as relevant. One of eight reference-relevant cases received the expected
category. The 24 reference labels are AI-generated and indicate performance on
this fixture. They do not establish performance on human-reviewed or production
traffic. The positive promotion, rollback, drift and metrics paths were exercised
with deterministic synthetic responses. No real model was promoted.

Latency measures successful adapter calls. Throughput divides successful calls by
their summed duration and excludes registry, evaluation reporting and memory polling.
Memory is Ollama's reported loaded-model allocation sampled after each call. It is
not total process or container resident memory or a continuous peak. This run does
not estimate tail latency, concurrent capacity, or cold-start cost.

| Artifact | SHA-256 |
| --- | --- |
| Registry assessment | `83b4db81702d7d6bc526547ec9877095434f197286043261678722b63e98cebf` |
| Canonical held-out dataset | `5ec5fef2322e239210b510bef4e71a8bf6743c7645c30d62d30a6e9fad0aaa48` |
| Ollama model manifest | `8648f39daa8fbf5b18c7b4e6a8fb4990c692751d49917417b8842ca5758e7ffc` |
| Request template | `36d53eb6726de1c78a79db0f5848245256e5359d6e9322b0ffb36bf83ea365b0` |

Reproduction and deployment instructions are in the [MLOps runbook](../infra/mlops/README.md).
