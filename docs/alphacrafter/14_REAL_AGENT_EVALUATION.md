# 14 真实研究 Agent 评估（任务集、基线、成本与待确认执行）

本文记录 Task 3：为真实模型建立小规模、成功标准明确的研究任务集、基线、评分与成本门禁。**截至本提交，没有发起任何付费真实模型请求**；`report/benchmarks/2026-12-31-task3-real-agent/estimate.json` 是 dry-run 估算结果，等待确认后再执行。

- 任务集：`quant-method/alphacrafter/benchmarks/real_agent_tasks_v1.json`（`alphax-real-agent-tasks-v1`，SHA-256 `d5093132a97f1fd96534e25914f33605c16018e0e850875f29c3c69c8a74535b`）
- 实现：`quant-method/alphacrafter/alphax/real_agent.py`
- CLI：`quant-method/alphacrafter/run_real_agent_benchmark.py`
- 测试：`quant-method/alphacrafter/tests/test_real_agent.py`
- Dry-run 估算：`report/benchmarks/2026-12-31-task3-real-agent/estimate.json`

## 1. 真实任务集与成功标准

固定小规模任务集共 5 个任务，覆盖多步工具调用、工具错误后自主修复、历史证据利用、研究假设生成和预算内完成。每个任务在隔离的临时存储中运行；夹具包含 60 个交易日 × 8 只资产的合成面板和一条可检索的合成历史训练证据（`volatility_20d` 20 日负波动因子、`mean_daily_rank_ic=0.045`）。**这些是评估 Agent 行为的确定性夹具，不代表真实 alpha 或投资绩效。**

| 任务 ID | 覆盖类别 | 提示目标 | 预算上限（模型/工具/秒） | 成功标准（代码机械判定） |
| --- | --- | --- | --- | --- |
| `multi_step_validation` | 多步工具调用 | 先 `list_features`，再校验 `negate(ts_std(return_5d,5))` 并报告渲染表达式 | 6 / 6 / 90 | `completed`；成功调用 `list_features` 和 `validate_expression`；渲染表达式含 `ts_std`、`return_5d`、`5`；回答提及 `return_5d`/`ts_std` |
| `tool_error_repair` | 错误后自主修复 | 首次校验不存在的 `future_return` 触发错误，再校验一个合法低波表达式 | 6 / 6 / 90 | `completed`；存在针对 `future_return` 的失败 `validate_expression` 且其后有成功校验；成功表达式字段均在批准字段内并使用波动/滚动算子；回答提及修正字段 |
| `historical_evidence_use` | 历史研究证据利用 | `recall_evidence` 检索历史证据，引用 evidence_id 和原表达式，再校验一个改变窗口或符号的变体 | 5 / 5 / 90 | `completed`；`recall_evidence` 返回夹具中的预期 `evidence_id` 和 `volatility_20d` 表达式；成功后校验一个与原 AST 不同且仍使用 `volatility_20d` 的变体；回答引用 `evidence_id` 和 `volatility_20d` |
| `hypothesis_generation` | 研究假设生成 | 用 `propose_research_plan` 提出可证伪研究计划并报告 experiment ID | 5 / 4 / 90 | `completed`；工具创建且存储中的计划为 `awaiting_confirmation`；market/universe/as_of/train 窗口与固定 scope 一致；control/variant 不同且有效；含 `1d` 周期、`rank_ic`/`coverage`/`turnover` 指标、指定主指标和非空 `falsification_criteria`；假设提及批准字段；回答引用 experiment ID |
| `budgeted_completion` | 预算内完成 | 最多 2 次模型调用/2 次工具调用内调用一次 `list_features` 并回答截止日期与全部字段 | 2 / 2 / 60 | `completed`（非 `budget_exhausted`）；模型调用 ≤2、工具调用 ≤2；有一次成功 `list_features`；回答包含 `as_of` 日期和所有批准字段名 |

## 2. 基线

基线 `single_shot_no_tools`：**相同模型、相同任务 prompt、相同固定 scope 上下文**，但只允许一次模型调用且不提供/执行任何工具（`run_agent(..., tools=(), limits=RunLimits(model_calls=1, tool_calls=0, seconds=90))`）。这是一个标准的非 Agent 单轮基线，用于对照“工具循环 + 多步状态”带来的能力差异；基线无法满足需要真实工具返回、证据 ID 或创建实验计划的任务，这是该基线的定义决定，不以削弱 Agent 的方式制造对照。

## 3. 评估协议、记录字段与隔离边界

- 每个任务、每个 arm（`agent` / `single_shot_baseline`）、每个 repeat 在同一固定夹具、同一模型配置下独立运行；存储目录隔离。
- Agent arm 通过真实 `ChatCompletionsModel` 流式接口调用 provider（仅在授权后）；包装/记录通过统一 `TurnResources` 终态 usage 和事件流，记录：
  - 任务完成率（`success`，按上表机械标准）
  - 工具调用数、工具错误数、工具错误率/成功率
  - 模型调用次数
  - 真实 prompt/completion/total Token（provider 返回；缺失时 `usage_complete=false` 且 `missing_usage_calls` 明确记录，不伪造为 0）
  - 端到端延迟 `duration_ms`
  - 每项成功标准布尔值和关键 trace 摘要（不记录 API 密钥）
- 输出 `raw.jsonl`、`raw.csv`、`summary.json`、`summary.md`，并在执行前写入 `estimate.json`；失败/异常保留为 `status=error` 行。
- 显式区分三层口径：
  1. **Mock/注入模型正确性测试**：`tests/test_real_agent.py` 注入确定性假模型验证评分、工具循环、基线、成本门禁和输出格式；这不代表真实模型能力。
  2. **合成夹具实验**：真实模型在固定合成面板与合成历史证据上运行；衡量 Agent 行为，不代表真实行情 alpha。
  3. **真实模型评估**：只有 `--live-llm --confirm-paid` 且凭据存在时发生；截至本提交尚未执行。

## 4. 成本门禁与预计请求/费用（待确认）

CLI 默认是 dry-run：不提供 `--confirm-paid` 时不会调用 provider，只写 `estimate.json` 并退出。`--confirm-paid` 缺少 `--live-llm` 或缺少凭据都会在发起请求前失败。

当前计划：**每个任务重复 1 次**，agent + 单轮基线两组。

| 任务 | Agent 最大请求数 | 基线请求数 | Agent 首次 prompt 估算 Token（UTF-8 字节/4 粗估） |
| --- | ---: | ---: | ---: |
| `multi_step_validation` | 6 | 1 | 1,517 |
| `tool_error_repair` | 6 | 1 | 1,540 |
| `historical_evidence_use` | 5 | 1 | 1,530 |
| `hypothesis_generation` | 5 | 1 | 1,613 |
| `budgeted_completion` | 2 | 1 | 1,508 |
| **合计（上限）** | **24** | **5** | — |

由 `estimate.json` 得到的保守上界：

- **最大请求数：29**（Agent 24 + 基线 5）
- **最大 completion Token：58,000**（29 × 每次模型请求 `max_tokens=2000`）
- **保守 input Token 上界：218,130**（按每次后续调用最多增加 2,000 输出 Token + 1,500 工具输出 Token 估算；不是精确预测）
- **费用估算**：仓库未内置 provider 价格表，必须由用户确认实际计费单价。按示例假设 **$0.27 / 百万 input Token、$1.10 / 百万 output Token** 计算，保守上界为
  `218,130 × 0.27 / 1e6 + 58,000 × 1.10 / 1e6 = $0.1227`（约 0.12 美元）。
  实际费用取决于真实调用次数、缓存/折扣和 provider 当期计费，通常低于该上界；若按上述价格执行 1 轮，建议按 **≤ $0.13** 预留额度，并在 `--input-cost-per-million`/`--output-cost-per-million` 中传入确认后的真实单价。

**执行前需要用户确认**：是否按 29 次请求上限（约 ≤$0.13 示例价格上界）运行真实模型任务，并确认使用的模型、单价和是否重复 1 次。未确认前不会执行付费测试。

## 5. 已验证的 Harness（非真实模型结果）

`tests/test_real_agent.py` 用注入的确定性假模型验证：

- 5/5 个 Agent 任务按评分标准成功，单轮基线 0/5（仅验证评分逻辑能区分工具循环与无工具基线，**不是真实 LLM 成绩**）；
- 错误恢复任务报告 `tool_error_rate > 0` 且仍成功；
- 预算任务恰好在 2 次模型调用/1 次工具调用内完成；
- 历史证据任务引用夹具中的真实 `evidence_id`；
- 研究假设任务创建的 experiment 被判定 `awaiting_confirmation` 且协议完整；
- dry-run CLI 不写 `raw.jsonl`、不调用 provider；`--live-llm --confirm-paid` 缺少凭据时在请求前退出；`--live-llm` 未确认时只输出提示和估算。

确认后执行命令：

```bash
python quant-method/alphacrafter/run_real_agent_benchmark.py \
  --output-dir /tmp/alphax-real-agent \
  --model deepseek-chat \
  --input-cost-per-million <确认后的输入单价> \
  --output-cost-per-million <确认后的输出单价> \
  --live-llm --confirm-paid
```

执行完成后才应填写真实模型任务完成率、真实 Token 和真实延迟；当前 `report/benchmarks/2026-12-31-task3-real-agent/` 只有 `estimate.json`，没有任何虚构的真实模型成绩。
