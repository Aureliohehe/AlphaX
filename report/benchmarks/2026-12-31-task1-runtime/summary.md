# AlphaX System Benchmark Report

- Benchmark: `alphax-system-benchmark-v1`
- Task set: `alphax-system-benchmark-tasks-v1` (`3455b64f69472703…`)
- Mode: **full**
- Model: `mock` / `scripted-estimated-usage-v1`
- Rows: 84 (failures/errors: 0)
- Wall time: 23.16 s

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
| Median duration (ms) | 0.172 |

| Case | Repeats | Success | Mean model calls | Mean tool calls | Mean tokens | Median ms | Tool error rate | Duplicate tool rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| batch_two_tools | 3 | 1.000 | 2.000 | 2.000 | 1,515.0 | 0.171 | 0 | 0 |
| cancelled_stream | 3 | 1.000 | 1.000 | 0 | 639.000 | 0.072 | — | — |
| deadline_timeout | 3 | 1.000 | 1.000 | 0 | — | 0.075 | — | — |
| direct_answer | 3 | 1.000 | 1.000 | 0 | 636.000 | 0.118 | — | — |
| duplicate_tool_calls | 3 | 1.000 | 3.000 | 2.000 | 2,160.0 | 0.279 | 0 | 0.500 |
| invalid_then_repair | 3 | 1.000 | 3.000 | 2.000 | 2,343.0 | 0.254 | 0.500 | 0 |
| list_features_then_answer | 3 | 1.000 | 2.000 | 1.000 | 1,378.0 | 0.159 | 0 | 0 |
| malformed_arguments_then_repair | 3 | 1.000 | 3.000 | 2.000 | 2,295.0 | 0.213 | 0.500 | 0 |
| model_budget_exhausted | 3 | 1.000 | 1.000 | 0 | 461.000 | 0.079 | — | — |
| provider_failure | 3 | 1.000 | 1.000 | 0 | — | 0.094 | — | — |
| reserve_final_reply | 3 | 1.000 | 2.000 | 1.000 | 1,185.0 | 0.173 | 0 | 0 |
| stubborn_budget_stop | 3 | 1.000 | 3.000 | 2.000 | 1,989.0 | 0.204 | 0 | 0.500 |
| tool_budget_exhausted | 3 | 1.000 | 1.000 | 0 | 646.000 | 0.077 | — | — |
| unknown_tool_then_answer | 3 | 1.000 | 3.000 | 2.000 | 2,177.0 | 0.186 | 0.500 | 0 |
| model_calls=1 | 3 | 1.000 | 1.000 | 0 | 460.000 | 0.071 | — | — |
| model_calls=2 | 3 | 1.000 | 2.000 | 1.000 | 1,185.0 | 0.152 | 0 | 0 |
| model_calls=3 | 3 | 1.000 | 3.000 | 2.000 | 1,988.0 | 0.195 | 0 | 0.500 |
| model_calls=4 | 3 | 1.000 | 4.000 | 3.000 | 2,872.0 | 0.235 | 0 | 0.667 |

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
| branch_isolation | 3 | 1.000 | 521.235 |
| compaction_checkpoint_persistence | 3 | 1.000 | 1,047.4 |
| evaluation_interrupt_retry | 3 | 1.000 | 1,025.3 |
| experiment_reproduction_consistency | 3 | 1.000 | 1,509.6 |
| idempotent_request | 3 | 1.000 | 304.290 |
| interrupted_turn_recovery | 3 | 1.000 | 458.107 |
| ledger_lifecycle | 3 | 1.000 | 742.933 |
| persistence_restart | 3 | 1.000 | 306.911 |
| plan_gate_rejects_unapproved | 3 | 1.000 | 722.976 |
| research_task_end_to_end | 3 | 1.000 | 1,100.1 |

## Failures and exceptions

No benchmark case failed or raised an unexpected exception.

## Scope and limitations

- Mock-model runs validate deterministic runtime behavior, control flow, recovery and accounting paths. They do not measure real LLM quality, latency variance or provider cost.
- Live-model tasks are opt-in and gated by API credentials; they are not included unless `--live-llm` is explicit.
- Synthetic panels verify invariants and expose relative computational bottlenecks; absolute return or alpha claims require pinned real data and an independent holdout.
- No monetary cost is reported unless live model calls return usage and explicit per-million-token prices are supplied.
