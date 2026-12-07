# AlphaX 项目综述：核心架构、优势与量化结果

AlphaX 是一个 Python 多 Agent 量化研究框架。它把横截面因子研究串成一条可回放的链路：Miner 生成和验证因子，Screener 按历史时点选因子并给股票打分，Trader 在验证期选定策略，再用冻结配置评估留出期。项目的主要优势是能追踪每项研究决策用了什么数据、何时生效，以及结果在成本和策略门槛下是否成立。

## 1. 核心架构

```mermaid
flowchart LR
    A["行情、成分股、交易日历"] --> B["特征面板与标签结束日"]
    B --> C["Miner 因子生成与准入"]
    L["模板 / 固定 JSON / LangGraph + LLM"] --> C
    M["可选 SQLite 研究记忆"] <--> C
    C --> D["注册表与因子快照"]
    D --> E["Screener 按时点回放并评分"]
    B --> E
    E --> F["Trader 验证并冻结配置"]
    F --> G["留出期评估"]
    E --> G
    B --> H["独立基线 Qlib / XGBoost"]
    H --> I["Qlib 组合回测"]
```

| 层 | 核心职责 | 代表性产物 |
| --- | --- | --- |
| 数据与特征 | 构建股票 × 交易日面板，保存未来收益标签的结束日，接收独立交易日历。可按可用日期向后匹配基本面与新闻 | 特征面板、日历、输入清单。[特征工程](../quant-method/machine-learn/build_features.py) · [数据契约](../quant-method/machine-learn/data_contract.py) |
| Miner | 从模板、固定候选或 LLM 获取表达式，共用 JSON/AST 校验和求值。按训练与准入窗口评估效果、覆盖和换手，维护因子生效及淘汰记录 | `candidate_metrics.csv`、`registry.json`、`snapshots/`。[Miner](../quant-method/alphacrafter/miner_lite.py) · [因子 DSL](../quant-method/alphacrafter/alphax/factor_dsl.py) |
| Screener | 按信号日恢复可见的因子快照，依据已兑现标签上的近期 Rank IC 筛选因子并合成股票评分 | `predictions.csv`、`selection.csv`。[Screener](../quant-method/alphacrafter/screener_lite.py) |
| Trader | 使用验证期评分比较预设配置，检查年化、Sharpe 和回撤等约束。选定后冻结配置，无可行配置时保持现金 | `trader/selection.json`、`trader/holdout_returns.csv`。[Trader](../quant-method/alphacrafter/trader_lite.py) |
| 编排与审计 | `run_pipeline.py` 编排验证期前准入、滚动维护、验证期评分、策略冻结和留出评估。检查点校验输入和已发布产物，续跑沿用已冻结决策 | `manifest.json`、`status.json`、`rounds.csv`、日志。[主流水线](alphacrafter/PIPELINE.md) · [编排源码](../quant-method/alphacrafter/run_pipeline.py) |

共享时点层用 `as_of` 截断面板，剔除跨越窗口边界且尚未兑现的标签，并按生效日期回放快照。主线默认以 252 个交易日作为因子准入窗口，每轮间隔至少 90 个自然日，维护日对齐交易日历。策略配置冻结后，留出期因子库仍可按预定规则维护，更新只能使用当时已可见的数据。[主线参数](../quant-method/alphacrafter/run_pipeline.py) · [时点回放说明](alphacrafter/TEMPORAL_REPLAY.md)

仓库支持三种执行口径。美股主线 Trader-lite 使用前收盘信号、次日开仓和当日平仓的日内模拟。Qlib 基线独立训练股票预测模型，并以自身的组合模拟器回测。沪深 300 分支提供跨日持仓的只做多模拟，考虑隔夜库存卖出限制、佣金、滑点、印花税和换手预算。[架构细节](ARCHITECTURE.md) · [A 股组合模拟器](../quant-method/alphacrafter/cn_portfolio.py)

## 2. 项目优势

| 优势 | 实现与证据 |
| --- | --- |
| 历史决策可以重建 | 信号日、标签结束日、因子快照和冻结配置都可核查。2024–2025 沪深 300 研究产物覆盖 485 个交易日，已有审计从持仓、现金和成交流水重建净值，并校验成本、换手和执行时点。[留出期审计](alphacrafter/POSITIVE_HOLDOUT.md#校验和技术恢复) |
| 候选生成与统计准入解耦 | 模板、固定 JSON 和可选 LLM 候选可使用同一套表达式和评估逻辑。多轮搜索可使用训练期反馈，机制优先模式先写经济假设再生成表达式。可选 SQLite 记忆同时检查证据窗口与实际入库时间，留出期结果排除在记忆写入范围之外。[Miner 工作流](../quant-method/alphacrafter/README.md) · [研究记忆](../quant-method/alphacrafter/alphax/miner_memory.py) |
| 研究结果有可复现的运行记录 | 核心依赖带哈希锁定，CI 核心矩阵覆盖 Python 3.10 和 3.13。本次在 Python 3.13.13 下运行 `make test`，通过 202 项核心测试（AlphaCrafter 193 项、machine-learn 9 项）。离线示例可用合成数据完成全链路，正式运行保留版本化清单、输入指纹和检查点。[CI](../.github/workflows/tests.yml) · [离线示例](../README.md#1-配置环境) |
| 严格策略允许输出空仓 | 已记录的美股严格诊断在 249 个验证日比较了 3 组策略配置，0 组通过，留出期保持现金。该实验验证了准入失败时的策略行为。[美股严格诊断](alphacrafter/REPRODUCTION_STATUS.md#本地严格诊断) |
| 数据问题可用指标定位 | S&P 500 审计中，独立日历与报价日期并集在 2,553 个交易日上完全匹配。同时，1,159,161 条特征记录中有 130,418 条（11.25%）早于对应股票的快照加入日，且历史退出成员覆盖仍不完整。[美股数据来源审计](alphacrafter/DATA_PROVENANCE_AUDIT.md) |

## 3. 量化结果

### 沪深 300 冻结四因子组合

2022–2023 年用于开发期配置选择，2024–2025 年用于冻结后的留出评估。策略合成低波动、低下行风险、中期动量和均线趋势四个横截面排名，每项权重 25%。组合目标持有 30 只股票、80% 股票敞口，每 5 个交易日调仓。标准成本包含佣金、滑点和卖出印花税，加压情景翻倍的是佣金与滑点。[策略和成本规则](alphacrafter/POSITIVE_HOLDOUT.md#冻结规则)

| 留出期指标 | 标准成本 | 两倍佣金与滑点 |
| --- | ---: | ---: |
| 扣费累计收益 | +28.87% | +28.09% |
| 年化收益 | +14.08% | +13.73% |
| Sharpe（无风险利率为 0） | 1.17 | 1.14 |
| 最大回撤 | -8.27% | -8.34% |
| 2024 年收益 | +22.04% | +21.70% |
| 2025 年收益 | +5.59% | +5.25% |

沿用策略实际敞口与费用路径的沪深 300 指数代理累计收益为 +28.64%，标准成本组合累计领先 **0.23 个百分点**。两档成本下的回撤均超过正式策略允许的 8%，因此该配置的正式准入结果为未通过。2024–2025 年结果已经揭晓，后续以该区间调参时需重新确定独立留出窗口。[留出期结果与适用范围](alphacrafter/POSITIVE_HOLDOUT.md#实际结果)

### 沪深 300 因子收益排序

这是独立的 XGBoost 研究。它使用因子表达式结构和预测日前已兑现的收益，预测未来 24 个月的年化净收益。标签按因子选前 30 股、次日开盘建仓、持有 5 个交易日并扣费的固定规则构造。全候选回顾覆盖 120 个冻结候选，2,040 个候选训练窗口中有 207 个在特征期和标签期均达到至少 90% 的周度收益覆盖要求，约占 10.1%。[评分和覆盖口径](../quant-method/alphacrafter/README.md#xgboost-因子收益评分)

| 排序前十因子的平均实测年化净收益 | 2022–2023 | 2024–2025 |
| --- | ---: | ---: |
| 按历史两年收益排序 | -27.24% | +6.90% |
| 原版 XGBoost | -30.24% | +6.80% |
| 加入近期收益与市场状态的 XGBoost | -30.94% | +9.16% |

扩展模型在后一窗口较历史排序高约 2.27 个百分点，在前一窗口低约 3.71 个百分点，排序优势随区间变化。表中数字是所选因子各自实测年化净收益的均值，四年区间均曾用于历史研究。[对照计算](../quant-method/alphacrafter/run_factor_return_review.py)

数字来自本地运行的 `quant-method/machine-learn/data/qlib/factor_return_review_v2/summary.json`，该产物由研究入口生成。

## 4. 当前适用范围

AlphaX 已覆盖因子生成、统计准入、历史信号回放和扣费策略模拟，可用于比较研究假设和复核实验决策。收益证据来自各自的历史模拟口径。美股历史成分和退市报价仍有缺口，沪深 300 的历史成员、复权和成交假设也有待独立核验。论文收益尚未复现，交易执行目前止于模拟。[论文复现状态](alphacrafter/REPRODUCTION_STATUS.md) · [沪深 300 数据审计](alphacrafter/CSI300_DATA_AUDIT.md) · [工程化规划](ENGINEERING_ROADMAP.md)
