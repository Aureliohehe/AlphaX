# 15 真实 Agent 评估执行报告（repeats=1）

本报告记录用户批准后执行的小规模真实模型评估。所有数字区分三种口径：真实 provider usage（本节主报告）、执行前估算（`estimate.json`）和注入假模型的 harness 测试（`tests/test_real_agent.py`，非真实模型成绩）。本轮未扩大付费规模；共 10 条真实模型调用记录（Agent 5 任务 + 单轮基线 5 任务）。

- 原始数据：`report/benchmarks/2026-12-31-task3-real-agent-live/raw.jsonl` / `raw.csv`
- 汇总报告：`report/benchmarks/2026-12-31-task3-real-agent-live/summary.json` / `summary.md`
- 执行前估算：`report/benchmarks/2026-12-31-task3-real-agent-live/estimate.json`
- 实际 usage/费用核算：`report/benchmarks/2026-12-31-task3-real-agent-live/actual_cost.json`
- 模型/价格/预算核实：`report/benchmarks/2026-12-31-task3-real-agent/model_price_budget_verification.json`

## 1. 执行前核实：模型、单价与预算

- 通过 DeepSeek `/models` 端点核实（2026-12-31 UTC）：
  - 可用模型 `deepseek-flash` → 显示名称 **DeepSeek-V4.1-Flash-1214**；
  - 可用模型 `deepseek-v4-pro` → DeepSeek-V4-Pro-0813；
  - 本次选用 `deepseek-flash`（`deepseek-chat` 未出现在当前可用模型列表中）。
- 官方价格页（`https://api-docs.deepseek.com/quick_start/pricing`，2026-12-31 UTC 获取）：
  - 当前为周四 12:57 UTC，处于 **off-peak**（峰时规则：周一至周五 01:00–04:00、06:00–10:00 UTC）；
  - `deepseek-flash` off-peak：输入 cache hit `$0.003/M`、cache miss `$0.15/M`、输出 `$0.60/M`；
  - peak 对照：`$0.006/M`、`$0.30/M`、`$1.20/M`。
- 预算配置：Chat Completions 每次请求 `max_tokens=2000`；五个 Agent 任务模型调用上限 6+6+5+5+2=24，单轮基线 5 次，总最大请求数 29；每任务有工具调用和秒级超时上限；repeats=1。
- 执行前估算上界（全部按 cache miss 计）：29 请求、completion 上限 58,000 Token、保守 input 上界 218,130 Token，off-peak 费用上界 **$0.0675**（peak 上界 $0.1350）。
- 本次没有修改或扩大既有预算；实际执行 17 次请求，低于 29 上界。

## 2. 真实模型结果（provider usage）

任务集：`alphax-real-agent-tasks-v1`（SHA-256 `d5093132…`）；夹具为 60 日 × 8 资产合成面板 + 1 条合成历史训练证据。**下述成功率是真实模型在固定合成夹具上的结果，不代表真实行情 alpha；n=5 任务 × 1 次重复，样本很小。**

### 2.1 总量与费用

| 指标 | Agent arm（5 任务） | single_shot_no_tools 基线（5 任务） | 合计 |
| --- | ---: | ---: | ---: |
| 任务完成率 | **5/5 = 1.000** | **0/5 = 0.000** | 5/10 |
| 模型请求次数 | 12 | 5 | **17** |
| 工具调用次数 | 9 | 0 | 9 |
| Agent 工具错误数/率 | 1 / 3 次 validate 调用 = 33.3%（任务内 1 次可恢复错误） | — | — |
| prompt Token | 24,303 | 1,820 | **26,123** |
| completion Token | 2,046 | 1,168 | **3,214** |
| total Token | 26,349 | 2,988 | **29,337** |
| prompt cache hit Token | 18,816 | 640 | **19,456** |
| prompt cache miss Token | 5,487 | 1,180 | **6,667** |
| 平均端到端延迟 | 2,456.6 ms | 1,605.8 ms | 2,031.2 ms |
| 中位端到端延迟 | 2,685.3 ms | 1,466.1 ms | 1,594.7 ms |
| 全部 usage 完整个数 | 5/5 | 5/5 | 10/10 |

**实际计算费用**（根据 provider 返回 usage 和 off-peak 公布单价计算；provider 账单为最终依据）：

| 分项 | Token | 单价 / M | 费用 |
| --- | ---: | ---: | ---: |
| 输入 cache hit | 19,456 | $0.003 | $0.000058368 |
| 输入 cache miss | 6,667 | $0.15 | $0.001000050 |
| 输出 | 3,214 | $0.60 | $0.001928400 |
| **合计** | 29,337 | — | **$0.002986818（约 $0.0030，约 0.3 美分）** |

对照：若实际 usage 全部按 cache miss 计算，off-peak 为 $0.005847，peak 为 $0.011694；本次 cache hit 占 prompt Token 的 **74.5%**，实际计算费用远低于执行前保守上界 $0.0675。所有 10 条行 `usage_complete=true`、`missing_usage_calls=0`，未出现超时、预算耗尽或 provider 异常。

### 2.2 按任务结果

| 任务 | Agent 成功 | Agent 调用/工具 | Agent Token | Agent 延迟 ms | 基线成功 | 基线 Token | 基线延迟 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `multi_step_validation` | 1 | 2 / 2 | 4,136 | 1,680.4 | 0 | 601 | 1,508.9 |
| `tool_error_repair` | 1 | 3 / 3 | 6,601 | 3,558.4 | 0 | 789 | 3,171.8 |
| `historical_evidence_use` | 1 | 3 / 2 | 6,972 | 2,685.3 | 0 | 400 | 653.3 |
| `hypothesis_generation` | 1 | 2 / 1 | 6,204 | 3,121.4 | 0 | 678 | 1,228.9 |
| `budgeted_completion` | 1 | 2 / 1 | 2,436 | 1,237.7 | 0 | 520 | 1,466.1 |

## 3. 真实失败案例根因分析

### 3.1 Agent arm：无任务级失败，但存在一个预期的工具错误恢复路径

- `tool_error_repair`：第一次调用 `validate_expression(future_return, 20)` 被验证器正确拒绝（`invalid_arguments`，错误信息列出不可用字段）；模型随后没有立即改正，而是批量调用 `list_features` 并校验修正后的 `volatility_20d` 表达式，之后作答，任务成功。
- 根因观察：验证错误只告诉模型哪些字段不可用，没有给出当前批准字段全集；模型选择额外调用 `list_features` 获取合法字段。这使该任务成为 Agent arm 中请求最多（3 次）、Token 最多（6,601）、延迟最高（3,558 ms）的任务之一，且工具错误率 33.3%。这是“可恢复但不够高效”的失败路径，而不是任务失败。
- 可改进方向：在 `validate_expression` 错误信息中附带可用字段列表（或让系统提示明确工具错误返回格式），让模型一次修复；权衡是每次错误响应的提示 Token 略增，但可减少一次模型/工具往返。
- `historical_evidence_use` 需要 3 次模型调用、6,972 Token（本轮最高 Token），因为需要先检索、再校验变体、再总结；属于任务要求的多步链，不是失败。`budgeted_completion` 恰好在 2 次模型/1 次工具内完成，说明预算提示和硬限制生效。

### 3.2 单轮无工具基线：5/5 失败的共同根因

基线不是模型能力失败，而是**评估基线本身没有提供工具执行能力和工具 schema**：

- `multi_step_validation`：模型在文本里叙述“Calling list_features / validate_expression”，没有实际工具调用（`trace=[]`），因此没有工具结果、没有验证 artefact，机械 check 全失败。
- `tool_error_repair`：模型叙述要先验证 `future_return` 并修正，但没有可执行工具，无法产生失败后再成功的校验轨迹。
- `historical_evidence_use`：模型输出类似 `<｜... invoke name="recall_evidence">` 的伪工具调用标记文本，未执行检索，无法引用真实 evidence_id。
- `hypothesis_generation`：模型输出 `<propose_research_plan>` 文本块，没有真实创建计划记录。
- `budgeted_completion`：模型在文本中表示 `list_features` 不可用/无数据，无法给出批准字段列表。

**结论限制**：这 5 个失败说明任务集确实需要工具执行，但 **不能证明 AlphaX Runtime 的架构优势**，因为差距也可能来自任何基础 Tool Calling Loop。此外基线 Token/延迟更低是因为没有工具结果和多轮上下文，不能把基线费用与 Agent 费用直接比较成功率/成本效率。样本只有 5 任务 × 1 次重复，没有统计方差，也不支持对模型稳定性的强结论。

## 4. 后续实验建议（未执行，需另行确认）

### 4.1 必须增加：基础 Tool Calling Loop 对照

当前 `single_shot_no_tools` 只验证“工具增强的基础价值”，不是 AlphaX Runtime 的架构对照。建议下一轮增加：

- **B1 通用 Tool Calling Loop**：相同模型（`deepseek-flash`）、相同任务 prompt、相同工具 schema 与固定 scope、相同请求/工具/超时预算，使用一个最小通用循环（请求→执行 tool_calls→回填 tool 结果→再次请求）。不包含 AlphaX 的会话持久化、计划审批状态机、账本/产物追踪、上下文压缩与统一资源治理。
- **对照设计**：先比较 B1 vs 当前 AlphaX Runtime 在相同 5 任务上的任务成功率、工具错误率、请求数/Tokens/延迟；若两者接近，说明收益来自通用 loop/tool schema，而不是 AlphaX 架构。随后增加只有 AlphaX 能提供的专项任务来隔离架构价值：计划审批门禁（未批准不能提交评估）、会话中断/重启恢复、产物/证据哈希与重复实验识别、资源记账与预算终止一致性、历史压缩检查点。
- 该对照应与本轮分开报告，不能把 B1 结果与基线结果混合。

### 4.2 必须增加：历史证据检索消融

当前 `historical_evidence_use` 的证据 ID 只能通过 `recall_evidence` 获得，直接关闭检索会使该任务按机械标准必然失败，能验证“门禁”但不能量化检索的真实收益。建议设计三组：

1. **no_history_retrieval**：移除/禁用 `recall_evidence` 或返回空记忆，在所有任务上运行；验证：(a) 历史任务是否出现幻觉证据 ID 或无法引用；(b) 其他任务是否被不必要的检索引导拖慢或增加 Token。
2. **prompt_injected_evidence**：把同一证据摘要直接注入 prompt，不提供检索工具；比较 oracle 注入 vs 工具检索的 Token、延迟和证据引用准确率，判断检索是否值得其调用成本。
3. **incompatible/stale evidence**：在记忆中放入不兼容或过期证据，检查运行时过滤是否阻止错误引用（可结合验证 `recall_evidence` 的范围/时间过滤）。

建议将任务集扩展到至少 15–20 个任务并做 repeats≥3（当前实际费用仅约 $0.003/轮，成本可控但仍需确认后再扩大付费规模），才能评估任务类型差异与方差；同时记录 provider 返回的 cache hit/miss，不要把估算 Token 当作真实 usage。

## 5. 结论与口径

- **已执行并验证**：真实模型 `deepseek-flash`（DeepSeek-V4.1-Flash-1214）在 5 个固定合成任务、repeats=1 上 Agent arm 5/5 成功，单轮无工具基线 0/5；实际请求 17 次、29,337 Token，按公布 off-peak 价格计算费用 **$0.002987**；全部 provider usage 完整返回，无超时/预算耗尽/异常。
- **不能声称**：不能把这组 5/5 vs 0/5 当作 AlphaX Runtime 优于通用 Tool Calling Loop 的证据；不能把估算上界当作实际费用；不能把注入假模型的 harness 5/5 当作真实模型结果；不能把这 5 个合成夹具任务当作真实 alpha 或大规模统计结论。
- 下一步优先做 B1 通用工具循环 + 历史检索消融，再决定是否扩大真实模型任务集/重复次数；在再次确认前不扩大付费测试。
