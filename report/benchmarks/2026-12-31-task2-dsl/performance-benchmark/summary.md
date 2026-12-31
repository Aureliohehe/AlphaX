# AlphaX System Benchmark Report

- Benchmark: `alphax-system-benchmark-v1`
- Task set: `alphax-system-benchmark-tasks-v1` (`3455b64f69472703…`)
- Mode: **full**
- Model: `mock` / `scripted-estimated-usage-v1`
- Rows: 47 (failures/errors: 0)
- Wall time: 6.22 s

Mock-model token counts are UTF-8 byte/4 estimates, not provider tokenizer counts; mock cost is not a paid API bill.

## Compute performance (synthetic panel, deterministic)

| Expression | Median ms |
| --- | ---: |
| composite | 8.4 |
| feature | 0.1 |
| rank_ts_std_20 | 4.6 |
| ts_corr_20 | 18.7 |
| ts_delta_5 | 5.5 |
| ts_mean_20 | 3.8 |
| ts_rank_20 | 3.2 |
| ts_slope_20 | 5.0 |
| ts_std_20 | 3.8 |

- `ts_rank` / `ts_mean` median latency ratio: **0.9×**
- Batch vs repeated single-pair evaluation speedup: n=2, mean=1.109×, median=1.109×, stdev=0.111

## Failures and exceptions

No benchmark case failed or raised an unexpected exception.

## Scope and limitations

- Mock-model runs validate deterministic runtime behavior, control flow, recovery and accounting paths. They do not measure real LLM quality, latency variance or provider cost.
- Live-model tasks are opt-in and gated by API credentials; they are not included unless `--live-llm` is explicit.
- Synthetic panels verify invariants and expose relative computational bottlenecks; absolute return or alpha claims require pinned real data and an independent holdout.
- No monetary cost is reported unless live model calls return usage and explicit per-million-token prices are supplied.
