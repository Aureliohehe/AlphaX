# 10 ResearchBench 研究策略对照

ResearchBench 衡量一个提案策略在有限名额内能产生多少可验证、非重复、能在后续窗口存活的因子。每个实验使用同一数据快照、允许字段、基线、单日目标、候选预算和冻结规则。每组的候选独立去重，全部组冻结后才统一评估样本外窗口。这个窗口属于基准研究，会留下使用记录，不能占用已封存的最终留出期。

## 运行离线示例

在仓库根目录激活核心环境。以下命令使用内置合成数据和独立的临时研究库。标签刻意依赖 feature_x，结果只用于验证程序。

```bash
(
  set -e
  DEMO="$(mktemp -d)"
  export ALPHAX_LEDGER="$DEMO/ledger.sqlite3"
  export ALPHAX_RESEARCH_STORE="$DEMO/store"
  python quant-method/alphacrafter/run_offline_example.py --data-only --output-dir "$DEMO/data"
  cat > "$DEMO/data/bench.json" <<'JSON'
{
  "scope": {
    "market": "us", "universe": "synthetic",
    "panel": "features.csv", "calendar": "calendar.csv",
    "train_start": "2021-11-01", "train_end": "2021-12-31", "as_of": "2021-12-31"
  },
  "fields": ["feature_x"],
  "baseline": {"op": "feature", "feature": "return_1d"},
  "arms": ["random", "template"],
  "seed": 42, "budget": 6, "freeze_k": 2,
  "oos": ["2022-01-03", "2022-02-28"]
}
JSON
  python quant-method/alphacrafter/run_research_bench.py \
    --store "$ALPHAX_RESEARCH_STORE" --config "$DEMO/data/bench.json" --output-dir "$DEMO/bench"
  python -m alphax.ledger audit
  printf 'Results in %s/bench\n' "$DEMO"
)
```

正式对照请使用持久的研究库和账本。配置文件中的面板与日历路径相对于配置文件解析，字段要求沿用[研究会话](../../quant-method/alphacrafter/README.md)。需要显式的 1 日、5 日标签结束日和开盘至收盘收益标签。可在 scope 中指定 membership 和 snapshot。没有历史成分表时，覆盖率分母只包含面板内可见的行。开发结束日须等于 as_of，样本外窗口在此之后。未兑现或延迟至非下一交易日的标签不进入配对。

## 比较六组策略

在新实验中将以下字段合并进配置，按[模型配置说明](../../README.md#配置与环境变量)准备凭据，在命令中显式添加 `--live-llm`。模型请求会向配置的服务发送字段名、基线、筛选参数和该组允许使用的证据摘要。请先核对数据授权与调用费用。

```json
{
  "arms": ["random", "template", "llm", "memory", "knowledge", "hybrid"],
  "model": "deepseek-chat",
  "budget": 12,
  "freeze_k": 3,
  "evidence_runs": []
}
```

| 组别 | 生成与反馈规则 |
| --- | --- |
| random | 按固定种子抽取字段、运算和方向 |
| template | 按字段顺序轮换原值、滚动均值、差分和波动率，预期正向 |
| llm | 逐次独立提案，不发送历史结果 |
| memory | 附最近 8 项可用开发证据 |
| knowledge | 在记忆基础上，按输入字段组织历史正增量与非正增量的证据 ID |
| hybrid | 有可用父代时偶数名额用开发期增量最高的两个父代做局部变异或组合，其余名额由模型提案 |

每组的历史只含该组已完成且通过覆盖门槛的开发结果，以及事先指定的 `evidence_runs`。可选历史来自[全局研究账本](09_RESEARCH_LEDGER.md)的配对训练记录，最多 32 项。校验产物完整性、市场、股票池、输入摘要、开发期、时点策略和基线。所有组都对历史表达式和输出去重，仅记忆类策略可见历史指标。该知识组采用字段分组摘要，混合组采用精英选择和局部遗传操作。二者都是基准内的明确策略。

## 如何解释报告

| 指标 | 计算方式 |
| --- | --- |
| hypothesis_validity | 通过结构校验的提案数除以全部名额。要求假设提及输入字段，明确 1 日周期和预期方向，表达式符合受限 DSL。经济逻辑仍需人工评审 |
| experiment_success_rate | 非重复、完成开发期评价且通过样本门槛的数量除以全部名额，含未取得正增量的结果 |
| duplicate_rate | 与基线、登记历史或组内前序表达式重复的名额占比。检查交换律规范化的 AST，以及共同样本上的逐日绝对秩相关均值，默认阈值 0.98 |
| evidence_utilization | 有可用历史的名额中，生成非重复结果且引用可见证据并共享输入字段的比例。另报超过所引最佳开发增量的次数 improved_refinements。引用记录无法证明因果作用 |
| discovery_efficiency | 样本外存活数除以全部候选名额。first_survivor_slot 是首次提出存活候选的位置 |
| oos_survival_rate | 存活数除以全部冻结数。失败及证据不足的冻结候选保留在分母。没有冻结候选时为空 |
| incremental_value | 通过样本门槛的冻结候选相对基线的样本外配对 Rank IC 均值差，包含负值。另报有效与缺失数量。net_increment 为按候选等权汇总的日均净收益差 |

预算单位是候选名额，默认每组 8 个。模型请求失败、无效假设、重复和遗传操作各消耗一个名额。记录实际发起的模型请求次数，不估算 Token 或货币成本。相同名额不保证相同耗时或推理开销。种子控制本地随机操作，外部模型响应可能变化。

开发期按预测方向调整因子值。默认要求至少 10 个配对交易日，完整总体的行覆盖与日均覆盖均达到 80%，相对基线的覆盖损失不超过 5 个百分点。候选 Rank IC 须为正，配对增量严格超过 0.01。按增量降序冻结前 2 个，同分时优先早提出者。对应配置为 `min_sessions`、`min_coverage`、`max_coverage_loss`、`min_delta` 和 `freeze_k`。

样本外沿用方向、基线和门槛，对每日配对 Rank IC 差做单侧 HAC 检验，默认 `hac_lags=2`。所有组的冻结候选合为一个检验族，Holm 校正后须满足 `alpha=0.05`。缺失检验保留在检验族中。存活只代表预测证据。组合回放由基线和候选分别按分数选股，默认 `portfolio_top_k=5`，空缺留现金，下一交易日开仓并在收盘平仓，按每边 `cost_rate=0.0001` 和双倍费用计算。入选资产收益未决时，该候选的净收益差留空。一次窗口上的结果不足以证明某个架构更优，应在事先划分的多个独立时间段重复对照，报告全部实验与可用样本数。

## 审计与窗口保护

- `protocol.json` 固定实验指纹和设置，`prior.json` 保存核验后的历史摘要。
- `attempts.jsonl` 每个名额先写 started，再写终态。统计时仅计算终态。保留失败类型、可解析提案、重复来源和开发指标，模型请求与回复另留摘要。异常退出可能只留下开始记录。
- `frozen.json` 在评估样本外数据前写入候选清单与尝试文件哈希。`report.json` 包含各组统计、每项样本外检验及组合明细。账本保存各名额的决定、指标和文件指纹。
- 会话数据库升级至版本 8。使用同一研究库时，已读的基准窗口无法再用于独立确认或最终封存。样本外窗口一经登记，即使后续程序失败也保留暴露记录。未产生冻结候选时跳过样本外读取。其他研究库和外部脚本的历史使用需要另行核查。
