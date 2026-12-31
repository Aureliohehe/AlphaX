# 16 Stage 3 Agent 架构消融与效率优化方案（执行前估算与确定性验证）

本文记录 Stage 3 的实验设计、实现、确定性故障注入结果、最大请求数与费用估算。**执行更新：付费真实模型实验已按 Task 3 → Task 2 → Task 1 执行（195 条完成记录，严格保留失败/超时样本），完整真实结果、费用与权衡分析见 [17 Stage 3 真实模型消融与效率优化结果](17_STAGE3_RESULTS.md)**。以下保留执行前的设计、任务集、评分与门禁说明，作为协议记录。

- 任务集：`quant-method/alphacrafter/benchmarks/stage3_tasks_v1.json`（`alphax-stage3-tasks-v1`，15 个真实模型任务）
- 计划配置：`alphax/stage3.py::EXPERIMENTS`（`stage3-ablation-plan-v1`）
- 基础 Agent 对照：`alphax/tool_loop.py`
- 真实实验入口：`quant-method/alphacrafter/run_stage3_benchmark.py`
- 确定性故障注入入口：`quant-method/alphacrafter/run_stage3_faults.py`
- 估算 JSON：`report/benchmarks/2026-12-31-stage3-estimate/estimate.json`
- 确定性矩阵：`report/benchmarks/2026-12-31-stage3-deterministic/`

## 1. Task 1：基础 Tool Calling Loop 对照

### 1.1 实现与公平性边界

`alphax/tool_loop.py::run_basic_loop` 是最小通用工具循环：请求模型 → 执行 `tool_calls` → 回填结果 → 再次请求，直到回答/预算耗尽/异常。它**不**实现 AlphaX 的会话持久化、请求幂等、中断恢复、计划审批状态机、事件/账本持久化、上下文压缩和统一 TurnResources 资源治理；但保持以下对照公平性：

- 相同模型配置与版本；
- 相同工具 schema、描述、参数与数字顺序（自动化测试逐项比较 `name/description/object_parameters`）；
- 相同任务 prompt、固定 scope、面板/记忆夹具；
- 相同 `model_calls/tool_calls/seconds` 预算（基础循环自己也执行这些调用上限）；
- 相同工具错误格式基础实现；Task 3 的反馈优化通过同一 `ResearchContext.tool_feedback` 开关控制，两组均可使用相同模式。

因此该对照可以区分“模型+工具循环能力”与“Runtime 工程可靠性/状态治理”。

### 1.2 场景与故障注入矩阵

真实模型任务覆盖：正常多轮工具调用（3）、校验错误修复（4）、历史证据选择（3）、研究假设/计划生成（3）、预算内完成（2），共 **15 个任务**，计划 repeats=3。

确定性系统约束优先用故障注入（无付费模型调用）：

| 场景 | 注入方式 | AlphaX Runtime | 最小 Tool Loop | 说明 |
| --- | --- | ---: | ---: | --- |
| `normal_tool_loop` | 脚本化模型调用 `list_features` 后回答 | 通过 | 通过 | 基础循环能力一致 |
| `tool_error_recovery` | 首次校验不可用字段，第二次修复 | 通过 | 通过 | 共享验证器/结构化错误 |
| `budget_exhaustion` | 模型坚持调用工具，`model_calls=2` | 通过 | 通过 | 基础循环也执行调用硬限制 |
| `duplicate_request` | 同 request_id/同 prompt 提交两次 | 通过（只产生 1 个 turn，模型调用不重复） | 失败（重复执行，模型调用翻倍） | 幂等/持久会话差异 |
| `interruption_recovery` | 第二模型调用抛出 `KeyboardInterrupt` | 通过（记录 interrupted，重启后可继续） | 失败（异常向外传播，无持久中断记录/恢复） | 中断状态与恢复差异 |
| `plan_approval_gate` | 未审批提交计划，审批后再提交 | 通过（先拒绝、审批后允许） | 失败（未审批提交被接受） | 审批状态机差异 |
| `historical_evidence_scope_filter` | 记忆含相关/无关/过期/不兼容记录 | 通过（仅返回兼容可见记录） | 通过 | 共享 MinerMemory 过滤 |
| `tool_feedback_repair` | 同一错误修复脚本；比较 legacy vs structured feedback | 两者均通过；legacy 4 模型/3 工具调用，structured 3 模型/2 工具调用 | — | 确定性闭环验证；不是真实模型结果 |

结果文件：`report/benchmarks/2026-12-31-stage3-deterministic/summary.md`。矩阵显示：基础循环在正常调用、工具错误、预算上限和只读证据过滤上可与 AlphaX 齐平；AlphaX 的确定性增量集中在**幂等请求、中断恢复、计划审批门禁**等 Runtime 状态约束。真实模型任务则检验模型能力与上下文效率，不能把确定性 matrix 的通过率当作模型成功率。

## 2. Task 2：研究记忆消融

### 2.1 固定标注任务集与噪声构造

`stage3_tasks_v1.json` 内 3 个 memory 任务对应 3 条“正确证据”标注（`memory_low_vol_20`、`memory_low_vol_10`、`memory_volume_trend`），每个任务有明确 `query` 和 ground-truth `required_ids`。每个 scale 的 SQLite 记忆库同时包含：

- **core/relevant**：3 条对各自任务正确的可见兼容证据（对某一任务，其他 2 条属于 other_core_irrelevant，不应引用）；
- **irrelevant**：兼容可见但假设/因子与查询无关的噪声；
- **stale**：兼容但 `available_at > as_of`，不应被使用；
- **incompatible**：不同 universe 或使用不可用字段，不应被使用。

规模固定为：

| scale | 总记录 | core + 其余噪声构成 |
| --- | ---: | --- |
| small | 6 | 3 core + 1 irrelevant + 1 stale + 1 incompatible |
| medium | 20 | 3 core + 10 irrelevant + 3 stale + 4 incompatible |
| large | 60 | 3 core + 35 irrelevant + 10 stale + 12 incompatible |

core 记录的 `evaluation_end` 最新，使 `recall_evidence`（最多返回 6 条兼容记录）在各 scale 下都能检索到核心证据；过期/不兼容记录由现有 `MinerMemory.recall` 过滤。标注由 `build_stage3_fixture` 生成并保存在测试断言中。

### 2.2 三种上下文模式

| 模式 | 提供内容 | 工具 | 设计目的 |
| --- | --- | --- | --- |
| `full_prompt` | 把该 scale 全部记录（含 metadata：expression/hypothesis/metrics/evaluation_end/available_at/market/universe）放入 prompt | 无 | 全量历史证据注入基线；测试长上下文噪声、token 成本与错误引用 |
| `tool_retrieval` | 仅给 `recall_evidence` 工具，按需读取兼容可见记录 | `recall_evidence` | 按需检索；测试过滤、摘要/选择效率 |
| `no_evidence` | 明确无历史证据 | 无 | sanity check：正确引用率应为 0，不能幻觉证据 ID |

### 2.3 指标（按任务类型及 scale 分别统计）

- 任务完成率（严格定义：输出 JSON 中 `evidence_ids` 集合与 `required_ids` 完全一致）；
- `evidence_citation_accuracy = |cited ∩ required| / |required|`；
- `wrong_citation_rate = |cited \ required| / |cited|`（另记录 count 与错误类别：irrelevant/stale/incompatible/other_core）；
- prompt/completion/total Token（真实 provider usage；缺失 usage 显式记录）及 cache hit/miss；
- 端到端延迟；
- `recall_tool_ok` / `retrieved_required_evidence` / `sanity_empty_citation`。

实验：3 memory 任务 × 3 scales × 3 modes × repeats=3 = **81 次运行**（AlphaX Runtime 固定）。假设：`tool_retrieval` 在 medium/large 规模下应比 `full_prompt` 使用更少 Token 且保持/提高证据准确率；`no_evidence` 应接近 0 正确率。若结果不支持，报告实际原因（例如检索只返回最近 6 条而无语义排序、全量 prompt 在小规模已足够等），不预设正向结论。

## 3. Task 3：工具反馈优化

### 3.1 现有不足

现有 `validate_expression` 失败只返回：

```json
{"ok": false, "error": {"code": "invalid_arguments", "message": "Expression uses unavailable features: ['future_return']"}}
```

真实模型在 `future_return` 校验失败后会额外调用 `list_features` 再修正（Stage 2 任务 `tool_error_repair`：3 模型调用 / 3 工具调用 / 6,601 Token / 3,558 ms），因为错误只说明“字段不可用”，没有给出可操作合法字段。

### 3.2 结构化反馈设计

在 `ResearchContext.tool_feedback` 增加 `"legacy" | "structured"` 开关（默认 structured，不破坏旧消费者），结构化错误保留旧 `code/message`，新增：

```json
{
  "code": "invalid_arguments",
  "message": "Expression uses unavailable features: ['future_return']",
  "retryable": true,
  "unavailable_features": ["future_return"],
  "available_fields": ["return_5d", "volatility_20d", "volume_ratio"],
  "available_fields_truncated": false,
  "hint": "Replace unavailable_features with names from available_fields."
}
```

- 字段提示预算 `FIELD_HINT_BYTES = 400`（按 JSON 字节计算，含零散逗号）；超出时截断，`available_fields_truncated=true`，hint 追加 “Call list_features for the complete approved field list.”；
- 不返回整份 158 字段长列表，避免把错误反馈变成额外上下文膨胀；测试验证 500 字段场景下总错误响应 < 1,200 字节；
- 其他校验错误（如窗口非法）保留简洁 retryable/hint，不盲目附加字段列表。

### 3.3 计划与确定性验证

同一 4 个错误修复任务（缺失字段×2、非法窗口×1、未知算子×1）在 legacy vs structured 两模式各 repeats=3（共 24 次真实运行）。记录恢复成功率、模型调用、工具调用、Token、延迟，并检查是否产生新的错误（如引用不存在的字段、错误表达式、预算耗尽）。

本地确定性脚本模拟结果（**非真实模型**）：legacy 需要 4 次模型调用/3 次工具调用，structured 需要 3 次模型调用/2 次工具调用，两者修复成功；真实模型下仍需验证是否同样减少调用且不降低修复率/引入新错误。

## 4. 最大请求数与费用估算（执行前，待确认）

已核实（2026-12-31 UTC）模型与 off-peak 单价与 Task 3 真实执行时一致：`deepseek-flash` = DeepSeek-V4.1-Flash-1214；off-peak cache hit $0.003/M、cache miss $0.15/M、output $0.60/M；peak 为 $0.006/$0.30/$1.20。估算按全部 cache miss、每次请求最多 2000 completion Token、后续每次请求增长 2000+1500 Token 的保守模型计算；完整逐 case 见 `report/benchmarks/2026-12-31-stage3-estimate/estimate.json`。

| 实验 | 任务/条件组合 | 运行次数（repeats=3） | 最大请求数 | 保守 input Token 上界 | 最大 completion Token | off-peak 费用上界 | peak 费用上界 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Task 1 基础 Agent vs AlphaX | 15 任务 × 2 arms | 90 | 282 | 1,372,152 | 564,000 | $0.5442 | $1.0884 |
| Task 2 记忆消融 | 3 任务 × 3 scales × 3 modes | 81 | 108 | 235,881 | 216,000 | $0.1650 | $0.3300 |
| Task 3 工具反馈 | 4 错误任务 × 2 feedback | 24 | 96 | 600,456 | 192,000 | $0.2053 | $0.4105 |
| **合计** | — | **195** | **486** | **2,208,489** | **972,000** | **$0.9145** | **$1.8289** |

实际费用将按 provider 返回 usage、cache hit/miss 和实际请求数计算，预计低于保守上界；未经确认不执行付费运行，也不扩大规模。可按阶段分别确认/执行：

```bash
# 估算（不调用 provider，已执行）
python quant-method/alphacrafter/run_stage3_benchmark.py \
  --output-dir report/benchmarks/2026-12-31-stage3-estimate \
  --experiment all --input-cost-per-million 0.15 --output-cost-per-million 0.60

# 确认后按阶段执行（示例：Task 3）
python quant-method/alphacrafter/run_stage3_benchmark.py \
  --output-dir /tmp/alphax-stage3-task3 --experiment task3 \
  --model deepseek-flash --input-cost-per-million 0.15 --output-cost-per-million 0.60 \
  --live-llm --confirm-paid
```

**需要确认**：是否按上述最大 486 请求 / off-peak 上界约 $0.91（current off-peak；peak 上界约 $1.83）执行 Task 1/2/3 真实模型实验，或仅确认某个子实验（Task 1/2/3 可单独运行）。确认前不会发起任何付费请求。
