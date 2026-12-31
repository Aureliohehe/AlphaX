# AlphaX System Benchmark Report

- Benchmark: `alphax-system-benchmark-v1`
- Task set: `alphax-system-benchmark-tasks-v1` (`3455b64f69472703…`)
- Mode: **full**
- Model: `mock` / `scripted-estimated-usage-v1`
- Rows: 242 (failures/errors: 0)
- Wall time: 40.97 s

Mock-model token counts are UTF-8 byte/4 estimates, not provider tokenizer counts; mock cost is not a paid API bill.

## Agent execution (mock model)

| Metric | Value |
| --- | ---: |
| Normal task completion rate | 1.000 |
| Tool-error recovery success rate | 1.000 |
| Abnormal handling success rate | 1.000 |
| Budget-control success rate | 1.000 |
| Budget sweep success rate | 1.000 |
| Expected-behavior rate (all cases) | 1.000 |
| Mean model calls per case | 2.056 |
| Mean tool calls per case | 1.111 |
| Mean estimated tokens per case | 1,495.6 |
| Median duration (ms) | 0.210 |

| Case | Repeats | Success | Mean model calls | Mean tool calls | Mean tokens | Median ms | Tool error rate | Duplicate tool rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| batch_two_tools | 3 | 1.000 | 2.000 | 2.000 | 1,515.0 | 0.217 | 0 | 0 |
| cancelled_stream | 3 | 1.000 | 1.000 | 0 | 639.000 | 0.081 | — | — |
| deadline_timeout | 3 | 1.000 | 1.000 | 0 | — | 0.073 | — | — |
| direct_answer | 3 | 1.000 | 1.000 | 0 | 636.000 | 0.139 | — | — |
| duplicate_tool_calls | 3 | 1.000 | 3.000 | 2.000 | 2,160.0 | 0.265 | 0 | 0.500 |
| invalid_then_repair | 3 | 1.000 | 3.000 | 2.000 | 2,343.0 | 0.298 | 0.500 | 0 |
| list_features_then_answer | 3 | 1.000 | 2.000 | 1.000 | 1,378.0 | 0.197 | 0 | 0 |
| malformed_arguments_then_repair | 3 | 1.000 | 3.000 | 2.000 | 2,295.0 | 0.292 | 0.500 | 0 |
| model_budget_exhausted | 3 | 1.000 | 1.000 | 0 | 461.000 | 0.092 | — | — |
| provider_failure | 3 | 1.000 | 1.000 | 0 | — | 0.084 | — | — |
| reserve_final_reply | 3 | 1.000 | 2.000 | 1.000 | 1,185.0 | 0.159 | 0 | 0 |
| stubborn_budget_stop | 3 | 1.000 | 3.000 | 2.000 | 1,989.0 | 0.263 | 0 | 0.500 |
| tool_budget_exhausted | 3 | 1.000 | 1.000 | 0 | 646.000 | 0.098 | — | — |
| unknown_tool_then_answer | 3 | 1.000 | 3.000 | 2.000 | 2,177.0 | 0.240 | 0.500 | 0 |
| model_calls=1 | 3 | 1.000 | 1.000 | 0 | 460.000 | 0.087 | — | — |
| model_calls=2 | 3 | 1.000 | 2.000 | 1.000 | 1,185.0 | 0.205 | 0 | 0 |
| model_calls=3 | 3 | 1.000 | 3.000 | 2.000 | 1,988.0 | 0.255 | 0 | 0.500 |
| model_calls=4 | 3 | 1.000 | 4.000 | 3.000 | 2,872.0 | 0.355 | 0 | 0.667 |

## Session, experiment and recovery reliability

| Metric | Value |
| --- | ---: |
| success_rate | 1.000 |
| recovery_success_rate | 1.000 |
| reproduction_success_rate | 1.000 |
| persistence_success_rate | 1.000 |
| compaction_success_rate | 1.000 |
| idempotency_success_rate | 1.000 |
| branch_isolation_success_rate | 1.000 |
| gate_success_rate | 1.000 |
| ledger_success_rate | 1.000 |
| research_flow_success_rate | 1.000 |
| max_unaccounted_model_calls | 0 |

| Case | Repeats | Success | Median ms |
| --- | ---: | ---: | ---: |
| branch_isolation | 3 | 1.000 | 786.568 |
| compaction_checkpoint_persistence | 3 | 1.000 | 1,027.9 |
| evaluation_interrupt_retry | 3 | 1.000 | 988.352 |
| experiment_reproduction_consistency | 3 | 1.000 | 1,375.1 |
| idempotent_request | 3 | 1.000 | 288.167 |
| interrupted_turn_recovery | 3 | 1.000 | 586.920 |
| ledger_lifecycle | 3 | 1.000 | 738.236 |
| persistence_restart | 3 | 1.000 | 300.204 |
| plan_gate_rejects_unapproved | 3 | 1.000 | 668.046 |
| research_task_end_to_end | 3 | 1.000 | 1,028.1 |

## Domain constraints and point-in-time checks

| Check | Success rate |
| --- | ---: |
| dsl_invalid_interception_rate | 1.000 |
| dsl_valid_acceptance_rate | 1.000 |
| pit_checks_success_rate | 1.000 |
| future_evaluation_invariance | 1.000 |
| target_tamper_invariance | 1.000 |
| pair_swap_consistency | 1.000 |
| coverage_audit | 1.000 |
| snapshot_immutability | 1.000 |

Invalid DSL cases are listed in `summary.json`; all expected rejections and error messages are preserved per case.

## Compute performance (synthetic panel, deterministic)

| Expression | Median ms |
| --- | ---: |
| composite | 7.3 |
| feature | 0.1 |
| rank_ts_std_20 | 4.4 |
| ts_corr_20 | 15.6 |
| ts_delta_5 | 5.6 |
| ts_mean_20 | 3.6 |
| ts_rank_20 | 2.3 |
| ts_slope_20 | 2.1 |
| ts_std_20 | 4.1 |

- `ts_rank` / `ts_mean` median latency ratio: **0.6×**
- Batch vs repeated single-pair evaluation speedup: n=2, mean=1.091×, median=1.091×, stdev=0.059

## ResearchBench offline arms (fixed synthetic data)

| Arm | Seeds | OOS survival mean | Discovery efficiency mean | Incremental value mean | Duplicate rate mean |
| --- | ---: | ---: | ---: | ---: | ---: |
| random | 3 | 0.250 | 0.042 | 0.154 | 0.208 |
| template | 3 | 1.000 | 0.250 | 0.672 | 0 |

## Failures and exceptions

No benchmark case failed or raised an unexpected exception.

## Scope and limitations

- Mock-model runs validate deterministic runtime behavior, control flow, recovery and accounting paths. They do not measure real LLM quality, latency variance or provider cost.
- Live-model tasks are opt-in and gated by API credentials; they are not included unless `--live-llm` is explicit.
- Synthetic panels verify invariants and expose relative computational bottlenecks; absolute return or alpha claims require pinned real data and an independent holdout.
- No monetary cost is reported unless live model calls return usage and explicit per-million-token prices are supplied.
