# Real Agent Evaluation Report

- Task set: `alphax-real-agent-tasks-v1` (`d5093132a97f1fd9…`)
- Model: `live` / `deepseek-flash`
- Rows: 10

| Arm | Rows | Success rate | Mean model calls | Mean tool calls | Mean tokens | Mean latency ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| agent | 5 | 1.000 | 2.4 | 1.8 | 5269.8 | 2456.6300590002356 |
| single_shot_baseline | 5 | 0.000 | 1.0 | 0.0 | 597.6 | 1605.8080372000404 |

| Arm | Task | Success rate | Mean calls | Mean tools | Mean tokens | Mean latency ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| agent | budgeted_completion | 1.000 | 2.0 | 1.0 | 2436.0 | 1237.6980379995075 |
| agent | historical_evidence_use | 1.000 | 3.0 | 2.0 | 6972.0 | 2685.3180620000785 |
| agent | hypothesis_generation | 1.000 | 2.0 | 1.0 | 6204.0 | 3121.362011999736 |
| agent | multi_step_validation | 1.000 | 2.0 | 2.0 | 4136.0 | 1680.374801000653 |
| agent | tool_error_repair | 1.000 | 3.0 | 3.0 | 6601.0 | 3558.3973820012034 |
| single_shot_baseline | budgeted_completion | 0.000 | 1.0 | 0.0 | 520.0 | 1466.1386190000485 |
| single_shot_baseline | historical_evidence_use | 0.000 | 1.0 | 0.0 | 400.0 | 653.2998369984853 |
| single_shot_baseline | hypothesis_generation | 0.000 | 1.0 | 0.0 | 678.0 | 1228.8855999995576 |
| single_shot_baseline | multi_step_validation | 0.000 | 1.0 | 0.0 | 601.0 | 1508.9281920008943 |
| single_shot_baseline | tool_error_repair | 0.000 | 1.0 | 0.0 | 789.0 | 3171.7879380012164 |
