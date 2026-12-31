# AlphaCrafter 复现工程

已完成[冻结配置的正收益留出验证](../../docs/alphacrafter/POSITIVE_HOLDOUT.md)：四因子、30 只股票、周频调仓策略在 2024–2025 留出期扣费累计 **+28.87%**，两倍佣金及滑点下 **+28.09%**，两个年度均为正；141 项测试通过。最大回撤 -8.27%，仍未通过原 -8% 正式策略门槛；研究收益转正不代表论文复现或实盘认证。该留出期现已被观察，后续调参须另设独立检验。

新增[固定组合与绝对趋势对照](../../docs/alphacrafter/SIGNAL_STABILITY.md)：18 条开发期路径中，固定四因子标准成本累计 +5.22%；绝对趋势过滤的 15 只版本为 +6.67%，两倍成本 +7.28%。年度亏损和策略门槛问题仍未解决，未评估留出。另修复了近并列分数的浮点排序不稳定问题，137 项测试通过。

新增[正收益配置成本复核](../../docs/alphacrafter/POSITIVE_ROBUSTNESS.md)：修复排序后，周频剔除反转组在标准/两倍/三倍佣金与滑点下，开发期扣费累计为 +3.42%/+1.48%/-0.94%；2022 年均亏损，仍未通过策略门槛，未评估留出。

当前表达式和评价口径已统一，见 [表达式语义](../../docs/alphacrafter/EXPRESSION_SEMANTICS.md)：普通 JSON 与 AST 均按原始字段求值，只有显式 `rank` 才在表达式内部排名；IC 评价表达式输出，组合前再统一排名。旧版库和快照需在新实验目录重建，历史结果没有自动重算。

后续[仓位与因子组诊断](../../docs/alphacrafter/MEDIUM_FREQUENCY_ATTRIBUTION.md)完成 10 组开发期对照：补仓至日均约 77%–79% 后，5/20 日全因子扣费累计为 -10.39%/-7.50%；周频剔除反转组为 +3.42%，但年化仅 1.76%，所有配置仍未通过策略门槛。未评估留出。

已重跑[中低频收益测试](../../docs/alphacrafter/MEDIUM_FREQUENCY_RETURNS.md)：严格准入仍无候选；额外绕过准入的 12 因子探索性诊断，在已研究的 2022–2023 窗口，5/20 日调仓扣费累计收益分别为 -6.75%/-6.58%，均未通过策略门槛，未评估 2024–2025 留出。

新增 [中低频因子与策略 Harness](../../docs/alphacrafter/MEDIUM_FREQUENCY.md)：5/20 日开盘到开盘标签、12 个中长期候选、同周期成熟标签筛选，以及调仓间隔、最短持仓、排名缓冲、每日换手和费用预算。首轮真实研究池均无通过者，未强行生成策略收益，2024–2025 留出未评估。

已新增 [两层准入](../../docs/alphacrafter/TWO_LAYER_ADMISSION.md)：按周期筛选研究候选，再对冻结的组合做独立策略验证。CSI300 当前进入 1 日研究池 13 个、5 日 0 个；[跨日组合收益测试](../../docs/alphacrafter/CSI300_PORTFOLIO_EXPERIMENT.md)的三个配置在 2022–2023 验证期扣费亏损，均未通过，未评估 2024–2025 留出收益。原严格论文对照结果保持不变。

**当前状态：部分流程实现，尚未复现论文收益。** 论文对齐审计、严格 Trader 诊断结果和后续优先级见 [`REPRODUCTION_STATUS.md`](../../docs/alphacrafter/REPRODUCTION_STATUS.md)。固定三因子的准入失败明细见 [`GATE_DIAGNOSIS.md`](../../docs/alphacrafter/GATE_DIAGNOSIS.md)，后续固定十二个技术候选的探索性结果见 [`CANDIDATE_EXPLORATION.md`](../../docs/alphacrafter/CANDIDATE_EXPLORATION.md)，论文指标/标签口径对照见 [`METRIC_AUDIT.md`](../../docs/alphacrafter/METRIC_AUDIT.md)，raw 与 RankNorm 的配对量化见 [`RANKNORM_AUDIT.md`](../../docs/alphacrafter/RANKNORM_AUDIT.md)，Qlib Alpha158 候选与 GitHub 调研见 [`ALPHA158_PRESET_REVIEW.md`](../../docs/alphacrafter/ALPHA158_PRESET_REVIEW.md)，严格单因子与固定 XGBoost 模型两条探索路线见 [`TWO_TRACK_EXPERIMENT.md`](../../docs/alphacrafter/TWO_TRACK_EXPERIMENT.md)，数据时点/独立日历障碍见 [`DATA_PROVENANCE_AUDIT.md`](../../docs/alphacrafter/DATA_PROVENANCE_AUDIT.md)；严格实验仍未产生可行策略；另有明确降低准入门槛、已跑出模拟持仓但**不能当作论文或实盘收益**的 LLM Agent 执行演示，见 [`AGENT_EXECUTION_DEMO.md`](../../docs/alphacrafter/AGENT_EXECUTION_DEMO.md)。下文旧实验数字保留作历史记录，不代表修正后的严格口径结果。新的时间隔离、不可覆盖快照与历史回放用法见 [`TEMPORAL_REPLAY.md`](../../docs/alphacrafter/TEMPORAL_REPLAY.md)。

Miner Harness 不依赖 LLM 即可运行：

1. 从现有技术特征 schema 生成安全的候选因子表达式；
2. 按原始字段计算表达式（内部排名须显式声明），组合前做逐日横截面 RankNorm；
3. 计算训练、验证和留出回测的 IC、ICIR、Rank IC、Rank ICIR、Hit Ratio、Coverage、Turnover 和 Top/Bottom spread；
4. 按论文 Miner 的 1 日/5 日质量门槛，通过训练集和验证集后写入因子注册表。

`return_1d` 与 `one_day_reversal` 数学上完全等价，因此不进入候选池，只作为简单反转基线。

## 系统 Benchmark

`run_benchmark.py` 使用固定且版本化的 `benchmarks/tasks_v1.json` 任务集，评估 Agent 控制循环、工具错误恢复、调用预算、会话/评估中断恢复、实验复现、Factor DSL 拦截、PIT 不变性、表达式吞吐、配对批量评估和 ResearchBench 离线策略。默认 Mock 模型无外部调用；真实模型任务仅在显式 `--live-llm` 且有凭据时运行。

```bash
python quant-method/alphacrafter/run_benchmark.py --mode fast --output-dir /tmp/alphax-bench-fast
python quant-method/alphacrafter/run_benchmark.py --mode full --output-dir /tmp/alphax-bench-full
```

输出 `raw.jsonl`、`raw.csv`、`summary.json`、`summary.md` 和 `run_meta.json`；设计、实测结果与瓶颈分析见 [`SYSTEM_BENCHMARK.md`](../../docs/alphacrafter/11_SYSTEM_BENCHMARK.md)，已提交结果位于 `report/benchmarks/2026-12-31-{fast,full}/`。

第二阶段工程优化与复测：

- [Runtime 统一资源治理](../../docs/alphacrafter/12_RUNTIME_RESOURCE_GOVERNANCE.md)：共享模型调用预算、摘要子预算、Token 事后守卫、完整 usage/失败调用追踪，compaction 未记账调用/Token 归零。
- [DSL 滚动算子性能](../../docs/alphacrafter/13_DSL_ROLLING_PERFORMANCE.md)：`ts_rank`/`ts_slope`/`ts_rsquare`/`ts_resi` 分块向量化，多形状矩阵与语义一致性报告；`run_dsl_benchmark.py` 可复测。
- [真实研究 Agent 评估](../../docs/alphacrafter/14_REAL_AGENT_EVALUATION.md)：固定 5 任务真实模型评估任务集、单轮基线、成功标准与付费确认门禁；默认仅输出估算，不调用 provider。已执行 repeats=1 的真实结果、实际费用与失败分析见[执行报告](../../docs/alphacrafter/15_REAL_AGENT_EVALUATION_RESULTS.md)。
- 优化后联合基线：`report/benchmarks/2026-12-31-post-optimization-full/`（full 242 行、0 失败）。
- [Stage 3 Agent 消融与效率优化方案](../../docs/alphacrafter/16_STAGE3_ABLATION_PLAN.md) 与[真实结果报告](../../docs/alphacrafter/17_STAGE3_RESULTS.md)：基础 Tool Calling Loop 对照、确定性故障注入、15 任务研究记忆消融（相关/无关/过期/不兼容证据）、validate_expression 结构化错误反馈；已完成 195 条真实模型记录（含失败/超时）与预算核算。

## 固定预算批量候选研究

`run_candidate_batch.py` 将已冻结的 12 个 LLM 提案与确定性技术候选按结构去重、受预算约束，逐项报告严格准入失败原因，并在**同一个历史准入窗口**做扣费模拟诊断；不会把事后生成的候选输出为历史可交易快照。已运行 32 候选研究实验，严格通过 0 个；命令和限制见 [`CANDIDATE_BATCH.md`](../../docs/alphacrafter/CANDIDATE_BATCH.md)。对其中 12 个冻结 LLM 因子的放宽准入敏感性实验见 [`LLM_GATE_SWEEP.md`](../../docs/alphacrafter/LLM_GATE_SWEEP.md)：仅 1 日弱正值准入能进 1 个，同时保留 1/5 日须把命中率降至 >49% 才进 1 个。进一步的 101 级连续放宽轨迹已让 12/12 全部进入**回溯研究名单**，但终点必须允许负 IC/ICIR 和仅约 43% 的方向命中，故不能当作有效准入规则。以上都不是新样本外收益，也不改变下述严格流程。阶梯各因子集合在已看过的 2023 历史窗口逐个运行 Screener 和本地 Trader 的扣费对比见 [`GATE_LADDER_COMPARISON.md`](../../docs/alphacrafter/GATE_LADDER_COMPARISON.md)；历史最高收益不能据此选择有效门槛。

## 自动滚动实验

`run_pipeline.py` 已串起按日期维护 Miner、Screener 历史回放、独立 Trader 验证和冻结后的留出评估，详见 [`PIPELINE.md`](../../docs/alphacrafter/PIPELINE.md)。先检查计划：

```bash
python3 quant-method/alphacrafter/run_pipeline.py \
  --output-dir quant-method/machine-learn/data/qlib/alphacrafter_pipeline_pit \
  --dry-run
```

默认每 90 个日历日维护，准入窗口为最近 252 个交易日；Trader 选择文件先冻结，才开始生成留出期快照。输出目录不能复用，失败保留日志，不自动恢复。旧缓存未覆盖默认完整窗口时会明确失败，需要重建数据或显式缩短实验范围。

## 单轮 Miner

在项目根目录执行：

```bash
python3 quant-method/alphacrafter/miner_lite.py \
  --output-dir quant-method/machine-learn/data/qlib/alphacrafter_miner_pit
```

首次运行请使用新目录：旧版本 registry 没有时间隔离认证，默认拒绝继承。

默认输入：

```text
quant-method/machine-learn/data/processed/sp500_features.csv.gz
```

默认输出：

```text
quant-method/machine-learn/data/qlib/alphacrafter_miner_lite/
```

主要文件：

- `candidates.json`：本轮候选因子
- `candidate_metrics.csv`：所有候选的分段指标
- `accepted_factors.json`：通过准入门槛的因子
- `predictions.csv`：仅快照可用日的等权 composite 信号（不向历史回填）
- `diagnostic_predictions.csv`：最终库在历史数据上的回算，不能用于样本外评估
- `snapshots/YYYY-MM-DD.json`：不可覆盖的当日因子库快照
- `temporal_audit.json`：信息截止、标签结束日、分段剔除行数
- `registry.json`：因子注册表和维护状态快照
- `factor_library.json`：持久化的活跃因子库
- `report.md`：本轮报告
- `novelty.json`：候选因子结构多样性和相对历史因子的新颖性

默认切分为训练集 2016–2022、验证集 2023、留出回测 2024–2026，可通过 `--train-start/end`、`--validation-start/end`、`--backtest-start/end` 修改。`--as-of` 现在是真实信息截止：未来特征不可见，1/5 日标签分别在各段期末做 purge。留出窗口只报告截止日以前已经兑现的标签。

若需要独立的 2023 年 Trader 验证，应先在 2022 年末完成因子准入，不能用默认 2023 年准入库回算 2023 年信号。

## Qlib 组合回测

以下为旧版实验命令与结果，不是当前版本重新验证的成绩。历史连续信号现在应通过 Screener 快照回放生成，不能使用 `diagnostic_predictions.csv` 代替。旧实验的 7 个通过因子等权平均，使用 Topk=50、每天最多替换 10 只股票：

```bash
conda run -n tradingagents python quant-method/machine-learn/qlib_portfolio_backtest.py \
  --predictions quant-method/machine-learn/data/qlib/alphacrafter_miner_lite/predictions.csv \
  --n-drop 10 \
  --output-dir quant-method/machine-learn/data/qlib/portfolio_backtest_miner_lite_drop10
```

结果写入 `portfolio_backtest_miner_lite_drop10/`。当前留出回测累计收益 **26.53%**、年化收益 **11.61%**、Sharpe **0.61**、最大回撤 **-24.91%**；相对同口径等权基准低 **13.72 个百分点**。Miner 和 Screener 默认使用 `target_open_close`（T+1 开盘到收盘）进行因子评估，和 Trader 的执行时点一致；旧版特征文件会明确回退到 close-to-close 标签。

已进一步完成嵌套滚动因子准入：训练集确定方向，前一年度验证集选择因子数量和净收益，后续年度只做前向评估，结果见 [`MINER_WALK_FORWARD.md`](../../docs/alphacrafter/MINER_WALK_FORWARD.md)。滚动版本最终留出收益为 **25.55%**，相对基准低 **14.69 个百分点**，暂不建议启用 Miner-lite 作为默认策略。

## 接入未来 LLM Miner

### 训练内反馈搜索（可选）

首轮真实 DeepSeek 实验已完成：30 提案、28 唯一候选、严格准入 0 个，见 [反馈搜索实验报告](../../docs/alphacrafter/FEEDBACK_SEARCH_EXPERIMENT.md)。

新增 CSI300 数据测试：52 个单字段因子 + 28 个冻结 LLM 组合，2010–2018 训练、2019–2021 准入，严格通过 0/80；有局部短期排序信号，2022–2025 留出指标未计算。见 [CSI300 因子测试](../../docs/alphacrafter/CSI300_FACTOR_EXPERIMENT.md) 和 [数据审计](../../docs/alphacrafter/CSI300_DATA_AUDIT.md)。

默认仍为单轮生成。增加 `--search-rounds` 可启用有限预算的研究闭环：

```bash
python3 quant-method/alphacrafter/miner_lite.py \
  --llm-model deepseek-chat \
  --llm-mechanism-first \
  --search-rounds 3 --search-budget 30 --search-batch-size 10 \
  --search-folds 3 \
  --output-dir quant-method/machine-learn/data/qlib/miner_feedback_new
```

需要配置模型环境变量。LangGraph 会在每轮并行分配提案，候选槽位由 `search-budget` 和 `search-batch-size` 控制。要跑满三轮，预算应覆盖三批请求。重复或不足的提案也消耗槽位，模型超额返回时截断。

搜索器仅接收训练窗口的行，先截断跨训练期末的标签，再将交易日均分成 `search-folds + 1` 个连续块。第一块作初始方向估计；后续每折用此前所有块的已兑现 1 日标签定方向，评价下一块的 1/5 日表现，并在每块末尾分别 purge。每块至少需要 5 个交易日（实际研究应使用远长于此的窗口）。反馈包含各折 IC、Rank IC、ICIR、命中率、覆盖率、换手及失败原因；后续提案接收此前全部反馈，跨轮按表达式与 ID 去重。

`search_feedback.json` 保存每轮预算、该轮收到的反馈候选 ID 和逐候选诊断。全部唯一候选冻结后才进入原训练/验证准入逻辑。搜索折已用于自适应研究，验证和留出指标只作后续评估。

LLM 不需要修改验证器，只需输出候选 JSON：

```json
[
  {
    "candidate_id": "volume_reversal_20",
    "op": "difference",
    "features": ["volume_ratio_20d", "volume_volatility_20d"],
    "hypothesis": "成交量冲击和成交量稳定性的差异具有短期预测力"
  }
]
```

然后运行：

```bash
python3 quant-method/alphacrafter/miner_lite.py \
  --candidate-file candidates_from_llm.json
```

候选可以使用安全 AST 表达式；所有表达式都会经过 schema、深度和窗口校验，避免执行任意 LLM 代码。启用 LLM 时默认运行 3 个专业 Miner agent，分别关注动量/反转、波动/成交量和复合信号，最后按表达式去重。

当前验证器同时评估 1 日和 5 日前瞻收益，并记录 IC、ICIR、Rank IC、Rank ICIR、Hit Ratio、Coverage 和横截面排名 Turnover。默认准入门槛遵循论文：1 日 IC/Rank IC > 0.015、ICIR/Rank ICIR > 0.20；5 日对应阈值为 0.025/0.25；方向调整后的 Hit Ratio > 0.60、Coverage > 0.90、Turnover < 0.40。可通过 `--min-train-ic`、`--min-valid-ic` 等参数显式覆盖 IC 门槛。

```bash
python3 quant-method/alphacrafter/miner_lite.py \
  --min-coverage 0.90 \
  --max-turnover 0.40
```

旧版特征文件如果没有 `target_5d`，Miner 会从 `return_1d` 安全推导；重新运行 `build_features.py` 会直接生成该标签。详细多周期指标写入 `candidate_metrics.csv` 和 `report.md`。

因子库持久化到 `factor_library.json` 和按日期归档的 `snapshots/`；已有因子通过 registry 继承，默认每 90 天到期重验。`--as-of YYYY-MM-DD` 同时约束所有可见数据与维护时点。快照不可覆盖，同一截止日重跑不同实验请使用新目录；滚动训练/验证窗口目前需调用者显式传入。

当前还支持安全的因子 DSL/AST，不执行 LLM 返回的任意代码。例如：

```json
{
  "candidate_id": "return_5d_ts_zscore",
  "features": ["return_5d"],
  "expression": {"op": "ts_zscore", "feature": "return_5d", "window": 20}
}
```

允许的时间序列算子包括 `ts_mean`、`ts_std`、`ts_sum`、`ts_min`、`ts_max`、`ts_quantile`、`ts_delta`、`ts_slope`、`ts_rsquare`、`ts_resi`、`ts_zscore`、`ts_rank` 和 `ts_corr`，另有 `abs`、`log` 及安全算术组合，窗口限制为 2–252 个交易日。模板模式可用 `--max-temporal` 控制时间序列候选数量。

也可以显式启用 MinerLLM 作为候选生成器；LLM 只负责提出 JSON，后续验证和准入逻辑完全相同。DeepSeek 使用内置的 OpenAI-compatible 客户端，不需要安装 LiteLLM：

```bash
export DEEPSEEK_API_KEY=...
python3 quant-method/alphacrafter/miner_lite.py \
  --llm-model deepseek-chat \
  --llm-count 40
```

也支持 `deepseek/deepseek-chat`、`deepseek-reasoner`。可用 `--llm-agents` 调整专业 agent 数量。启用 LLM 候选生成需要安装 LangGraph，由 `Send` 并行派发提案并汇总结果。

```bash
python3 -m pip install -r quant-method/alphacrafter/requirements.txt
python3 quant-method/alphacrafter/miner_lite.py \
  --llm-model deepseek-chat \
  --llm-agents 3 \
  --llm-count 40
```

LangGraph 只负责候选生成编排；候选返回后仍经过相同的 AST 校验、去重、IC/ICIR 准入和因子库维护。其他模型名仍通过 LiteLLM 调用，例如：

```bash
python3 -m pip install litellm
export ANTHROPIC_API_KEY=...
python3 quant-method/alphacrafter/miner_lite.py \
  --llm-model anthropic/claude-sonnet-4-5 \
  --llm-count 40
```

默认不调用外部模型，使用可复现的模板生成器。API key 只从环境变量读取，不会写入输出文件。因子库现在保存每次再验证的 `validation_history`，注册表保存 `run_history` 和淘汰因子的最后失败指标。

### 单 Agent 研究入口

在核心环境中可通过 Python 运行一次研究对话。调用方提供信息截止日和已筛选的可用字段。Agent 可以查询这些字段、用因子 DSL 校验表达式，再根据工具结果修正提案。通过 `on_event` 可观察文本增量、工具调用及结果。返回的 `messages` 可在追加下一条用户消息后继续使用，因子评估和准入仍由 Miner 执行。

```python
from datetime import date
from os import environ

from alphax.agent_model import ChatCompletionsModel
from alphax.research_agent import Message, ResearchContext, run_agent

model = ChatCompletionsModel.deepseek("deepseek-flash", environ["DEEPSEEK_API_KEY"])
context = ResearchContext(date(2022, 12, 30), ("return_5d", "volatility_20d"))
result = run_agent(model, [Message("user", "提出并校验一个低波因子的窗口变体。")], context)
print(result.answer or result.reason)
```

自定义端点可使用 `ChatCompletionsModel(model, base_url, api_key)`，端点须支持 Chat Completions 的流式函数调用。可运行 `make test-alphacrafter` 在无网络请求的测试用例中复现工具校验失败后修正表达式的过程。

### 本地研究会话与配对评估

用 `run_research_session.py` 将单 Agent 对话和实验记录保存在同一个本地目录。先写研究范围文件 `scope.json`，路径相对于该文件。股票池以面板各交易日包含的证券为准，`universe` 用于识别该股票池和匹配研究记忆。面板须包含 `target_open_close`、`target_open_close_5d` 和对应的显式标签结束日，训练窗口端点与截止日须出现在参考交易日历中。可选的 `memory_db` 指向已有 Miner 研究记忆文件，供会话只读检索。

```json
{
  "market": "us",
  "universe": "sp500-membership",
  "panel": "features.csv.gz",
  "calendar": "calendar.csv",
  "train_start": "2022-01-03",
  "train_end": "2022-12-29",
  "as_of": "2022-12-30"
}
```

下面的命令适用于 `quant-method/alphacrafter` 目录。默认模型凭据读取 `DEEPSEEK_API_KEY`。创建会话时可传入 `--model` 和 `--base-url` 使用兼容端点，凭据改读 `ALPHAX_LLM_API_KEY`。`list` 按创建时间从新到旧输出同一 `--store` 下的会话概览，包含 `session_id`、`universe`、`as_of` 和 `created_at`，无需模型密钥。

```bash
python run_research_session.py --store ./research-local create --scope scope.json
python run_research_session.py --store ./research-local list
# 将 create 输出中的 session_id 赋给 SESSION_ID
python run_research_session.py --store ./research-local send "$SESSION_ID" \
  --request-id first --message '校验两个低波因子窗口并登记配对评估，请返回实验 ID。'
python run_research_session.py --store ./research-local show "$SESSION_ID"
# 将 evaluations 中的 evaluation_id 赋给 EVALUATION_ID
python run_research_session.py --store ./research-local evaluate "$SESSION_ID" "$EVALUATION_ID"
python run_research_session.py --store ./research-local send "$SESSION_ID" \
  --request-id followup --message "读取实验 $EVALUATION_ID，解释 1 日和 5 日的表现差异。"
```

`evaluate` 将同一批有效股票和日期上的训练期指标发布到独立的 `result.json`。结果同时记录两条表达式各自在训练窗的覆盖率。重复执行已发布的实验会返回同一个产物。重新打开会话使用相同的存储目录和会话 ID。重试同一条消息沿用原请求 ID，新问题使用新请求 ID。

旧会话自动迁移为 `main` 分支。用 `show` 查找已完成的轮次 ID，再从该轮派生分支。不同分支共用会话范围和实验引用，各自保留后续对话。进入长会话时，服务自动压缩早期历史并保留原文和证据引用。

```bash
python run_research_session.py --store ./research-local fork "$SESSION_ID" --turn-id "$TURN_ID" --name "长窗口对照"
python run_research_session.py --store ./research-local branches "$SESSION_ID"
python run_research_session.py --store ./research-local show "$SESSION_ID" --branch "$BRANCH_ID"
python run_research_session.py --store ./research-local send "$SESSION_ID" --branch "$BRANCH_ID" \
  --request-id long-window --message '沿这个分支检验更长的窗口。'
```

### 独立因子验证与晋升

研究者可把 Agent 提出的计划送入独立验证。先在 TUI 确认计划，或运行 `approve-plan <实验 ID> <修订号>`。然后冻结一个验证协议。每个计划修订冻结一个候选和一个预测周期，同窗的全部确认检验在查看结果前登记，在同一固定面板和交易日历上运行。面板须覆盖独立窗口。窗口起点必须晚于会话的 `as_of` 和研究者申报的 `seen_through`，后者是此前已用于观察、比较或调参的数据截止日。

例如将以下内容保存到会话存储目录下的 `validation.json`。日期和门槛按研究计划提前确定。

```json
{
  "validation_start": "2023-01-03",
  "validation_end": "2023-12-29",
  "seen_through": "2022-12-30",
  "horizon": "5d",
  "min_delta_rank_ic": 0.01,
  "min_paired_sessions": 100,
  "min_coverage": 0.8
}
```

```bash
# 在 quant-method/alphacrafter 目录，STORE 指向原始研究会话目录
python run_research_session.py --store "$STORE" freeze-validation "$EXPERIMENT_ID" 1 --config "$STORE/validation.json"
# 从输出取得 VALIDATION_ID
python run_research_session.py --store "$STORE" validate-candidate "$VALIDATION_ID"
python run_research_session.py --store "$STORE" show-validation "$VALIDATION_ID"
python run_research_session.py --store "$STORE" promote-candidate "$VALIDATION_ID"
python run_research_session.py --store "$STORE" export-candidate "$VALIDATION_ID" --output "$STORE/promoted.json"
```

多个候选使用 `freeze-validation-family --config "$STORE/family.json"`。配置的 `policy` 是上面的验证参数，`members` 是含 `experiment_id`、`revision` 的列表。可把已有的开发尝试台账放在 `development_attempts`，每项保存 `id` 和 `outcome`，后者可取 `advanced`、`rejected`、`duplicate`、`failed`、`interrupted` 或 `unfilled`。单候选可继续使用 `freeze-validation`。一次执行会评估整个确认族，可用 `show-validation-family <ID>` 查看名单、台账和结果。

验证剔除窗末之后才兑现的标签，用共同股票样本计算逐日配对 Rank IC 差值，以预先登记的最小增量为单侧检验阈值。Newey–West/Bartlett HAC 估计不确定性，保留交易日间隔。默认滞后为 1 日标签的 1 个交易日、5 日标签的 4 个交易日，可在冻结前提高 `hac_lags`。确认族用 5% 水平的 Holm 校正，没有可估计 p 值的成员仍计入校正。通过还要求变体 Rank IC 为正，并满足样本量和覆盖率门槛。HAC 是依赖样本条件的近似，短序列和零方差序列归为证据不足。

通过、拒绝及证据不足都留在 `candidate-validations/<ID>/report.json` 并关联原修订。同窗不可补开确认族，已执行的重叠训练诊断也会阻止确认。候选在确认族的每份报告都可校验后才可晋升。此前已晋升的记录仍可复用，旧版单项报告须在新窗口重新验证才可取得新晋升。

研究者记录晋升后，可用 `run_pipeline.py --candidate-file "$STORE/promoted.json" --research-store "$STORE"` 把导出候选送入批量流程。流水线核对发布记录和证据指纹，初始因子截止日须至少到达验证窗末日，候选还需过 Miner 自身的准入规则。这一版的校正范围是已登记的确认族。开发期台账与系统外数据曝光仍须由研究者如实记录。DSR、PBO 和组合增量门禁留在策略层。

### 最终留出期防火墙

为研究服务与 CLI 配置同一权威存储 `ALPHAX_RESEARCH_STORE="$STORE"`。研究阶段使用截断到开发期的数据副本，完整评估面板和最终产物由评估操作者保管。若研究和评估进程共用一台机器，使用独立系统账户或数据挂载限制原始文件读取，并保护 SQLite 的写权限。

```bash
python run_research_session.py --store "$STORE" seal-holdout "$SESSION_ID" \
  --panel "$PRIVATE_PANEL" --start "$HOLDOUT_START" --end "$HOLDOUT_END" \
  --seen-through "$DEVELOPMENT_END"
```

评估者运行 `run_pipeline.py --research-store "$STORE" --final-holdout-id "$SEAL_ID"`，同时传入对应面板、日历、窗口与新的私有输出目录。正式运行先提交策略配置和因子快照，再绑定封存编号并只执行一次最终评估。中断可沿原检查点续跑，新的策略或运行需要新的窗口。命令行只显示完成状态和封存编号，收益与持仓写入权限为 `0700` 的目录。

启用权威存储后，研究会话、Miner 和验证协议会拦截已封存的数据窗口，已标记的最终留出报告无法通过候选文件、研究简报、研究记忆或周频反馈入口回流。普通批量流程的历史留出结果仍可回看。人工复制结果到自由文本、外部脚本直接读原始文件属于部署和研究流程的权限边界。

### 研究知识图谱

Agent 可以通过 `lookup_research_knowledge` 在本地 SQLite 中检索同一市场和股票池的历史假设。图谱复用原有实验修订、确认族和报告，保留变更表达式、窗口、判定门槛和可追溯的证据 ID。训练诊断属于探索证据。正式确认区分支持、点估计未达到门槛和证据不充分。同一确认族或重叠窗口不能算作独立复现。复现要求相同的对照、变体、目标、周期和最小效应在至少两个独立窗口中获得支持。

```bash
python run_research_session.py --store "$STORE" lookup-knowledge "$SESSION_ID" --keyword 波动率
python run_research_session.py --store "$STORE" lookup-knowledge "$SESSION_ID" --experiment "$EXPERIMENT_ID" --revision 1
python run_research_session.py --store "$STORE" review-knowledge-link "$LINK_ID" approve
```

Agent 只能提出 `same_hypothesis` 或 `related_hypothesis` 关系。研究者通过最后一条命令确认，也可以用 `reject` 拒绝。确认关系不会改写原实验。计数包含已登记的诊断重试、已知失败与中断，以及确认族中申报的开发尝试。不在 AlphaX 中登记的尝试需要另行记录。

证据窗口、报告的可见日期与已审核关系均受会话 `as_of` 限制。已有确认报告迁移时以首次索引日期为可见日期。最终留出权限、报告指纹和共同样本规则仍然适用。市场条件来自已记录的研究范围和窗口，市场状态的因果解释需另做验证。

### 因子池增量确认

`FactorPoolOptimizer` 比较现有因子池和逐个加入候选后的预测表现。使用同一研究会话固定的数据面板及训练窗口。在确认前指定 `baseline` 和 `candidates`，两者都是含 `id` 和安全因子 AST `expression` 的列表。使用上文独立验证的 `policy` 格式指定确认窗口、已观察截止日、最小 Rank IC 增量、样本和覆盖要求。

```json
{
  "baseline": [{"id": "momentum", "expression": {"op": "feature", "feature": "return_20d"}}],
  "candidates": [{"id": "volume", "expression": {"op": "feature", "feature": "volume_ratio_20d"}}],
  "policy": {
    "validation_start": "2023-01-03", "validation_end": "2023-12-29",
    "seen_through": "2022-12-30", "horizon": "1d",
    "min_delta_rank_ic": 0.01, "min_paired_sessions": 100, "min_coverage": 0.8
  }
}
```

```bash
python run_research_session.py --store "$STORE" freeze-factor-pool "$SESSION_ID" --config "$STORE/pool.json"
# 从上一步输出取得 POOL_RUN_ID
python run_research_session.py --store "$STORE" confirm-factor-pool "$POOL_RUN_ID"
python run_research_session.py --store "$STORE" show-factor-pool "$POOL_RUN_ID"
```

训练期报告包含逐日秩相关、基于平均绝对相关性的完全链接聚类，以及从候选和标签秩中分别扣除基线因子解释部分所得的偏秩相关。确认时使用固定岭回归。每个候选的两组模型在同一批训练行拟合，在同一批确认行比较。每日特征排名先按当时可见的完整因子值形成，两组共同使用已经兑现的标签。各候选可能有不同的共同样本，报告逐项记录覆盖率、日期数和最后一个使用的标签结束日。

确认族沿用 HAC 和 Holm 校正，报告区分增量获得支持、增量未得到支持及证据不足。同窗不能另开单因子或因子池确认，已封存的最终留出期也不能用于该实验。报告和冻结的基线版本保存在 SQLite 中。确认结果用于判断候选对该预测模型的增量，组合准入还需要独立的扣费验证。行业和风格暴露、逐项剔除消融与组合稳定性尚未接入这条命令。

### 因子池与固定模型族联合实验

在 `freeze-factor-pool` 的配置中增加 `models` 即可登记一组预测模型。保留原有的 `baseline`、`candidates`、`policy`，以及可选的本地搜索来源 `search_id`。下例是需要合并到原配置的字段，`core` 替换为基线中的因子 ID。

```json
{
  "portfolio_top_k": 10,
  "models": [
    {"id": "linear", "family": "ridge", "features": ["core"], "target": "rank",
     "sample_weight": "equal_session", "lookback": 120, "refit_every": 20,
     "params": {"penalty": 0.01}},
    {"id": "trees", "family": "xgboost", "target": "raw",
     "params": {"max_depth": 3, "n_estimators": 50, "learning_rate": 0.03, "loss": "pseudo_huber"}}
  ]
}
```

每个模型用指定基线特征拟合对照组，逐一添加候选后在相同股票和日期上重新拟合。模型列表上限为 8，跨全部模型和候选统一做 Holm 校正。每项结论衡量该候选对指定模型的增量。不同模型若选择不同特征或样本，不能用各自的候选增量推断模型本身更优。

在配置顶层设置 `"reference_model": "linear"` 可同时检验更换模型配置的增量。所有模型需登记相同的基线特征。对每个候选，程序固定增广特征集，在共同验证样本上比较挑战模型与参照模型的预测和 Top K 组合。报告的 `model_comparisons` 保存这些比较，并与候选增量检验一起做 Holm 校正。若模型同时改变了目标、权重或训练窗口，结论对应整套配置。

预测周期沿用 `policy.horizon` 的 1d 或 5d。学习目标支持原收益 `raw` 和逐日截面排名 `rank`。权重支持等样本 `uniform` 和等交易日 `equal_session`。默认在开发窗拟合一次，指定 `refit_every` 后按验证交易日滚动重训，只使用原开发窗和已过去的验证日中、在本次信号日前已经兑现的标签。开发窗与验证窗之间的空档不参与训练。每次拟合记录首个信号日、样本数和最后标签兑现日。模型配置、特征 AST、引擎版本和代码版本一起冻结。XGBoost 需安装项目的 qlib 可选依赖。

报告含每个候选的配对 Rank IC 增量，以及固定 Top K 等权组合的逐日毛目标收益差和重合持仓数。组合先选股再检查标签，两组任一持仓缺标签时跳过该对日期。5 日目标可能重叠，报告只计算信号日均值。每项比较的 `predictions.path` 指向经过指纹登记的 Qlib CSV。将其传给 `qlib_portfolio_backtest.py --predictions`，选择 `--signal-column prediction` 或 `control_prediction`，并指定验证期起止日期，可分别回放两组组合。

完成 `confirm-factor-pool` 后，用以下命令把一项比较交回 Miner。将输出文件传给下一轮 Miner 的 `--research-brief-file`，并设置 `--research-market`。反馈必须在新训练截止日之前或当日已经可用，新验证窗必须晚于反馈窗口。

```bash
python run_research_session.py --store "$STORE" model-feedback "$POOL_ID" --model trees --candidate "$CANDIDATE_ID" > model-feedback.json
```

设置 `reference_model` 的实验还会输出 `joint_attribution`。A 和 B 使用原池，C 和 D 使用增广池。A、C 用参照模型，B、D 用挑战模型。四组在共同股票和日期上报告两个因子效应、两个模型效应和交互效应。1 日实验可设置 `cost_rate`，在下一交易日开盘等权买入、收盘平仓，按成交金额收取标准和双倍成本。报告包括逐笔账本、年度净收益、换手、费用、回撤和累计收益差。共享缺失交易日会记录在报告中。该回放取自面板标签，Qlib 行情回放仍需指定实际行情和成交约束。

下一轮可以用 `parent_run` 记录父实验。系统核对市场、股票池、面板、日历、周期及可用日期，记录原池与新池的差异。新增基线因子需要在父实验获得增量支持。可以继续使用原池来验证替代候选。

### 假设驱动的本地因子搜索

向 Agent 描述假设、种子表达式和允许的变异，它可用 `register_factor_search` 登记。也可以将下列配置放在会话存储目录的 `search.json`，由 CLI 登记。

```json
{
  "directions": [{
    "id": "volume",
    "hypothesis": "成交量冲击的预测信息可能在更短窗口更强。",
    "seeds": [{"op": "ts_mean", "feature": "volume_ratio_20d", "window": 10}],
    "fields": ["volume_ratio_20d"],
    "operators": ["ts_mean", "ts_std", "rank", "difference"],
    "windows": [5, 10, 20]
  }],
  "budget": 48,
  "folds": 3,
  "shortlist_size": 6
}
```

可选的 `reference_factors` 接收已知因子的 `id` 和 `expression` 列表，作为去重参照。

```bash
python run_research_session.py --store "$STORE" register-factor-search "$SESSION_ID" --config "$STORE/search.json"
# 从登记结果取得 SEARCH_ID
python run_research_session.py --store "$STORE" run-factor-search "$SEARCH_ID"
python run_research_session.py --store "$STORE" show-factor-search "$SEARCH_ID"
```

研究者可通过 CLI 启动，Agent 也可通过同一会话的 `run_factor_search` 启动或续跑。程序按窗口、兼容算子和同方向种子组合生成局部变体。每个名额都有记录，重复、失败和中断也占预算。同一编号可从已有记录续跑。评估只使用训练期已兑现标签，短名单按 1 日目标的逐折稳定性排序，报告同时保留 5 日指标。输出在足够共同样本上过于相似时只保留排名靠前者。封存留出窗和未揭晓的确认窗都禁止用于搜索。

默认 `scheduler: "feedback"`。每轮先给各个仍有候选的方向一个名额，再按上一轮通过稳定性和输出去重的候选数占该方向尝试数的比例分配额外名额。权重为 1 加上该比例乘 2 向上取整，每次尝试记录 `direction_weight`。通过 `scheduler: "round_robin"` 可固定等权轮转。也可设置 `scheduler: "ucb"`，以每个方向的首个种子为对照，使用已成熟训练折的 Top 10 开盘到收盘配对净增量分配预算。`cost_rate` 默认每边 1 基点，连续奖励以 1 个百分点为尺度并截断到 [-1, 1]。优先给每个可用方向两次探索机会。重复或失败尝试占用预算。

方向可登记 `required_fields` 和 `expected_sign`。前者要求种子和变体包含列出的全部字段。后者取 1 或 -1，要求原始 1 日 Rank IC 在至少两个覆盖率达到 90% 的有效训练折上可测，且所有这些折均符合预期符号。证据不足或符号不符会记录原因并停止扩展该候选。这两项检验针对研究者从经济假设中提取的可检验条件。

Agent 可从同一会话用 `show_factor_search` 读取进度和候选摘要。完整报告中 `pool_candidates` 可作为因子池确认的 `candidates`，并在池配置中加上 `search_id` 以核对表达式、保留来源和尝试台账。为确认族准备配置时也可引用报告中的 `development_attempts`。本地搜索结果属于开发证据，正式确认需使用独立窗口。

### 研究会话终端界面（TUI，可选）

TUI 位于仓库 `report/tui/`（TypeScript + React + Ink），需要 Node.js `^22.19 || >=24` 和 npm；核心 Python 环境不安装 Textual。首次使用先安装核心 Python 环境和 Node 依赖并构建：

```bash
python -m pip install --require-hashes -r requirements/core.lock
python -m pip install --no-deps --no-build-isolation -e .
npm --prefix report/tui ci
npm --prefix report/tui run build
```

从仓库根目录启动：

```bash
./tui
./tui --session "$SESSION_ID" --branch "$BRANCH_ID" --theme quiet-quant
ALPHAX_TUI_STORE=/path/to/store ./tui
```

也可以通过 `python quant-method/alphacrafter/run_research_session.py --store <目录> tui [--session ID] [--branch ID] [--theme NAME]` 启动兼容入口；它把参数转发到同一 TypeScript CLI。缺少 Node 或构建产物时在打开存储前给出安装/构建提示并退出。

TypeScript UI 只负责终端展示、交互状态、布局/主题/偏好和临时流式草稿；Python 侧 `alphax/tui_bridge.py` 通过 stdio JSON Lines 协议提供会话、分支、流式 `send`/取消、配对评估与恢复，继续作为 SQLite、模型调用、评估、锁、权限、端点和凭据规则的真源。与 CLI/Web 交替打开同一 `--store` 不需要同步或迁移；浏览已有会话无需模型密钥，发送消息时才按现有规则要求模型密钥和有效端点。

桥接协议同时提供 Phase 1 实验注册表接口：`list_experiments`、`get_experiment`、`approve_plan`、`edit_plan`、`reject_plan`、`reproduce_experiment` 和 `compare_experiments`。计划确认、编辑、拒绝与复现返回更新后的实验详情，研究轮次运行中会以 `busy` 拒绝这些修改；配对评估必须关联已批准计划的活动修订，评估前再次校验代码、范围快照和固定输入指纹。旧版无证据评估仍可读取和运行，但不会出现在实验注册表中。

**功能**

- 空会话首页显示带原创 5 行字符徽记（窄屏自动切换 3 行紧凑版）与 `A workspace for quantitative discovery.` 定位语的 `AlphaX` Welcome 启动页：三项可交互研究任务建议（因子发现 / 稳健性评估 / 历史实验对比）、可直接输入问题的 Composer；`Enter` 使用内置 S&P 500 默认 scope 创建真实会话并发送问题；`Ctrl+N` 打开快速开始自定义参数（`a` 高级设置）；Welcome 始终是稳定启动页，已有会话按 `Tab` 进入会话列表，列表内 `Esc`/`Tab` 返回 Welcome。
- 有会话时首页按创建时间从新到旧列出股票池、信息截止日和创建时间，输入即时筛选。
- 会话页采用 Quiet Quant 工作台：转录投影真实轮次、Markdown、工具调用摘要（`Ctrl+O` 展开参数/输出）、上下文压缩、流式回复与失败/取消原因；`RESEARCH RESULTS` 展示真实训练期配对诊断（1d/5d control / variant / Δ 的 Rank IC、ICIR、Turnover、paired rows/sessions）。
- Inspector 展示真实 Agent 状态、scope/训练窗口/特征数、`EVALUATIONS` 评估列表（保留选择、启动/重试与详情）、只读 `EXPERIMENTS` 摘要、来自 `model_finished.usage` 的 token 统计、已完成评估产物和运行信息；待确认/当前计划以紧凑只读 `RESEARCH PLAN` 区块显示。宽屏（≥93 列）分栏，窄屏 `Ctrl+B` 打开独立视图。40 列保留核心内容，低于 32 列显示“终端窗口过小”占位。
- Phase 1 研究计划与实验注册表：Agent 提出 `Research Plan` 后自动打开待确认浮层（`Enter` 批准、`e` 编辑生成新 revision 回到待确认、`Esc` 拒绝并保留审计）；只有已批准且指纹/范围未漂移的活动 revision 才能提交配对评估并绑定证据。`Ctrl+R` 打开跨会话的全局 `◇ EXPERIMENTS` 注册表：`↑/↓` 选择、`Space` 最多勾选 2 个、`d` 对比真实 diff、`r` 复现选中实验、`Enter` 查看只读详情（协议、scope、指纹、代码版本、证据、产物与 Checks）、`Esc` 关闭/返回。复现子实验始终回到 `awaiting_confirmation`，不继承旧批准或证据。无证据主指标显示 `—`，无真实样本外/成本/生存偏差证据的 Checks 保持 `Pending/Unverified`，不会伪造通过；运行中禁止计划变更并在浮层内显示 bridge 错误。旧版会话评估历史仍通过 `/history` 打开并用真实评估指标做差异对比（不会生成虚构的年化/回撤/净值）；`/refresh` 重新读取并恢复外部占用或 `interrupted` 状态。当前研究会话仅提供训练期配对诊断，界面明确标注“非样本外回测 / 无年化收益 / 最大回撤 / 净值曲线数据”；旧版无证据评估不出现在注册表中。
- 转录可滚动且流式输出不强制拉回底部；`/` 命令面板、`@` 产物补全、输入历史和 `Tab` 焦点切换全部可用；长会话只渲染尾部窗口，`Ctrl+E` 加载更早轮次。退出会取消活动请求、有限等待后台 worker 并恢复终端。

**按键与命令**

| 场景 | 按键/命令 | 行为 |
| --- | --- | --- |
| 通用 | `?` | 输入框为空时打开帮助浮层；`Esc` 关闭 |
| 通用 | `/sessions`、`/new`、`/branch`、`/evals`、`/history`、`/artifacts`、`/refresh`、`/cancel`、`/theme`、`/help`、`/quit` | 命令面板入口；`/history` 为旧版会话评估历史（legacy）；未知 `/` 命令按普通消息发送 |
| 通用 | `Ctrl+B` / `Ctrl+R` / `Ctrl+O` / `Ctrl+E` | Inspector 开关 / 全局 Experiments Registry / 执行详情 / 加载更早轮次 |
| 通用 | `Tab` / `Shift+Tab` | 循环焦点：Composer → Transcript → Inspector |
| Welcome 首页 | `↑`/`↓`、`Enter`、输入问题、`Ctrl+N`、`Tab`、`Ctrl+C` | 选择研究建议 / 启动研究 / 输入自定义问题 / 打开快速开始 / 查看已保存会话 / 退出 |
| 会话列表 | `↑`/`↓`、`Enter`、`n`、输入文字、`q` | 选择、打开、新建、筛选、退出（筛选为空时 `n`/`q` 生效） |
| 新建会话 | `Enter` / `a` / `Tab` / `Esc` | 快速开始直接创建 / 进入高级设置 / 切换高级字段 / 返回或取消 |
| 输入框 | `Enter` / `Shift+Enter` / `Ctrl+J` | 发送 / 换行（命令面板打开时 Enter 执行选中命令，Tab 补全） |
| 输入框 | `↑`/`↓` | 无补全时浏览已提交输入历史 |
| 运行中 | `Esc` / `Ctrl+C` | 请求取消当前轮次，界面不退出 |
| 空闲 | `Ctrl+C` | 清空草稿；空输入连续两次确认退出 |
| 空闲 | `Ctrl+D` | 空输入连续两次确认退出 |
| Transcript 聚焦 | `↑`/`↓`、`PgUp`/`PgDn` | 滚动转录；不强制跟随最新输出 |
| Inspector 聚焦 | `↑`/`↓`、`Enter` | 选择配对评估，启动/重试或打开详情 |
| Research Plan 浮层 | `Enter` / `e` / `Esc` | 批准 / 打开编辑器（`Tab` 切字段、`Enter` 保存新 revision、`Esc` 取消编辑）/ 拒绝当前 revision |
| Experiments Registry | `↑`/`↓`、`Space`、`Enter`、`d`、`r`、`Esc` | 选择 / 勾选最多 2 个实验 / 只读详情 / 对比已选 2 个实验 / 复现选中实验 / 关闭；详情与对比中 `Esc` 返回 Registry |
| 浮层 | `↑`/`↓`、`Enter`、`Esc`、`Ctrl+O` | 浮层独占按键；历史浮层可展开/收起表达式；逐层关闭 |

**Quiet Quant 主题与偏好**

缺省主题为 `quiet-quant`：固定语义 token（背景 `#101715`、表面 `#19231E`、边框 `#303C35`、正文 `#D6DED5`、弱化 `#84958B`、强调 `#B5CBA9`、成功 `#91B99B`、警告 `#D3B77C`、错误 `#D18C8C`），按终端能力自动降级到 256 色 / 16 色 ANSI；可选 `ansi` 强制 16 色、`auto` 等同 `quiet-quant`。旧偏好 `alpha-night` / `alpha-day` 读取时自动迁移为 `quiet-quant`。`/theme` 切换后会持久化到 `${XDG_CONFIG_HOME:-~/.config}/alphax/tui.json`；`--theme`、`ALPHAX_TUI_THEME`、`ALPHAX_TUI_COLOR`（`truecolor`/`ansi256`/`ansi16`/`none`）可覆盖。偏好文件只保存主题和键位等界面偏好，不保存任何模型密钥；损坏时回退默认值。`NO_COLOR` 或 `TERM=dumb` 会在进入界面存储前明确拒绝交互模式并给出提示（可改用 CLI 子命令）。模型/工具/会话文本进入终端前会剥离 ANSI/OSC 和控制字符。

**Quiet Quant 高保真原型**可用 `./tui --prototype` 或 `node report/tui/dist/cli.js --prototype` 启动（Stage 2）。原型覆盖一次完整模拟研究流程：输入问题或直接 `Enter` 启动 → 多 Agent 协作（Miner / Screener / Validator）→ 因子表（`Tab` 聚焦后 `s` 排序、`↑/↓` 选择、`Enter` 展开）→ 样本内外回测与带 `IS/OOS` 分界标记的 Braille 收益曲线 → Inspector 研究产物导航与只读预览（`Ctrl+B`；窄屏为独立视图）。会话区采用轻量时间线：`◆ You` 用户消息底带、`α AlphaX Agent` 状态行、`│` 轻轨内容与 `TOOLS` 摘要（`Ctrl+O` 展开参数/输出）、`◇ RESEARCH RESULT` 报告块；Inspector 仅展示当前 Agent 状态、进度、Scope、Context、Artifacts 与 Run，不重复转录区的 Agent 管道/产物列表。其他按键：`Ctrl+R` 实验历史与 ExperimentDiff、`Ctrl+O` 展开/隐藏执行详情、`Ctrl+T` 切换 Research/Review、`Shift+Enter`/`Ctrl+J` 换行、`PgUp/PgDn` 滚动、`/` 命令面板、`@` 产物引用、`?` 帮助、`Esc` 关闭/取消、`Ctrl+C` 取消/清空/双按退出。命令包括 `/run`、`/fail`、`/cancel`、`/history`、`/artifacts`、`/mode`、`/clear`、`/permission`、`/help`、`/quit`。所有任务、指标、曲线和产物均为模拟数据并在界面标注 `SIMULATED`，不代表真实回测。设计规范与原型截图见 [`report/tui/DESIGN.md`](../../report/tui/DESIGN.md) 和 `report/tui/docs/screenshots/`。

TUI 测试入口为 `make test-tui PYTHON=python`，运行 `report/tui` 的 Node/Ink 无头测试、启动器测试、原型测试和 Python 桥接测试；核心环境运行 `make test-alphacrafter` 不要求 Node 或 Textual。设计文档见 [`docs/superpowers/specs/2026-12-25-tui-typescript-design.md`](../../docs/superpowers/specs/2026-12-25-tui-typescript-design.md)，从 dsh-TUI 借鉴内容与 React/Ink 的 MIT 许可声明见 [`docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md`](../../docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md)。

### Miner 长期研究记忆

给已有的 `miner_lite.py` 命令追加 `--memory-db PATH --research-market us --memory-universe STOCK_POOL` 即可启用。每次成功运行会把因子 AST、假设及训练和准入期评估追加到 SQLite，多轮 LLM 搜索还会保存逐折反馈。留出期结果不写入记忆。模板和固定 JSON 运行可以积累证据，LLM 运行会在生成提案前检索并把结果交给 Agent。每个 prompt 默认最多收到 6 条，支持 `--memory-limit` 调整。输出目录的 `memory_recall.json` 保存实际提供给 Agent 的证据 ID、定向分发和本轮写入记录的 ID。

在 `quant-method/alphacrafter` 目录可导入已有搜索的逐折反馈。报告目录须同时包含 `candidates.json` 和 `temporal_audit.json`。导入和后续 Miner 使用相同的股票池标识，标识应包含成分股口径。

```bash
python -m alphax.miner_memory \
  --db ../machine-learn/data/qlib/miner-memory.sqlite \
  --search-feedback /path/to/previous/miner/search_feedback.json \
  --market us --universe sp500-membership-v1 --data-version SOURCE_PANEL_SHA256
```

重复导入同一批证据会保留首次入库时间。检索要求市场、股票池、目标和评估口径兼容，因子字段在本轮可用，且证据窗口结束日不晚于本轮训练截止。证据还必须在本轮 `--as-of` 日期之前入库。补录旧报告也使用实际导入时间，因此对旧日期的回放不会读到刚补录的证据。数据库中的历史失败是提案参考，候选准入仍由本轮独立评估决定。

### XGBoost 因子收益评分

这个独立的 CSI300 研究入口先训练一个共享 XGBoost，再给 Miner 的候选打分。训练标签是候选因子未来 **24 个月年化净收益率**。每期在信号日收盘按因子选前 30 只，下一交易日开盘等权建仓，持有 5 个交易日后按开盘价退出。每期全量进出，费用采用现有 A 股佣金、滑点和卖出印花税口径。缺入场报价的席位留现金，已有持仓缺退出报价则本期未知。两年窗口至少有 90% 的周度收益可观测才生成标签，年化按已观测周数计算。这个固定规则使用历史实际报价，成交能力和净值路径与完整 Trader 有差异。

训练用 2022 年之前已兑现的标签。模型参数固定后，分别在 2022–2023 和 2024–2025 与「按过去两年收益排序」比较。另保存四年区间的已实现收益。四年数据已有历史研究使用，这些结果属于回顾性验证。训练特征只读取预测日以前已兑现收益及候选 AST 的结构。

从仓库根目录训练，使用具备 XGBoost 和 h5py 的研究环境：

```bash
python quant-method/alphacrafter/factor_return_model.py train \
  --output-dir quant-method/machine-learn/data/qlib/factor-return-example --export-panel
```

默认从原始 CSI300 数据构造面板，并使用内建的 120 个研究候选。可用 `--candidate-file` 换成依赖同一面板字段的 Miner 候选。训练输出包括模型及输入指纹、训练标签、两个两年区间的预测与实测、四年汇总。

对一批已生成的候选打分：

```bash
python quant-method/alphacrafter/miner_lite.py \
  --factor-return-model quant-method/machine-learn/data/qlib/factor-return-example \
  --input quant-method/machine-learn/data/qlib/factor-return-example/weekly_labels.csv.gz \
  --candidate-file /path/to/miner/candidates.json --as-of 2025-12-31 \
  --output-dir quant-method/machine-learn/data/qlib/factor-return-ranking-example
```

评分模式输出按预测 24 个月年化净收益率排序的 `ranked_candidates.csv` 和可继续交给 Miner 的 `ranked_candidates.json`。它以指定信号日收盘为信息截止，不运行旧的 IC 准入流程或 Trader。

冻结训练覆盖与对照实验可以复用导出的面板和候选文件：

```bash
python quant-method/alphacrafter/run_factor_return_review.py \
  --panel quant-method/machine-learn/data/qlib/factor-return-example/weekly_labels.csv.gz \
  --candidate-file quant-method/machine-learn/data/qlib/factor-return-example/candidates.json \
  --output-dir quant-method/machine-learn/data/qlib/factor-return-review
```

工具先写入 `protocol.json`，再逐年和逐预测窗口统计成分覆盖、输入缺失、表达式预热或无定义、缺入场和退出报价。`quote_audit.json` 用原始开盘价和费用逐笔核对预先选定的周度样本。对照采用同一批已冻结候选，比较历史收益排序、原 XGBoost 和加入近期收益及市场状态的 XGBoost。除了全候选回顾，还单列训练中排除了防御风险、回撤及反转因子的结果，比较预测前 10 在过去两个两年窗口的实际净收益。`summary.json` 和 `top10.csv` 保存结果，回顾结果不作为未来验收。

## 扩展基本面和新闻数据

`build_features.py` 支持可选的 point-in-time CSV 面板，必须包含 `ticker` 和 `available_date`（没有时才使用 `date`）。数据只通过 as-of backward join 合并，不会使用发布日期之后的信息：

```bash
python3 quant-method/machine-learn/build_features.py \
  --fundamentals fundamentals.csv \
  --news news.csv
```

基本面字段会生成 `fundamental_*` 特征；新闻面板支持 `sentiment`/`sentiment_score`/`polarity`，生成每日 `news_count` 和 `news_sentiment`。缺失的外部数据不会被静默填充，最终由 Miner 的 Coverage 门槛处理。

## Screener-lite

Screener-lite 按过去 10 个信号日 Rank IC 动态筛选因子，要求这些标签已在当前日收盘前兑现；延迟/未知结束日时保守不筛选。默认只接受新版时间隔离快照，快照在 `as_of` 当日收盘可用，之前不产生信号。支持 `--library-history snapshots/` 逐日恢复准入/淘汰状态（见时间回放文档）。旧库仅可显式加 `--allow-retrospective-library` 做回溯诊断，不能作为无泄漏结果。以下静态库示例须先替换为新生成的库路径：

```bash
python3 quant-method/alphacrafter/screener_lite.py \
  --factor-library quant-method/machine-learn/data/qlib/alphacrafter_miner_persistent/factor_library.json \
  --output-dir quant-method/machine-learn/data/qlib/alphacrafter_screener_lite
```

输出的 `predictions.csv` 可直接用于 Qlib 组合回测；`selection.csv` 记录每天选中的因子、方向和权重，`regime.csv` 记录市场状态摘要。可以单独启用最新信号日的 DeepSeek regime judge：

```bash
python3 quant-method/alphacrafter/screener_lite.py \
  --factor-library quant-method/machine-learn/data/qlib/alphacrafter_miner_persistent/factor_library.json \
  --llm-regime-model deepseek-chat
```

当前 LLM regime 结果只写入 `regime.csv` 和 `registry.json`。语义 relevance Tool Calling `judge_factor_relevance` 已接入最新信号日的筛选循环：输入 regime 和因子 AST，返回 `relevant`、`confidence`、`reason`。历史日期仍使用确定性筛选，避免回测期间产生大量 API 调用。

```bash
python3 quant-method/alphacrafter/screener_lite.py \
  --factor-library quant-method/machine-learn/data/qlib/alphacrafter_miner_persistent/factor_library.json \
  --llm-regime-model deepseek-chat \
  --llm-relevance-model deepseek-chat \
  --llm-similarity-model deepseek-chat
```

## Trader-lite

Trader-lite 使用 Screener 的预测信号，搜索显式定义的长短组合配置（`beta`、`gamma`、`nlong`、`nshort`），在验证集选择配置，再对后续留出集做一次前向评估：

```bash
python3 quant-method/alphacrafter/trader_lite.py \
  --predictions quant-method/machine-learn/data/qlib/alphacrafter_screener_lite/predictions.csv \
  --output-dir quant-method/machine-learn/data/qlib/alphacrafter_trader_lite
```

输出 `positions.csv`、`portfolio_returns.csv`、`summary.json` 和运行参数。v2 按论文 Algorithm 3 最多验证 3 个配置；仅从 AR > 8%、Sharpe > 0.6、MDD > -8% 的配置中选取最高 Sharpe，**没有可行策略就保持现金**，不回退选取失败配置。输入日期必须严格分离，并剔除执行日跨过验证期末的标签。

默认 β=0.8，首个候选 γ=0.5；美国市场年无风险收益默认 3.81%，可用 `--annual-risk-free-rate` 修改。最大回撤包含初始净值，零波动 Sharpe 输出 `null`。`summary.json` 记录输入 SHA-256 和 pandas/numpy 版本。

**执行口径是日内代理，不是论文的持续持仓模拟器**：T 收盘产生信号，T+1 开盘建仓、收盘平仓，每日开平仓都按实际成交额收取 1bp；无信号时现金等待，不沿用旧仓位。选股不依赖未来标签是否存在，持仓收益缺失会报错，不能默认零收益。尚未模拟保证金、借券、流动性、滑点，也不执行 LLM 生成代码或连接券商。

注意：Screener 新增快照回放，但不能凭空恢复旧实验缺失的历史快照。用 2023 年参与筛选的因子产生 2023 年信号，再用于 Trader 验证，仍属于重复使用验证信息。需重新按时间顺序生成因子库；旧回算结果只能作为诊断。

滚动因子准入可运行：

```bash
python3 quant-method/alphacrafter/run_miner_walk_forward.py
```

完整回归测试（Miner、Screener、Trader 及特征生成/命令行集成）：

```bash
cd quant-method/alphacrafter
python3 -m unittest discover -v
```

特征生成和 Screener 现在保留没有未来标签的最新交易日；Screener 合成信号时任何成分缺失都保留为缺失，不再因因子顺序不同得到不同结果。旧特征/信号缓存不会自动更新，需要另行重建。

## 四因子与多 Agent 加权回测

四因子策略为核心仓，多 Agent 策略为探索仓。默认初始资金分配为 80% / 20%，用 `--agent-weight` 调整。两路分别按净值滚动，期间不划拨资金，实际权重随表现漂移。每日合并净值等于两个子账本的净值之和，等价于按前一日资金权重加权当日净收益。

1. 多 Agent Miner 生成候选，沿用上游准入流程，Screener 对通过准入的沪深 300 候选生成收盘分数。
2. 将获准的沪深 300 Screener `predictions.csv` 传给 `--approved-agent-signals`。入口兼容 `datetime,instrument,prediction` 和 `date,ticker,prediction`，检查历史成员、信号日和唯一性。调用方负责确认准入和信号来源。首个执行日需要上一个交易日的收盘信号，信号文件的末日最迟为最后执行日的前一交易日。
3. 若本窗口没有获准策略，使用 `--agent-cash`。Agent 子账本按冻结四因子实验的 A 股执行参数模拟，标准和双倍佣金及滑点分别输出。产物包含三路指标、合并逐日净值、Agent 交易和持仓，以及输入指纹。

```bash
python3 quant-method/alphacrafter/run_core_agent_blend.py \
  --core-dir quant-method/machine-learn/data/qlib/alphacrafter_positive_holdout_20261117 \
  --agent-cash --agent-weight 0.20 \
  --output-dir quant-method/machine-learn/data/qlib/alphacrafter_core_agent_blend
```

该入口从已完成的四因子实验读取窗口与成本设置。2024–2025 的数据已被观察，可用于链路回放。组合仍可能亏损，评估 Agent 增量需要预先冻结权重、准入与执行规则，并使用新的评估窗口。

## 四因子模板与替换对照

`candidates_four_factor_core_v1.json` 保存四项原始因子，使用 Miner 候选格式。配套周频研究入口按原公式生成信号，每个模板只改一个窗口参数，逐一替换组合中对应的一项。2022–2023 年的两档成本结果用于冻结一个变体，按最差年度扣费收益排序。随后在已观察过的 2024–2025 年回放四因子对照、替换后的四因子组合和只用所选模板信号的组合。三路采用同一执行配置，回放基准净值与历史四因子账本逐日复核。

```bash
python3 quant-method/alphacrafter/run_four_factor_template_research.py \
  --output-dir quant-method/machine-learn/data/qlib/alphacrafter_four_factor_templates
```

该入口使用 JSON 预设和确定性模板，研究的是单项替换的扣费表现。原 Miner 的 1 日和 5 日准入门槛不参与模板选择。

### 按频率初筛和周频替换准入

日频研究继续使用既有初筛。周频和月频研究各自使用从次日开盘起持有 5 或 20 个交易日的收益标签，并只在对应调仓日抽样。阈值写入 `research_pool.json` 的 `policies_by_horizon`。以下是初始研究门槛，正式短周期 Miner 入库仍按自身规则执行。

| 频率 | Rank IC | Rank ICIR | 方向命中率 | 覆盖率 | 调仓观察间的排名换手 |
|---|---:|---:|---:|---:|---:|
| 日频 | >0.015 | >0.10 | >55% | >90% | <40% |
| 周频 | >0.010 | >0.10 | >53% | >90% | <50% |
| 月频 | >0.010 | >0.08 | >52% | >90% | <65% |

周频四因子替换还需要在独立窗口内，同时通过标准与双倍佣金、滑点的对照。每档都要求净收益提高、最大回撤和最差年度收益不恶化。

### A 股 TraderHarness 选择调仓频率

运行 `run_medium_frequency.py --miner-dir <Miner 输出目录> --evaluate-strategies --output-dir <新目录>`，同一验证窗口内评估日频、周频、月频配置。日频 A 股使用次日开盘建仓和至少一个交易日的持仓锁，按开盘到开盘的标签研究；它与原日内 Trader 的开盘到收盘口径不同。没有候选因子或没有筛出信号的频率记为跳过。TraderHarness 在收益、Sharpe、回撤、执行约束合格者中选扣费后 Sharpe 最高的频率，同分优先调仓更慢的配置。完整选择写入 `strategy_selection.json`，无合格配置时返回空仓决策。

频率入口只从 Miner 的 candidates.json 和 registry.json 接收候选，支持 JSON、模板和 LLM 三种来源。候选用各频率的标签独立重评，Miner 旧的短周期入库结论不作为周频或月频准入。Python 量价字段可作为候选的输入。若表达式使用额外字段，通过 --feature-panel 提供按交易日和股票代码对齐的特征。历史实跑文件保留原命令和来源。

可用 `--factor-strength-rule any` 做宽松的单因子研究。每个频率的训练期和验证期各自满足 Rank IC、Rank ICIR、方向命中率中的至少一项，仍须满足覆盖率和排名换手要求。Screener 用该频率已兑现的近期标签，允许平均 Rank IC 为正、Rank ICIR 达标或方向命中率达标的因子参与合成，默认至少需要六期。默认 `all` 沿用原研究池和 Screener 行为。宽松模式评估的是研究池，成交后还有 Trader 的风险与执行检查。

### 周频四因子 XGBoost 对照

在沪深 300 频率研究中，可启用 XGBoost 作为备选打分器。运行前准备包含四个固定核心因子的 Miner 输出，并在当前 Python 环境安装 `xgboost`。

```bash
python -m pip install xgboost
python quant-method/alphacrafter/run_medium_frequency.py \
  --miner-dir "path/to/miner-result" \
  --evaluate-strategies --compare-weekly-xgboost \
  --output-dir "quant-method/machine-learn/data/qlib/weekly_xgboost_first_run"
```

模型使用 2019–2021 年已兑现的 5 个交易日开盘到开盘标签训练，参数固定为 25 棵树。等权和 XGBoost 使用同一组因子、同一周频成交配置，以及标准和双倍佣金及滑点。查看 `summary.json` 的 `weekly_xgboost_comparison`，其中包含两种打分器的收益、回撤、换手和同期沪深 300 价格指数收益。模型及训练配置写入 `weekly_xgboost.ubj` 和 `weekly_xgboost_model.json`。

此对照只评估已观察过的 2022–2023 年窗口。XGBoost 结果用于研究诊断，现有 Trader 准入继续按原规则执行。

### 组合指标初筛

`run_combination_metrics.py` 从 Miner 输出读取四因子核心及带 `control_id` 的替换候选，并使用频率研究产出的特征和开盘到开盘标签。它用原组合和每个单项替换做配对比较，分别输出组合 Rank IC、Rank ICIR、滚动窗口胜数、前 30 名最差一成持有收益、名单更换和覆盖率。前 30 名只按信号排，若有任一股票缺少已成熟收益，该日不进入配对持有收益统计。日、周、月以 1、5、20 个交易日分别采样。该入口不模拟成交，也不写入交易准入结果。

```bash
python3 quant-method/alphacrafter/run_combination_metrics.py \
  --miner-dir <Miner输出目录> --panel <频率研究的features_labels.csv.gz> \
  --calendar <qlib_day.txt> --start 2022-01-01 --end 2023-12-31 \
  --output <新报告.json>
```

A 股频率研究有两条并行资格路径。单因子按分频门槛进入动态 Screener。完整四因子及其单项替换直接评估等权组合分数，以分频 Rank IC、Rank ICIR、方向命中率、覆盖率、前 30 名名单更换率及可计算的尾部持有收益作为初筛。两条路径都使用 Miner 产出的成分，组合成员无需逐个通过单因子门槛。TraderHarness 把通过任一路径的策略放到同一验证窗口，完整组合以原权重交易，冻结结果包含策略 ID 和组合成员。

周频组合采用基于已观察样本校准的研究配置。组合初筛使用 2019–2020 年训练和 2021 年验证，Rank ICIR 门槛为 0.09，保留 90% 覆盖率要求。验证成交时，年化收益须 >2%、Sharpe >0.25、最大回撤幅度 <12%，且标准成本和双倍佣金、滑点均通过。其他频率与单因子路径沿用各自已有门槛。校准窗口的结果用于研究选择。

Miner 可用 `--llm-seed-file candidates_four_factor_core_v1.json --llm-model deepseek-chat`，以 JSON 原因子作对照，接受 LLM 生成的单项替换。每个提案必须引用对照 ID，只能换一个同族窗口字段或对原因子施加一个安全的时序变换。Miner 输出保留 JSON 对照和通过表达式约束的 LLM 变体，来源记录在候选审计。频率研究再按组合分数和执行指标决定是否进入周频策略。

四因子定向 LLM 模式为每个对照分配独立的 LangGraph 提案任务。允许同族窗口替换、原信号时序均值，以及防御信号的时序最小值或最大值。周频 LLM 替换须在训练期三个配对分段里至少两段提高组合 Rank IC，且前 30 名最差一成持有收益不恶化、名单更换增加不超过两个百分点，然后才与原因子比较验证期表现。

周频 Trader 比较会复跑原四因子作为对照。定向 LLM 替换必须在标准和双倍佣金、滑点下同时提高累计扣费收益，且最大回撤和每个日历年的收益均不恶化。逐年收益差和失败项记录在 `paired_execution`，并随周频反馈交给下一轮 Miner。通过这一轮表示通过历史研究对照，正式准入还需要独立窗口验证。

对于 XGBoost，`--llm-weekly-xgboost-feedback <replay_summary.json>` 可导入逐项增加因子的配对回放。Miner 按对照因子接收双成本收益、回撤、换手和逐年收益差，并跳过已测表达式。反馈窗口必须先于或结束于本轮信息截止日。XGBoost 增量和等权替换反馈可以同时启用。

生成这份证据时，向 `run_medium_frequency.py` 传入 LLM Miner 输出，并启用 `--evaluate-strategies --compare-weekly-xgboost-additions`。定向提案和开放式提案都可以作为第五项输入，与固定四因子模型配对。训练及评分使用该对照共有的完整样本。研究入口会跳过与核心因子或已评估候选在成熟训练样本上排名完全相同的输入，并记录原因。结果写入 `replay_summary.json`。有指定对照因子的记录可以导入下一轮定向 Miner。

开放式 Miner 可以启用 `--llm-xgboost-complement`，提示模型提出能补充四因子的信息，避免重复 XGBoost 已做的横截面排名，并说明潜在换手影响和可证伪条件。
该模式也可用 `--llm-weekly-xgboost-feedback` 读取上一轮开放式候选的配对结果，避免重复测试已观察过的表达式。

LLM 生成可启用 `--llm-mechanism-first`。每轮 Miner 先返回经济机制、对照组、预期方向、持有期和证伪条件，再按冻结的机制 ID 生成一条安全 AST。两步都会看到已知量价字段的计算口径和方向。机制及对应表达式写入 `economic_mechanisms.json`，表达式为空表示该机制没有对应的可用候选。当前校验检查机制字段与表达式 ID，经济含义和证伪条件仍需结合回放结果审查。

研究新增因子时可设 `--weekly-xgboost-augmentation-weight 0.25`，将当日四因子模型评分的百分位排名占比设为 75%，五因子模型占比设为 25%。默认权重为 1，直接使用五因子模型评分。实验开始前固定权重，并在后续窗口沿用。

加上 `--weekly-xgboost-augmentation-method factor_rank` 时，第二部分使用候选因子自身的横截面排名。两组使用同一个四因子模型，便于核对候选排名的贡献。回放反馈会记录采用的方法和权重。
使用 `residual_rank` 时，先在每个信号日从候选排名中去掉四个核心因子排名可线性解释的部分，再对剩余信号排名并混合。此计算只使用该信号日的股票数据。

定向 LLM 生成可加 `--llm-weekly-feedback-dir <上一轮频率研究输出>`。系统只导入已完成的研究窗口，按原控制因子分发组合初筛失败项、标准及双倍成本交易失败项和相对原组合的差值。下一轮输出的 `weekly_llm_feedback.json` 记录反馈及输入指纹，已测表达式不能重复提交。Miner 的 `--as-of` 必须不早于反馈窗口结束日。例如，使用 2022–2023 年交易反馈时，下一轮截止日不得早于 2023-12-31。由此产生的候选需要在更晚的窗口验证。

### 试用外部因子研究 skill

将上游 `quantskills/skill-factor-mine` 检出到项目外的目录，运行 Miner 时指定 `--llm-factor-mine-skill-dir <checkout>`。当前适配用于单轮 LLM 生成，由 LangGraph 编排，可独立生成，也可与 `--llm-seed-file` 搭配。入口读取上游说明和两个实验记录参考文件，并在产物中保存文件哈希。每个模型候选必须含 `iteration_note` 的 `op_type`、`hypothesis`、`change`、`expected` 四个字段。独立提案使用 `add_factor`，定向替换使用 `modify_factor`。这一适配复用提案流程，信号预处理、相关性评估、实验执行及准入由本项目处理。
