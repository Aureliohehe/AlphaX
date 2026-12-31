# Stage 3 Ablation Report

- Plan: `stage3-ablation-plan-v1` · task set `alphax-stage3-tasks-v1`
- Experiment: `task2` · model `live` / `deepseek-flash`
- Rows: 81 · repeats: 3

| Experiment | Arm | Task | Feedback | Memory mode | Scale | Repeats | Success | Mean calls | Mean tools | Mean tokens | Mean ms |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| task2 | alphax_runtime | memory_low_vol_10 | structured | full_prompt | large | 3 | 1.000 | 1.00 | 0.00 | 9673.00 | 867.05 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | full_prompt | medium | 3 | 1.000 | 1.00 | 0.00 | 3508.00 | 875.30 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | full_prompt | small | 3 | 1.000 | 1.00 | 0.00 | 1377.00 | 1080.07 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | no_evidence | large | 3 | 0.000 | 1.00 | 0.00 | 364.00 | 791.42 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | no_evidence | medium | 3 | 0.000 | 1.00 | 0.00 | 364.00 | 765.43 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | no_evidence | small | 3 | 0.000 | 1.00 | 0.00 | 364.00 | 864.00 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | tool_retrieval | large | 3 | 1.000 | 2.00 | 1.00 | 2875.00 | 2259.25 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | tool_retrieval | medium | 3 | 1.000 | 2.00 | 1.00 | 2873.00 | 1627.40 |
| task2 | alphax_runtime | memory_low_vol_10 | structured | tool_retrieval | small | 3 | 1.000 | 2.00 | 1.00 | 2295.00 | 2232.32 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | full_prompt | large | 3 | 0.000 | 1.00 | 0.00 | 9720.67 | 1078.56 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | full_prompt | medium | 3 | 0.000 | 1.00 | 0.00 | 3555.00 | 1074.30 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | full_prompt | small | 3 | 0.333 | 1.00 | 0.00 | 1411.67 | 1007.77 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | no_evidence | large | 3 | 0.000 | 1.00 | 0.00 | 369.00 | 946.09 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | no_evidence | medium | 3 | 0.000 | 1.00 | 0.00 | 369.00 | 886.28 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | no_evidence | small | 3 | 0.000 | 1.00 | 0.00 | 369.00 | 1170.10 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | tool_retrieval | large | 3 | 0.667 | 2.00 | 1.00 | 2906.67 | 1469.84 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | tool_retrieval | medium | 3 | 0.000 | 2.00 | 1.00 | 2925.67 | 1739.69 |
| task2 | alphax_runtime | memory_low_vol_20 | structured | tool_retrieval | small | 3 | 0.333 | 2.00 | 1.00 | 2335.00 | 1602.30 |
| task2 | alphax_runtime | memory_volume_trend | structured | full_prompt | large | 3 | 1.000 | 1.00 | 0.00 | 9671.00 | 1025.26 |
| task2 | alphax_runtime | memory_volume_trend | structured | full_prompt | medium | 3 | 1.000 | 1.00 | 0.00 | 3506.00 | 1037.49 |
| task2 | alphax_runtime | memory_volume_trend | structured | full_prompt | small | 3 | 1.000 | 1.00 | 0.00 | 1375.00 | 1251.52 |
| task2 | alphax_runtime | memory_volume_trend | structured | no_evidence | large | 3 | 0.000 | 1.00 | 0.00 | 361.00 | 832.93 |
| task2 | alphax_runtime | memory_volume_trend | structured | no_evidence | medium | 3 | 0.000 | 1.00 | 0.00 | 361.00 | 786.17 |
| task2 | alphax_runtime | memory_volume_trend | structured | no_evidence | small | 3 | 0.000 | 1.00 | 0.00 | 361.00 | 847.61 |
| task2 | alphax_runtime | memory_volume_trend | structured | tool_retrieval | large | 3 | 1.000 | 2.00 | 1.00 | 2874.67 | 1866.44 |
| task2 | alphax_runtime | memory_volume_trend | structured | tool_retrieval | medium | 3 | 1.000 | 2.00 | 1.00 | 2868.00 | 1570.12 |
| task2 | alphax_runtime | memory_volume_trend | structured | tool_retrieval | small | 3 | 1.000 | 2.00 | 1.00 | 2290.00 | 1755.46 |
