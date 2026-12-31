# Stage 3 Ablation Report

- Plan: `stage3-ablation-plan-v1` · task set `alphax-stage3-tasks-v1`
- Experiment: `task1` · model `live` / `deepseek-flash`
- Rows: 90 · repeats: 3

| Experiment | Arm | Task | Feedback | Memory mode | Scale | Repeats | Success | Mean calls | Mean tools | Mean tokens | Mean ms |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| task1 | alphax_runtime | budget_fields | structured | — | — | 3 | 1.000 | 2.00 | 1.00 | 1766.00 | 2204.32 |
| task1 | alphax_runtime | budget_validate | structured | — | — | 3 | 1.000 | 2.00 | 1.00 | 1995.00 | 2183.75 |
| task1 | alphax_runtime | memory_low_vol_10 | structured | tool_retrieval | medium | 3 | 1.000 | 2.00 | 1.00 | 3105.33 | 1519.89 |
| task1 | alphax_runtime | memory_low_vol_20 | structured | tool_retrieval | medium | 3 | 1.000 | 2.00 | 1.00 | 3118.67 | 1578.47 |
| task1 | alphax_runtime | memory_volume_trend | structured | tool_retrieval | medium | 3 | 1.000 | 2.00 | 1.00 | 3101.67 | 1951.45 |
| task1 | alphax_runtime | normal_rank_delta_return5d | structured | — | — | 3 | 1.000 | 2.33 | 2.00 | 2997.67 | 2464.29 |
| task1 | alphax_runtime | normal_ts_mean_vol20d | structured | — | — | 3 | 1.000 | 2.67 | 2.00 | 3217.00 | 3062.21 |
| task1 | alphax_runtime | normal_ts_std_return5d | structured | — | — | 3 | 1.000 | 2.33 | 2.00 | 3009.33 | 2459.70 |
| task1 | alphax_runtime | plan_low_vol_20d | structured | — | — | 3 | 0.667 | 2.33 | 2.00 | 4968.33 | 4602.48 |
| task1 | alphax_runtime | plan_vol_delta | structured | — | — | 3 | 0.667 | 2.33 | 1.33 | 4763.00 | 3847.07 |
| task1 | alphax_runtime | plan_volume_trend | structured | — | — | 3 | 1.000 | 2.67 | 2.33 | 5891.00 | 5497.86 |
| task1 | alphax_runtime | repair_bad_window | structured | — | — | 3 | 1.000 | 4.00 | 3.00 | 5437.33 | 5690.89 |
| task1 | alphax_runtime | repair_future_return | structured | — | — | 3 | 1.000 | 3.33 | 2.67 | 4974.67 | 4393.54 |
| task1 | alphax_runtime | repair_momentum_20d | structured | — | — | 3 | 1.000 | 3.67 | 3.00 | 5543.00 | 5895.40 |
| task1 | alphax_runtime | repair_unknown_op | structured | — | — | 3 | 0.333 | 3.67 | 3.00 | 5208.00 | 4863.80 |
| task1 | basic_tool_loop | budget_fields | structured | — | — | 3 | 1.000 | 2.00 | 1.00 | 1759.00 | 1748.08 |
| task1 | basic_tool_loop | budget_validate | structured | — | — | 3 | 1.000 | 2.00 | 1.00 | 2023.00 | 1975.78 |
| task1 | basic_tool_loop | memory_low_vol_10 | structured | tool_retrieval | medium | 3 | 1.000 | 2.00 | 1.00 | 3100.00 | 1180.23 |
| task1 | basic_tool_loop | memory_low_vol_20 | structured | tool_retrieval | medium | 3 | 0.667 | 2.00 | 1.00 | 3127.00 | 1474.91 |
| task1 | basic_tool_loop | memory_volume_trend | structured | tool_retrieval | medium | 3 | 1.000 | 2.00 | 1.00 | 3095.00 | 1172.93 |
| task1 | basic_tool_loop | normal_rank_delta_return5d | structured | — | — | 3 | 1.000 | 2.00 | 2.00 | 2839.67 | 1693.85 |
| task1 | basic_tool_loop | normal_ts_mean_vol20d | structured | — | — | 3 | 1.000 | 2.00 | 2.00 | 2782.67 | 1654.37 |
| task1 | basic_tool_loop | normal_ts_std_return5d | structured | — | — | 3 | 1.000 | 2.67 | 2.00 | 3212.33 | 2515.85 |
| task1 | basic_tool_loop | plan_low_vol_20d | structured | — | — | 3 | 0.333 | 2.67 | 1.67 | 4407.67 | 3806.98 |
| task1 | basic_tool_loop | plan_vol_delta | structured | — | — | 3 | 1.000 | 2.33 | 1.67 | 4453.00 | 4360.08 |
| task1 | basic_tool_loop | plan_volume_trend | structured | — | — | 3 | 0.667 | 2.33 | 1.33 | 4015.67 | 3336.17 |
| task1 | basic_tool_loop | repair_bad_window | structured | — | — | 3 | 1.000 | 4.00 | 3.00 | 5485.67 | 4454.04 |
| task1 | basic_tool_loop | repair_future_return | structured | — | — | 3 | 1.000 | 3.00 | 3.00 | 4854.00 | 3693.21 |
| task1 | basic_tool_loop | repair_momentum_20d | structured | — | — | 3 | 1.000 | 3.00 | 2.67 | 4808.33 | 3430.56 |
| task1 | basic_tool_loop | repair_unknown_op | structured | — | — | 3 | 0.333 | 3.67 | 3.00 | 5260.33 | 4762.34 |
