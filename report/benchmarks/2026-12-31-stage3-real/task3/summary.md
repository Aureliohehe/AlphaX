# Stage 3 Ablation Report

- Plan: `stage3-ablation-plan-v1` · task set `alphax-stage3-tasks-v1`
- Experiment: `task3` · model `live` / `deepseek-flash`
- Rows: 24 · repeats: 3

| Experiment | Arm | Task | Feedback | Memory mode | Scale | Repeats | Success | Mean calls | Mean tools | Mean tokens | Mean ms |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| task3 | alphax_runtime | repair_bad_window | legacy | — | — | 3 | 1.000 | 4.00 | 3.00 | 5339.33 | 5288.10 |
| task3 | alphax_runtime | repair_bad_window | structured | — | — | 3 | 0.667 | 2.67 | 2.00 | 4628.50 | 10924.40 |
| task3 | alphax_runtime | repair_future_return | legacy | — | — | 3 | 1.000 | 3.67 | 3.00 | 5023.67 | 5872.57 |
| task3 | alphax_runtime | repair_future_return | structured | — | — | 3 | 1.000 | 3.00 | 2.33 | 4649.00 | 5060.29 |
| task3 | alphax_runtime | repair_momentum_20d | legacy | — | — | 3 | 1.000 | 4.00 | 3.00 | 5292.67 | 5510.61 |
| task3 | alphax_runtime | repair_momentum_20d | structured | — | — | 3 | 1.000 | 3.33 | 3.00 | 5097.00 | 4942.64 |
| task3 | alphax_runtime | repair_unknown_op | legacy | — | — | 3 | 1.000 | 3.00 | 3.00 | 4650.67 | 4435.15 |
| task3 | alphax_runtime | repair_unknown_op | structured | — | — | 3 | 1.000 | 3.33 | 3.00 | 4953.00 | 4526.35 |
