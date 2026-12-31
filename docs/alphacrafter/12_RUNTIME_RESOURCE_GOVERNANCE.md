# 12 Agent Runtime 统一资源治理

本文记录 Task 1（统一 Agent Runtime 资源治理）的问题、根因、设计、实现、兼容性与对照验证。它修复的是 Benchmark 已确认的记账缺陷，不改变研究结论或因子计算语义。

## 1. 问题与根因

### 1.1 已确认的问题

`docs/alphacrafter/11_SYSTEM_BENCHMARK.md` 的 full 基线（`report/benchmarks/2026-12-31-full/`）在 `session/compaction_checkpoint_persistence` 中稳定测出：

- adapter 实际模型调用：**8 次**；turn 终态 `run_finished.model_calls`：**7 次**；未记账调用：**1 次**
- adapter 总 Token：**50,898**；`model_finished` 事件合计：**50,347**；未记账 Token：**551**
- 差额恰好等于 `context_compacted` 事件里的摘要 usage（551 Token），3 次重复标准差为 0

### 1.2 根因分析与所有模型调用入口

源码核对结果：

| 入口 | 是否属于 Agent turn | 原治理状态 |
| --- | --- | --- |
| `alphax/research_agent.py::run_agent` 主循环 | 是 | 计入 `model_count`，但没有统一 usage 汇总；失败/取消调用只在事件流留下 `model_started`，没有对应 `model_finished` |
| `alphax/research_context.py::compact_history` 摘要请求 | 是（在 `_context_history` 中先于 `run_agent` 执行） | 直接调用 `read_model_reply`；使用独立的 `RunControl(monotonic()+15)`；不进入 `RunLimits.model_calls`、不写 `model_started/model_finished`、usage 只写入 `context_compacted` |
| `alphax/miner_llm.py::request_llm_json` / `langgraph_miner.py` | 否（批量 Miner 管线） | 由候选数量/批处理预算约束，不属于会话 turn 的 `RunLimits`；本次不混入 turn 计数 |
| `alphax/bench_agents.py` 注入的 `request` | 否（ResearchBench 提案策略） | 由 benchmark 的 `model_calls` 字段独立记录 |

根本原因不是“`compact_history` 少加了一个计数器”，而是缺少一个所有 turn 内模型请求共享的**资源所有权对象**：预算检查、时刻检查、调用编号、usage、终态状态和事件生成分别散落在 `run_agent`、`compact_history` 和 `ResearchSessions._send_new` 中。只补局部计数无法解决失败/取消调用追踪、Token 上限、摘要失败回退、最终回答预算保留和终态一致性。

## 2. 设计

### 2.1 统一资源所有权：`TurnResources`

在 `alphax/research_agent.py` 新增：

- `RunLimits` 扩展字段：
  - `model_calls`：**turn 级共享模型调用总预算**，正常推理、工具循环和上下文摘要共用。
  - `summary_model_calls`（默认 1，必须 <= `model_calls`）：显式且可审计的摘要子预算；设为 0 可关闭模型摘要并强制本地摘要。
  - `token_limit`（可选）：**事后检测型**累计 Token 上限，详细语义见 2.4。
- `ModelCall`：记录每次尝试的编号、用途（`agent` / `compaction_summary`）、状态（`started/completed/failed/cancelled/timed_out/budget_exhausted/interrupted`）、finish reason、原始 usage、错误和 Token。
- `TurnResources`：单 turn 内所有模型调用、工具调用、共享截止时间和 Token 累计的唯一记账对象：
  - `begin_call(purpose)`：在发起请求前检查取消/超时、Token 限制状态、共享 `model_calls` 总预算、摘要子预算；摘要调用还必须满足 `len(calls) + 1 < model_calls`，即**至少保留 1 次模型调用给最终回答**。
  - `finish_call(...)`：记录终态与 usage；provider 未返回 usage 或调用失败/取消时显式累计 `missing_usage_calls`，不把缺失 usage 当作 0 Token 计入预算判断。
  - `usage_summary()`：输出 prompt/completion/total、调用数、带 usage 调用数、缺失 usage 调用数、`complete` 布尔值，以及 Token 限制模式与状态。
  - `summary_block_reason()`：在不发起请求的情况下给出跳过模型摘要的明确原因（子预算关闭、摘要预算耗尽、保留最终回答预算、Token 预算已超限或不可验证等）。

### 2.2 唯一受治理调用入口：`invoke_model`

`research_agent.py` 中新增 `invoke_model(resources, model, messages, tools, purpose, on_event=...)`，所有 turn 内 provider 请求都必须经过它：

1. `TurnResources.begin_call` 做调用前硬限制检查并分配连续编号；
2. 发出 `model_started`，带 `number` 和 `purpose`；
3. 调用 `read_model_reply`；成功、provider 错误、取消、超时、中断都会写回 `ModelCall`；
4. 无论成功或失败都发出对应 `model_finished`，带 `number`、`purpose`、`status`、`finish_reason`、`usage`、`message`（失败时为 None）；成功且 provider 有 usage 时额外带 `usage_available=true`；
5. 成功调用后做 Token 事后检查；超限或需要验证却缺少 usage 时抛出 `budget_exhausted`，不开始下一次调用。

`run_agent` 和 `compact_history` 都不再直接调用 `read_model_reply`：
- `run_agent` 使用共享 `resources`（外部未传入时创建默认对象）；工具预算计数也保存在 `resources.tool_calls`；最终 `run_finished` 事件与 `RunResult` 都携带总 `model_calls`、`tool_calls`、合并 `usage` 和 `model_calls_by_purpose`。
- `compact_history` 通过 `invoke_model(..., purpose="compaction_summary")` 发出摘要调用；摘要成功则 `mode=model`，异常或主动跳过则 `mode=local` 并在 `context_compacted` 事件记录 `reason`；已发生的摘要调用（包括失败调用）仍计入共享资源与事件流。

### 2.3 最终回答预算保留

- 已有 `run_agent` 行为保留：当只剩最后一次共享模型调用或工具预算已用尽时，请求中移除工具并注入禁止调用工具提示；模型坚持调用工具则明确 `budget_exhausted`。
- 新增摘要保护：模型摘要在发起前检查 `len(calls) + 1 < model_calls`。若总预算只有 1 次，摘要让位于最终回答，使用本地摘要并记录 `final_answer_model_budget_reserved`；若 `summary_model_calls=0`，记录 `summary_model_budget_disabled`。不因可选摘要耗尽最终回答预算。

### 2.4 Token 预算语义（明确区分事前限制与事后检测）

`token_limit` **不是单次请求的硬上限**，而是基于 provider 返回 usage 的**事后累计守卫**：

- 一次模型调用的输出长度在调用前不可精确预知，因此单次响应可以超过 `token_limit`；
- provider 返回 usage 后，`TurnResources` 累加 `prompt_tokens + completion_tokens`（仅 total 时使用 total）；一旦 `total_tokens > token_limit`，本次调用已发生，但不会发起后续模型调用，turn 以 `budget_exhausted` 终止；
- 若配置了 `token_limit` 但 provider 未返回可用 usage，标记 `token_budget_unverifiable=true` 并 fail-closed，不把缺失 usage 当作 0，也不再发起后续调用；若未配置 `token_limit`，缺失 usage 只记录为 `missing_usage_calls`，不影响无 Token 约束的运行；
- 模型调用次数、工具调用次数和共享截止时间仍然是**调用前硬限制**；`RunLimits.seconds` 从 turn 开始即覆盖摘要与正常推理共享的截止时间（摘要仍受 15 秒单次上限约束）。

这一语义写入 `RunLimits` 文档字符串、`run_finished.usage.token_limit_mode="post_response_reported_usage"` 和本文，避免对外声称无法保证的硬上限。

### 2.5 终态、事件与兼容性

- `RunResult` 增加带默认值的 `usage`、`model_calls_by_purpose` 字段；旧调用方只读 `status/messages/model_calls/tool_calls/reason` 不受影响。
- `run_finished` 事件在原有 `status/reason/model_calls/tool_calls` 之外增加 `usage` 和 `model_calls_by_purpose`；`model_calls` 现在是包含摘要在内的总调用数。
- `model_started` / `model_finished` 事件保留原有字段并增加 `purpose`、`status`（失败/取消也有 `model_finished`）。由于事件类型未变，现有 Web 和 TUI 的事件消费者无需修改：TUI 的 live/project token 汇总自然包含摘要调用，Web 的 `model_call` 编号保持连续；`context_compacted` 事件仍保留 `through_turn_id/covered_turns/mode/usage` 并新增 `reason`。
- 会话中断（KeyboardInterrupt）与异常路径的 `run_finished` 也使用 `TurnResources` 的快照写入 `model_calls/tool_calls/usage/model_calls_by_purpose`，不再丢失已发生的模型调用。
- `compact_history` 独立调用时仍提供默认资源（15 秒、2 次总预算中 1 次留给调用方），保持旧函数签名兼容。

## 3. 代码变更与测试

变更文件：

- `quant-method/alphacrafter/alphax/research_agent.py`
- `quant-method/alphacrafter/alphax/research_context.py`
- `quant-method/alphacrafter/alphax/research_session.py`
- `quant-method/alphacrafter/alphax/benchmark.py`（更新 compaction 记账说明/断言）
- `quant-method/alphacrafter/tests/test_resource_governance.py`（新增 7 项回归）
- `quant-method/alphacrafter/tests/test_benchmark.py`（未记账断言由 >0 改为 =0）

回归覆盖：

- 摘要调用计入共享模型调用、usage、`purpose=compaction_summary` 事件和终态汇总；
- `model_calls=1` 时摘要让位最终回答（本地摘要 + `reason`），`summary_model_calls=0` 关闭摘要但仍完成最终回答；
- provider 摘要失败时回退 `local`，失败调用仍可追溯，终态 `missing_usage_calls=1`；
- Token 上限为事后累计检测：两次 60 Token 调用超过 100 上限时在第二次后以 `budget_exhausted` 停止，结果 usage 记录总量与超限标志；
- 无 usage 时记录 `missing_usage_calls`；配置 Token 上限且 usage 缺失时 fail-closed；
- provider 失败与流式取消都有 `model_finished(status=failed/cancelled, purpose=agent)`；
- `RunLimits` 字段校验。

## 4. 对照验证（同一 Benchmark 协议）

基线：`report/benchmarks/2026-12-31-full/`（full，改动前，242 行）。

优化后复测：`report/benchmarks/2026-12-31-task1-runtime/`，命令：

```bash
python quant-method/alphacrafter/run_benchmark.py \
  --mode full --suite agent_runtime --suite session_reliability \
  --output-dir /tmp/alphax-bench-task1-runtime
```

| 指标 | 改动前（full 基线） | 改动后（full 复测） |
| --- | ---: | ---: |
| Agent runtime 18 个 case ×3 行预期行为正确率 | 1.000 | 1.000 |
| 会话/实验可靠性 10 个 case ×3 成功 | 1.000 | 1.000 |
| compaction 未记账模型调用 | 1 | **0** |
| compaction 未记账 Token | 551 | **0** |
| compaction adapter 调用 / 报告调用 | 8 / 7 | **8 / 8** |
| compaction adapter Token / `model_finished` 合计 | 50,898 / 50,347 | **50,898 / 50,898** |
| 复测总行数 / 失败数 | 242 / 0（全量基线） | 84 / 0（两个相关套件 full 复测） |

语义保持：Agent 正常任务完成率、工具错误恢复、异常终态处理、预算扫描、最终回答保留、会话重启/幂等/分支/评估中断/复现/Ledger 全部保持 1.000。测试集（含 Web/TUI 消费者事件结构）未修改前端代码。

## 5. 技术权衡与边界

- 共享总预算 `model_calls` 意味着发生摘要时会占用原本可给推理的一次模型调用（会话默认 `model_calls=8` 中摘要最多占 1 次）；这是可审计、可预测的代价，避免“摘要调用隐形超预算”。需要更多推理轮次时可显式提高 `model_calls`。
- 摘要仍是可选步骤：预算不足、子预算关闭、Token 不可验证、provider 错误、超时都退化为本地摘要；但失败调用仍计入已发生调用并保留事件，不掩盖成本。
- Token 上限只能在 provider 返回 usage 后检测，不能阻止单次请求超过阈值；若需要事前硬上限，只能通过 `max_tokens`（每次输出）或要求 provider 侧配额实现，当前代码不虚假承诺该能力。
- 批量 Miner 的 `miner_llm.request_llm_json` 仍走独立的候选预算，不在会话 turn 的 `RunLimits` 记账内；这是不同运行域，未混入口径。
