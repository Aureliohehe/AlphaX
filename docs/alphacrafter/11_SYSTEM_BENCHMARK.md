# 11 系统能力评估与 Benchmark 设计

本文记录 AlphaX 当前系统的源码调查、评估体系设计、受控实验假设、实现方式和本地实测结果。目标是回答具体工程问题：Agent 控制循环和预算是否可预测、会话和实验状态在中断后是否一致、领域约束是否 fail-closed、计算瓶颈在哪里、离线研究策略是否有可复现的差异。**所有结论以本仓库可执行产物和固定任务集为准，不把架构描述当作已验证能力。**

- 任务集：`quant-method/alphacrafter/benchmarks/tasks_v1.json`（`alphax-system-benchmark-tasks-v1`）
- 评估实现：`quant-method/alphacrafter/alphax/benchmark.py`
- 命令入口：`quant-method/alphacrafter/run_benchmark.py`
- 回归测试：`quant-method/alphacrafter/tests/test_benchmark.py`
- 快速结果：`report/benchmarks/2026-12-31-fast/`
- 完整结果：`report/benchmarks/2026-12-31-full/`
- 第二阶段工程优化：[Runtime 资源治理](12_RUNTIME_RESOURCE_GOVERNANCE.md) · [DSL 滚动算子性能](13_DSL_ROLLING_PERFORMANCE.md) · [真实 Agent 评估与成本门禁](14_REAL_AGENT_EVALUATION.md) · [真实 Agent 评估执行结果](15_REAL_AGENT_EVALUATION_RESULTS.md)
- 优化后联合复测：`report/benchmarks/2026-12-31-post-optimization-full/`
- Stage 3 消融实验方案与执行前估算：[Stage 3 Agent 架构消融与效率优化](16_STAGE3_ABLATION_PLAN.md) · [真实执行结果](17_STAGE3_RESULTS.md)

## 1. 源码调查结论

### 1.1 Agent Runtime 与工具执行循环

实现位置：`alphax/research_agent.py`、`alphax/agent_model.py`、`alphax/research_context.py`、`alphax/research_session.py`。

已经实现并在源码中可见：

- `run_agent` 支持流式文本、工具调用、工具参数校验和结构化错误回填。工具参数不是合法对象、字段不匹配或工具不存在时返回 `ok=false` 错误对象，模型可在后续轮次修正。
- `RunLimits` 限制 `model_calls`、`tool_calls` 和整轮秒数；在最后一次模型调用前移除工具并注入禁止继续调用工具的提示，尝试预留最终文本回复。
- 模型流事件（`TextDelta`/`ModelReply`）、取消、空闲超时和 `ModelError` 都有显式终态：`completed`、`cancelled`、`timed_out`、`budget_exhausted`、`failed`。
- 会话 `send` 使用请求 ID 幂等返回已有 turn；同一 session 同一时刻由目录锁限制单写者。

尚未实现或仅部分实现：

- **没有 Token 预算**。`RunLimits` 只约束调用次数、工具次数和秒数；`ChatCompletionsModel` 请求固定 `max_tokens=2000`，返回的 `usage` 只写入 `model_finished` 事件，不累计、不在超限时停止。
- 会话上下文压缩（`research_context.compact_history`）直接调用 `read_model_reply` 请求摘要，该摘要请求不经过 `run_agent` 的循环和预算计数，因此不计入 turn 终态的 `model_calls`；其 usage 只出现在 `context_compacted` 事件里。
- 会话模型配置只保存模型名和 base URL；不解析流中的 provider 返回模型版本，也没有随机种子/温度字段；真实模型结果不保证确定性。

### 1.2 研究计划审批与实验执行

实现位置：`alphax/research_experiments.py`、`alphax/research_session.py`。

- 研究计划经过 `validate_research_plan` 规范化，绑定市场、股票池、训练窗口、对照/变体 AST、周期、指标和证伪条件，并计算 plan/config/dataset/scope 指纹。
- 审批要求计划处于 `awaiting_confirmation`、输入文件哈希未漂移、代码版本快照未变化；否则标记 `stale`。计划编辑生成新 revision 并使旧 revision 变为 `superseded`。
- 提交配对评估前校验活动 revision 已批准且 control/variant 与 approved plan 一致；未批准时工具返回结构化错误，不创建评估。
- 评估由独立方法 `evaluate` 执行，发布 `result.json`；完成结果幂等复用；评估绑定 ledger run、实验证据和产物哈希。
- 实验复现 `reproduce_experiment` 只创建待确认子实验，不复制证据；相同 config fingerprint 会通过 `duplicate_of` 识别重复实验。

### 1.3 会话持久化、分支与恢复

实现位置：`alphax/research_session.py`、`alphax/research_branches.py`、`alphax/checkpoint.py`。

- SQLite 保存 sessions、turns、events、evaluations、branches、turn_lineage、context_checkpoints；分支从已完成 turn 派生，分支上下文只沿 lineage 读取。
- 进程中断后 `recover_turns` 将残留 `running` turn 标记为 `interrupted` 并补写事件；评估运行中断后读取时同样标记 `interrupted`，重试会增加 `attempts` 并保留原产物语义。
- 上下文压缩检查点按会话保存；摘要失败时回退到本地摘要并标记 `mode=local`。
- 注意：中断 turn 的未提交消息不进入后续 lineage，只保留事件；这是刻意避免半截工具调用破坏上下文，但需要评估任务完成率和恢复后的上下文一致性。

### 1.4 实验注册、检索与复现

实现位置：`alphax/ledger.py`、`alphax/ledger_adapters.py`、`alphax/miner_memory.py`、`alphax/research_knowledge.py`、`alphax/experiment.py`。

- 全局 ledger 用 `ExperimentSpec` 编码数据快照、协议、股票池、因子、模型、执行配置、代码版本和种子并计算指纹；同一指纹多次执行保留独立 `run_id` 和结果状态；产物可进行 SHA-256 复核。
- Miner SQLite 记忆按市场、股票池、标签模式、策略版本、可用时间、数据版本和字段筛选证据；研究知识图需要人工确认关系，支持按研究范围回放。
- “历史证据检索准确率”需要带明确相关标注的查询集；仓库当前没有这样的标注集，因此本 Benchmark **不伪造该指标**，只测试证据/产物完整性和重复实验识别。

### 1.5 Factor DSL 与时点约束

实现位置：`alphax/factor_dsl.py`、`temporal.py`、`machine-learn/data_contract.py`、`pit_snapshot.py`、`sample_coverage.py`、`holdout_firewall.py`。

- DSL 是受限 JSON AST，支持 feature、一元、二元、滚动算子；校验深度、窗口范围、类型、可用字段、节点数（搜索侧）和算子白名单；不执行任意 Python。
- `resolve_label_ends` 拒绝未来结束日、缺失显式标签日的非空目标、不符合参考日历的标签日；`purged_mask` 在训练/截止边界剔除标签跨窗行。
- PIT 快照工具按 `event_time/available_time/effective_time` 构造按日可见面板和成员表，并生成不可覆盖快照；`write_snapshot` 对同日期不同内容抛错。
- 配对评估报告完整目标样本覆盖率、公共样本覆盖率和缺失原因；`coverage_failure` 对完整总体覆盖率低于阈值或变体覆盖损失过大进行拦截。
- 最终留出窗口由 `final_holdouts`、确认窗口和 `bench_windows` 协调；`run_research_bench` 在读取 OOS 前冻结候选并记录窗口暴露。

### 1.6 因子评估与批量研究

实现位置：`research_pair.py`、`alphax/miner_metrics.py`、`local_factor_search.py`、`run_research_bench.py`、`bench_agents.py`。

- `evaluate_score` 按日计算 IC、Rank IC、Rank ICIR、命中率、覆盖率和分位排名换手率；`evaluate_pair` 对 1/5 日目标做匹配样本配对比较；`evaluate_validation_pairs` 支持一次读取面板后依次评估多组配对。
- `run_research_bench` 在相同字段、基线、训练窗口、预算和冻结规则下比较 random/template/llm/memory/knowledge/hybrid 等提案策略；在读取 OOS 前冻结候选，并做 Holm 校正 HAC 检验和双成本组合回放。
- 现有测试（340 项）全部通过，但此前没有一个统一入口量化运行时、会话可靠性、PIT/DSL、计算吞吐和跨种子研究策略表现。

## 2. 评估体系与对照实验设计

### 2.1 选择的指标与排除项

| 维度 | 指标 | 是否可靠可测 |
| --- | --- | --- |
| Agent 执行 | 正常任务完成率、工具错误/重复调用率、失败后恢复率、平均模型/工具调用次数、端到端延迟、异常终态处理正确率 | 是；Mock 模型可确定性复现 |
| 模型调用效率 | 每任务模型调用次数、估算/报告 Token、每成功工具调用 Token、预算耗尽率、预算扫描下的调用/工具上限 | 是；Mock 用 UTF-8 字节/4 明确标注为估算，真实模型只在显式 opt-in 后记录 provider usage |
| 会话与可靠性 | 持久化重启一致率、幂等请求、分支隔离、中断恢复、评估中断重试、实验复现一致性、重复实验识别、压缩检查点持久化、ledger 生命周期 | 是 |
| 领域计算 | 非法表达式拦截率、合法表达式通过率、未来行/目标篡改不变性、配对交换对称性、覆盖率审计、快照不可覆盖、表达式延迟/吞吐、批量评估加速比 | 是 |
| 研究策略 | ResearchBench 的假设合法率、实验成功率、重复率、发现效率、OOS 存活率、增量值、首次存活槽位、双成本净增量 | 是（固定合成数据 + 固定种子） |
| 未评估 | 真实 LLM 输出质量/真实 Token 成本/真实线上延迟、历史证据检索准确率、真实行情上的 alpha 或实盘收益 | 本次未运行或缺少标注/授权，不做结论 |

### 2.2 对照实验与假设

| 编号 | 对照或扫描 | 假设 | 观察指标 |
| --- | --- | --- | --- |
| E1 | 正常脚本任务 vs 工具报错/未知工具/坏参数后修复 | 结构化工具错误可被模型读取并在预算内修正 | 完成率、恢复率、工具错误/成功率、调用次数 |
| E2 | `model_calls=1..4` 的坚持调用工具脚本；`tool_calls=1` 超限；保留最终回复 | 调用/Tool 预算能确定性截断循环，并在最后一次模型调用移除工具 | 终态、实际调用数、工具数、最终回复成功率 |
| E3 | 会话重启、幂等请求、分支隔离、turn/评估中断重试、计划审批门、实验复现、压缩检查点、ledger 重试/篡改 | 持久化状态和锁/事件恢复在中断前后保持一致；压缩摘要调用存在记账缺口 | 各种成功率、无重复 turn、结果一致性、未记账调用/Token |
| E4 | 9 个合法 DSL + 21 个非法 DSL；未来行、未来标签、未来注册表；目标篡改；配对交换；覆盖率缺失 | 领域校验 fail-closed，PIT 与配对样本不因不可见数据改变 | 拦截率/通过率、不变性、对称误差、覆盖率审计 |
| E5 | 9 个表达式在固定合成面板上重复计时；`ts_rank` vs `ts_mean`/`ts_slope`/`ts_corr` | 逐窗口 Python 回调的滚动算子显著慢于向量化滚动算子 | 延迟中位数/均值/离散度、吞吐行/秒 |
| E6 | 多配对逐对调用 `evaluate_validation_pairs` vs 单次批量调用 | 批量复用面板读取会加速多配对评估 | 加速比；同时记录绝对耗时和结果一致性 |
| E7 | ResearchBench 离线 random vs template，3 个种子，固定合成信号、预算 8、冻结前 2 | 在相同候选预算下，模板策略比随机策略更稳定地发现并在 OOS 保留候选 | 发现效率、OOS 存活率、增量值、重复率、双成本净增量 |

没有降低真实模型基线、没有伪造“优化前”数据；真实 LLM 测试因需要付费凭据而默认不执行，CLI 通过 `--live-llm` 明确 opt-in，并在发起请求前检查凭据。

### 2.3 成本与优先级

| 优先级 | 内容 | 成本 |
| --- | --- | --- |
| P0（默认） | Mock Agent、会话/恢复、DSL/PIT、性能微基准、ResearchBench 离线组 | 零外部 API 成本；fast 约 11s，full 约 40s（本地 CPU） |
| P1 | 多 seed full ResearchBench、重复性能统计 | 仍零外部 API；约几十秒本地计算 |
| P2 | 可选真实 LLM Agent 任务（`agent_live` 3 个任务，limits 4+4+6=14 次模型调用/轮；fast 1 轮上限 14 次，full 默认 3 轮上限 42 次） | 只有显式 `--live-llm` 且有凭据才发生；仓库未内置 provider 单价，因此除非传入 `--input-cost-per-million`/`--output-cost-per-million`，不报告货币成本 |

## 3. Benchmark Harness 实现

### 3.1 固定任务集与模式

`benchmarks/tasks_v1.json` 固定版本号和内容哈希，加载时校验 `task_set_version`，并把任务集 SHA-256、模式、seed、mock/live 模型信息、运行时版本（Python/平台/NumPy/pandas）、各合成数据集的 SHA-256 写入 `run_meta.json` 和 `summary.json`。

- `--mode fast`：Agent/会话/域检查各重复 1 次；性能表达式重复 3 次、120 日 × 20 资产面板、4 组配对；ResearchBench 1 个种子、预算 4、冻结 1。
- `--mode full`：Agent/会话/域检查各重复 3 次；性能表达式重复 5 次、200 日 × 30 资产面板、8 组配对重复 2 次；ResearchBench 3 个种子、预算 8、冻结 2。
- `--suite` 可只跑指定套件；`--seed` 记录基准种子；`--repeats` 可覆盖重复次数；`--overwrite` 才允许覆盖已有结果目录。
- 默认 Mock 模型是 `scripted-estimated-usage-v1`，通过 `utf8_bytes_over_4` 估算 Token，并在报告头明确标注不是 provider tokenizer 计数；`model_kind=mock` 与 `model_kind=live` 分开记录。
- 真实模型任务默认不运行；`--live-llm` 会先打印最大请求数警告，缺少 `DEEPSEEK_API_KEY`（或 `ALPHAX_BENCH_BASE_URL` + `ALPHAX_LLM_API_KEY`）时在发起任何请求前报错退出。
- 所有失败、超时和异常都写入原始行：`status=error`、`success=false`、`error_type`、`error`、`details.traceback_tail` 完整保留，不会静默丢弃。
- 聚合对每个 `case_id` 统计 `repeats/status_counts/success_rate`，每个数值指标输出 `n/mean/median/stdev/min/max/p95`；仅 1 个样本时 `stdev=null`，不伪造离散度。

### 3.2 运行命令与产物

```bash
# 快速本地检查（默认无真实模型调用）
python quant-method/alphacrafter/run_benchmark.py \
  --mode fast \
  --output-dir /tmp/alphax-bench-fast

# 完整本地评估（多个重复/种子）
python quant-method/alphacrafter/run_benchmark.py \
  --mode full \
  --output-dir /tmp/alphax-bench-full

# 只跑某个套件
python quant-method/alphacrafter/run_benchmark.py \
  --mode fast --suite domain_constraints \
  --output-dir /tmp/alphax-bench-domain

# 可选真实模型评估（会产生付费请求，默认不运行；需显式确认）
python quant-method/alphacrafter/run_benchmark.py \
  --mode fast --suite agent_live --live-llm --model deepseek-chat \
  --output-dir /tmp/alphax-bench-live
```

每次输出五个文件：

| 文件 | 内容 |
| --- | --- |
| `raw.jsonl` | 每行一个 case 执行记录，包含 suite/case/repeat/seed/model_kind/status/success/error/metrics/details |
| `raw.csv` | 扁平化明细，含 tags、所有数值指标和 `details_json` |
| `summary.json` | 任务集/运行时/数据哈希、总览 highlights、按 suite/tag/case 的聚合统计、失败列表 |
| `summary.md` | 人类可读汇总报告 |
| `run_meta.json` | 运行环境、配置、模型信息、数据版本、任务集指纹和完整汇总副本 |

## 4. 实际本地评估结果

以下数据来自 `report/benchmarks/2026-12-31-full/`（full，242 行，0 失败，40.21s）和 `report/benchmarks/2026-12-31-fast/`（fast，93 行，0 失败，约 11s）。所有数值模型和图表均由上述命令生成，未手工填写。

### 4.1 Agent 执行能力（Mock 模型）

- 14 个基础任务 + 4 个预算扫描，共 18 个 case × 3 次重复 = 54 行：**正常任务完成率 1.000，工具错误恢复成功率 1.000，异常终态处理正确率 1.000，预算控制/扫描正确率 1.000**。
- 平均每 case：模型调用 2.056 次、工具调用 1.111 次；估算 Token 均值 1,495.6。
- 工具错误注入任务（`invalid_then_repair`、`unknown_tool_then_answer`、`malformed_arguments_then_repair`）均出现 0.5 的工具错误率并由后续成功工具调用恢复；`duplicate_tool_calls` 记录重复调用率 0.5，说明运行时不会替模型去重，只保证执行记录可观测。
- 预算扫描 `model_calls=1,2,3,4` 时，实际模型调用分别为 1/2/3/4，执行工具为 0/1/2/3，全部按预期 `budget_exhausted` 终止；`reserve_final_reply` 在 2 次模型调用限制下完成最终文本回复。
- `provider_failure`、`deadline_timeout`、`cancelled_stream` 分别得到 `failed`/`timed_out`/`cancelled` 终态，无未配对工具调用残留。

### 4.2 会话、实验与状态可靠性

10 个场景 × 3 次重复 = 30 行全部成功：

- 持久化重启读取一致：3/3。
- 幂等请求：重复请求复用同一 turn，且第二次未调用模型；不同 prompt 同请求 ID 被拒绝：3/3。
- 分支隔离：主线与分支 turn 互不污染，分支上下文不含主线后续消息：3/3。
- turn 中断后恢复：中断状态落盘、补写 `run_finished`、后续 turn 完成且无 running turn 残留：3/3。
- 评估中断重试：第一次中断后状态 `interrupted`，重试 `attempts=2` 且结果与直接 `evaluate_pair` 完全一致：3/3。
- 研究任务端到端（提议计划→人工批准→提交配对评估→执行→证据/产物/检查项）：3/3。
- 计划门禁：未批准提交被拒绝且不产生评估记录；批准后提交成功：3/3。
- 实验复现：相同配置重复检测为 `duplicate_of`；复现子实验不含旧证据；使用独立 session 重新评估结果与父实验 `horizons` 完全一致：3/3。
- Ledger 生命周期：同一 spec 三次尝试（成功/失败/成功）保持同一 fingerprint、三个 run_id，篡改文件后 `show --verify` 从 `ok` 变 `changed`：3/3。

**观测到的记账缺口（见第 5 节）：** `compaction_checkpoint_persistence` 每次触发 1 次摘要模型调用，turn 终态 `model_calls` 比 adapter 实际调用少 1；adapter 总 Token 50,898，`model_finished` 事件合计 50,347，差额 551 Token 恰好等于 `context_compacted` 事件中的摘要 usage。该现象在 3 次重复中稳定出现（stdev=0），不是随机误差。

### 4.3 领域约束、时点与配对一致性

- 9 个合法 DSL 表达式通过率 **9/9 = 100%**；21 个非法表达式拦截率 **21/21 = 100%**（含未知算子、不可用字段、窗口越界、布尔窗口、结构错误、深度超限、非对象节点）。
- 6 个 PIT/一致性检查全部 3/3 通过：未来行不变性、未来标签篡改不变性（修改 1,140 个未来/跨期单元格后 horizons 完全一致）、配对交换对称性（最大对称误差为 0）、完整总体覆盖率审计、快照不可覆盖/不回填/未来注册表拒绝。
- 复现与重复识别：与上一节实验复现结果一致，结果精确相等。

### 4.4 计算性能与批量评估

full 模式在 6,000 行合成面板（200 个交易日 × 30 只资产）上的表达式延迟（5 次重复）：

| 表达式 | 中位数 ms | 均值 ms | 标准差 ms | p95 ms | 吞吐中位数 行/秒 |
| --- | ---: | ---: | ---: | ---: | ---: |
| feature | 0.09 | 0.10 | 0.04 | 0.15 | 70,031,281 |
| ts_mean(20) | 4.4 | 4.9 | 1.7 | 7.2 | 1,368,136 |
| ts_std(20) | 3.8 | 4.2 | 0.8 | 5.4 | 1,586,117 |
| ts_delta(5) | 3.7 | 4.3 | 0.9 | 5.2 | 1,611,426 |
| ts_corr(20) | 15.7 | 16.0 | 0.9 | 17.2 | 382,601 |
| ts_slope(20) | 35.9 | 35.5 | 0.46 | 35.9 | 167,356 |
| ts_rank(20) | **246.2** | 253.3 | 19.3 | 279.3 | 24,372 |
| rank(ts_std(20)) | 4.7 | 4.8 | 0.4 | 5.3 | 1,279,576 |
| composite | 8.2 | 8.2 | 0.6 | 8.8 | 735,241 |

- `ts_rank(20)` 中位延迟是 `ts_mean(20)` 的 **56.1 倍**，9 个表达式中最慢；`ts_slope(20)` 其次，约为 `ts_mean` 的 8 倍。
- 8 对配对评估：逐对调用 `evaluate_validation_pairs` 总耗时均值 1.428s，单次批量调用均值 1.239s，**加速比均值 1.152×、中位数 1.152×、标准差 0.0055（n=2）**；两种调用结果完全一致。批量主要节省面板读取，单对评估的逐日 `evaluate_score` 计算仍占主导。

### 4.5 ResearchBench 离线策略（固定合成数据）

full 模式 3 个种子，预算 8，冻结前 2，固定 90 日 × 16 资产合成面板：

| 指标 | random（均值 / 中位数 / 标准差 / n） | template（均值 / 中位数 / 标准差 / n） |
| --- | ---: | ---: |
| OOS 存活率 | 0.250 / 0.250 / 0.354 / 2 | 1.000 / 1.000 / 0.000 / 3 |
| 发现效率 | 0.0417 / 0.000 / 0.072 / 3 | 0.250 / 0.250 / 0.000 / 3 |
| 增量值 | 0.154 / 0.154 / 0.268 / 2 | 0.672 / 0.672 / 0.000 / 3 |
| 重复率 | 0.208 / 0.125 / 0.144 / 3 | 0.000 / 0.000 / 0.000 / 3 |
| 实验成功率 | 0.458 / 0.375 / 0.144 / 3 | 0.750 / 0.750 / 0.000 / 3 |
| 冻结数 | 1.00 / 1.00 / 1.00 / 3 | 2.00 / 2.00 / 0.000 / 3 |
| 首次存活槽位 | 3.0 / 3.0 / — / 1 | 1.0 / 1.0 / 0.000 / 3 |
| 标准成本净增量 | 0.00106 / 0.00106 / — / 2 | 0.00692 / 0.00692 / 0.000 / 3 |

说明：random 在 seed 44 没有冻结候选，因此 `oos_survival_rate`/`incremental_value` 的 `n=2`，其余指标 `n=3`；template 是确定性策略，所以跨 seed 标准差为 0 只表示模板策略本身不含随机性，不代表统计置信度高。该结果为合成夹具上的离线策略对照，不应解释为真实 alpha。

## 5. 瓶颈定位、根因与优化建议

以下修改建议**尚未应用到生产代码**；按要求需要确认后再实施。当前 Benchmark 保留为修改前的可复测基线。

### 5.1 滚动算子 `ts_rank`/`ts_slope` 延迟高（优先 P0）

- **代码路径**：`alphax/factor_dsl.py::_time_series_values`。`ts_rank` 在每个 ticker 上执行 `series.rolling(window).apply(lambda values: pd.Series(values).rank(pct=True).iloc[-1], raw=True)`；`ts_slope`/`ts_rsquare`/`ts_resi` 每个窗口调用 Python 函数 `_rolling_slope`。
- **根因**：每个滚动窗口重新构造 pandas Series 或执行纯 Python 数值循环，复杂度 O(N × W) 且 Python 调用开销远高于 NumPy；`ts_rank` 在 6,000 行上中位 246ms，而向量化的 `ts_mean` 只有 4.4ms（56 倍差异）。
- **建议方案**：
  1. `ts_rank` 使用 `numpy.lib.stride_tricks.sliding_window_view` 对窗口批量做排序/百分位计算，或按 ticker 用更高效的二维数组实现；注意内存从 O(N) 升至 O(N×W)，窗口 252 时需分块控制内存。
  2. `ts_slope` 用闭式最小二乘公式与滚动求和（均值/协方差用累积和或 `numpy.convolve`）实现 O(N)；`ts_rsquare`/`ts_resi` 可复用同一组滚动统计量。
  3. 保持现有 `min_periods=window`、分组排序、NaN 和并列排名语义不变；用本次固定表达式+固定面板回归比较输出哈希完全一致后再替换。
- **技术权衡**：向量化实现内存占用更高，超长窗口需要分块；需要补充边界测试（缺值、常数序列、季节性日期缺口、单 ticker/多 ticker）防止语义漂移。

### 5.2 压缩摘要模型调用未计入 turn 预算/记账（优先 P1）

- **代码路径**：`alphax/research_session.py::ResearchSessions._send_new` 调用 `_context_history`；`alphax/research_context.py::compact_history` 直接调用 `read_model_reply`，不经过 `run_agent` 的 `model_calls` 计数，也没有检查 `RunLimits`。
- **根因**：上下文压缩发生在 `run_agent` 之前，摘要请求和被压缩 turn 的预算/事件统计分离；usage 只写入 `context_compacted` 事件，turn 终态 `model_calls` 少 1。
- **实测证据**：3 次重复中每次 `adapter_model_calls=8`、`reported_model_calls=7`、`unaccounted_model_calls=1`；`unaccounted_tokens=551` 与 `context_compacted_usage_tokens=551` 完全一致，占该轮 50,898 Token 的约 1.08%。
- **建议方案**：把 turn 级记账对象传入 `_context_history`/`compact_history`，摘要调用也计入 `model_calls` 和 `usage`，并纳入 `RunLimits.model_calls`（或单独声明 `summary_model_calls` 子预算并在超限时跳过摘要、退化 `local`）。TUI/报告以统一 usage 统计展示。权衡：摘要可能消耗最后一次模型预算导致无法完成最终回答；可显式保留 1 次摘要额度并优先本地摘要。

### 5.3 缺少 Token 预算与成本/模型版本观测（优先 P1）

- **代码路径**：`alphax/research_agent.py::RunLimits` 只有调用/工具/秒；`alphax/agent_model.py` 读取 provider usage 但不执行累计上限；`ChatCompletionsModel` 未读取流中的 `model` 字段。
- **建议方案**：增加可选 `token_limit`（在收到 `ModelReply.usage.total_tokens` 后累计检查，超限返回明确的 `budget_exhausted` 原因）；在会话 turn 终态写入汇总 token/usage；记录 provider 返回的模型标识；在 Benchmark 里通过显式价格参数换算成本。权衡：部分 OpenAI 兼容 provider 在流式模式可能不返回 usage 或延迟返回，缺失时不能静默当作 0 Token，需要 `usage_unavailable` 标记或采用可配置估算。

### 5.4 配对评估逐日指标计算是主成本（优先 P2）

- **代码路径**：`alphax/miner_metrics.py::evaluate_score` 在每个日分组内做 `rank`、`sort_values` 和 Python 列表累积；`research_pair._compare` 对 control/variant 两个角色分别调用；`evaluate_validation_pairs` 只复用面板读取，不缓存基线得分或分组结果。
- **实测**：6,000 行上 8 对批量相对逐对重复只有 1.15× 加速；此前对 10,400 行单对的 cProfile 显示 `evaluate_score` 占累计时间约 0.78s/0.96s。
- **建议方案**：先向量化 `evaluate_score`（一次 groupby 计算日收益排名/IC/换手，减少逐日 DataFrame 构造），再评估在 `evaluate_validation_pairs` 中预计算基线分数和公共掩码的可行性（注意不同 variant 覆盖率导致 paired mask 不同，不能错误复用 control 的 paired 指标）；用相同 PIT 夹具做输出逐位/容差对比。

### 5.5 ResearchBench 只验证了离线策略（优先 P2）

- 本次只运行 random/template 离线臂，model 臂需要真实 LLM 且可能产生费用；`template` 是确定性的，因此跨 seed 标准差为 0 不能外推为真实线上稳定性。下一步经确认后可用 `run_research_bench.py --live-llm` 在独立预算和凭据下做模型臂对照，或增加更多种子和非同分布合成夹具检查策略差异的稳健性。

## 6. 当前架构优势、局限与后续建议

**优势（本次实测支持）**

- 控制循环、工具错误回填、调用预算、取消/超时/失败终态明确，Mock 夹具下 100% 复现；异常不会伪装成成功。
- 会话/计划/评估/证据有强指纹和状态机保护；计划未批准、输入漂移、代码漂移、重复提交和中断恢复均有可验证行为。
- PIT 与覆盖率先在代码中 fail-closed：未来目标篡改、跨窗标签、非法 DSL、配对角色交换、快照不可覆盖均通过本次基准。
- 研究账本与产物哈希可追查失败重试和篡改；ResearchBench 能隔离提案策略与冻结后 OOS 评估。

**局限**

- 默认无真实模型测试，Mock 模型不能证明真实 LLM 的完成率、工具选择质量、Token 成本或延迟分布。
- Token 预算未实现，压缩摘要调用不在 turn 预算核算内；真实成本只能记录 provider usage，仓库无价格表。
- 计算路径存在明显的滚动算子瓶颈，`ts_rank` 比基础滚动慢两个数量级；配对评估的向量化程度不足。
- 合成夹具和固定种子用于暴露机制/瓶颈，不代表真实行情或独立留出收益；真实行情面板和历史实验产物不在本次自动 Benchmark 范围内。
- 历史证据检索准确率缺少标注集，尚未评估。

**建议优先级**

1. 先经确认实施 `ts_rank`/`ts_slope` 向量化并用本 Benchmark `performance` 套件做改动前后同协议复测（预期 `ts_rank` 延迟数量级下降，需验证输出一致性和内存峰值）。
2. 修复压缩摘要记账并增加可选 Token 预算/统一 usage 统计；用 `session_reliability` 与 `agent_runtime` 套件验证 `unaccounted_model_calls=0` 且预算终止正确。
3. 在独立环境、有限预算和显式授权下补跑 `agent_live` 与 ResearchBench 模型臂，报告真实调用/Token/成本和失败样本。
4. 向量化 `evaluate_score`，对完整 PIT 夹具比对数值一致性后再合入。

## 7. 可复现命令与产物索引

```bash
# 运行新增 Benchmark 回归
cd quant-method/alphacrafter
../../.venv/bin/python -m unittest tests.test_benchmark -v

# 复跑 fast/full（输出到新目录）
python quant-method/alphacrafter/run_benchmark.py --mode fast --output-dir /tmp/alphax-bench-fast-repro
python quant-method/alphacrafter/run_benchmark.py --mode full --output-dir /tmp/alphax-bench-full-repro
```

完整结果可直接查看：

- `report/benchmarks/2026-12-31-full/summary.md`
- `report/benchmarks/2026-12-31-full/summary.json`
- `report/benchmarks/2026-12-31-full/raw.jsonl`
- `report/benchmarks/2026-12-31-full/raw.csv`
- `report/benchmarks/2026-12-31-fast/summary.md`

## 8. 基于实测的简历素材（严格区分验证状态）

1. **问题**：Agent 运行时、会话恢复、PIT/DSL 和计算性能缺少统一量化基线，已有测试分散且没有可复跑原始数据。**根因与技术思考**：功能测试通过不等于系统级容量/可靠性可度量；需要固定任务集、mock/live 分离、重复统计和失败保留，才能发现隐蔽记账和性能瓶颈。**解决方案**：实现版本化 `tasks_v1.json` + `alphax/benchmark.py` + CLI，覆盖 5 个套件、固定合成数据哈希、JSONL/CSV 原始行、JSON/Markdown 汇总和 fast/full 两档模式；新增 9 项测试。**可验证成果**：full 模式 40.2s 生成 242 行/0 失败，fast 11s 生成 93 行；340 项既有测试 + 9 项新测试全部通过。
2. **问题**：旧代码声称支持上下文压缩，但压缩摘要的模型调用可能不在任务预算/记账内。**根因与技术思考**：压缩在 `run_agent` 外直接调用模型，缺少统一记账对象。**解决方案**：在 Benchmark 中插入可控长历史并对比 adapter 调用与 turn 终止事件。**可验证成果**：3 次重复稳定测出每轮多 1 次模型调用、551 Token 未计入 turn `model_finished`（总 50,898 Token，约 1.08%），与 `context_compacted` usage 精确对上；修复方案已定位到 `compact_history`/`_send_new`，待确认实施。
3. **问题**：纯 Python 滚动表达式在高频研究面板上可能成为批次瓶颈。**根因与技术思考**：`ts_rank` 在每个窗口构造 pandas Series 排名，`ts_slope` 每窗口调用 Python 闭式斜率函数，属于 O(N×W) 高常数开销。**解决方案**：建立固定同数据、同表达式、5 次重复的性能微基准并记录均值/中位数/标准差/p95。**可验证成果**：6,000 行面板上 `ts_rank(20)` 中位 246.2ms，是 `ts_mean(20)` 4.4ms 的 56.1 倍，`ts_slope(20)` 35.9ms；为后续向量化优化提供可复测基线（优化本身尚未实施）。
4. **问题**：领域约束和数据时点保护缺少端到端回归度量。**根因与技术思考**：单测覆盖了每个旧缺陷，但没有固定任务集持续验证非法词法/未来数据篡改/配对样本对称性的整体 fail-closed 行为。**解决方案**：构建 21 个非法 DSL、9 个合法 DSL 和 6 类 PIT/一致性用例（未来行、跨窗标签、目标篡改、配对交换、覆盖率、快照不可覆盖），连同 mock Agent/会话可靠性场景纳入同一入口。**可验证成果**：full 模式 DSL 非法拦截率 21/21、合法通过率 9/9、PIT/一致性检查 6/6 全部 3 次重复通过；会话/复现/账本 10 个场景 30/30 成功。
5. **问题**：ResearchBench 有实现但未被纳入端到端多 seed 基准，无法确认离线策略对照的稳定性与离散度。**根因与技术思考**：离线 random/template 策略有随机种子差异，需要多次重复并报告样本量、均值、中位数和标准差，且不能把合成夹具结果冒充真实 alpha。**解决方案**：在 Benchmark 中固定合成面板、预算、冻结规则和 3 个种子，统计发现效率/OOS 存活率/增量值/重复率/双成本净增量并标注样本量。**可验证成果**：full 模式 template 的 OOS 存活率 1.000（n=3）、发现效率 0.250 vs random 0.042（n=3），增量值 0.672 vs 0.154（random n=2，另一次无冻结候选）；random 的存活率标准差 0.354 被如实报告，所有结果随 `summary.json`/`raw.jsonl` 可复核。
