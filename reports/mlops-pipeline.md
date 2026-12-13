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

## Qwen comparison on the same held-out fixture

On December 13, 2026, the installed `qwen3:4b-instruct` completed 24 uncached
calls on the same host and Ollama 0.40.19. A pilot record warmed Qwen before the
timed run. Both assessments used the same fixture digest, system prompt, JSON
schema, temperature, context, prediction cap, seed, and sequential execution.
The registry request templates match after excluding the model tag.

| Measure | Gemma 1B | Qwen 4B |
| --- | ---: | ---: |
| Successful live calls / total | 24 / 24 | 24 / 24 |
| Relevance accuracy | 33.33% | 70.83% |
| Relevance F1 | 50.00% | 66.67% |
| Category accuracy among correctly detected relevant cases | 12.50% (1/8) | 85.71% (6/7) |
| End-to-end category accuracy across all reference-relevant cases | 12.50% (1/8) | 75.00% (6/8) |
| False positives / false negatives | 16 / 0 | 6 / 1 |
| Mean inference request latency | 3.125 s | 5.800 s |
| Median inference request latency | 3.143 s | 7.536 s |
| Sequential inference throughput | 0.320 records/s | 0.172 records/s |
| Maximum sampled Ollama model allocation | 883,173,621 bytes | 3,186,108,660 bytes |
| Model allocation samples | 24 | 24 |

Qwen made 10 fewer false-positive calls and missed one of eight reference-relevant
records. Its end-to-end category accuracy passed the 0.65 floor. Its relevance
accuracy and F1 fell below the 0.75 floors. The registry had no active deployment
after the comparison. The two runs happened at different times and used different
warmup inputs. Performance figures describe each sequential run, including any
model-specific prompt or generation behavior. The timings do not isolate model
size or establish a production performance ratio.

| Qwen artifact | SHA-256 |
| --- | --- |
| Registry assessment | `3b88db881c1c4e05e0e335a062a4d95b7bf40188e7f9e40333ea9aee2e70fa89` |
| Ollama model manifest | `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0` |
| Request template | `89fa0de19b04662666d1977c0c2d388c884e1380578d5c549035229c0474d5a8` |

Human review is pending. The frozen fixture still labels all 24 rows
`ai_reference`. Follow the [interactive review procedure](../infra/mlops/README.md#review-the-full-held-out-set)
to produce the reviewed fixture before rerunning either model or considering
promotion.
