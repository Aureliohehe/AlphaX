# AlphaX

[![Python 3.10–3.13](https://img.shields.io/badge/Python-3.10%E2%80%933.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Tests](https://github.com/Aureliohehe/AlphaX/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Aureliohehe/AlphaX/actions/workflows/tests.yml)
[![License: not specified](<https://img.shields.io/badge/License-not%20specified-lightgrey>)](#许可证)

AlphaX 是一个面向 Alpha 因子挖掘的多 Agent 量化研究框架，将大模型生成的研究假设转化为可验证、可追溯、可持续迭代的量化实验。

框架围绕「假设生成 → 候选筛选 → 增量评估 → 研究反馈」构建研究闭环，并结合历史时点约束与样本外验证，降低重复试错、过拟合和前视偏差的风险。

## 核心特性

- **多 Agent 协同挖掘（Multi-Agent Mining）**：基于 LangGraph 编排不同研究角色，分配候选因子预算。由大模型提出研究假设与因子表达式，通过程序化校验、去重和历史数据检验完成候选筛选。
- **因子增量评估与反馈迭代（Feedback Loop）**：基于XGBoost 交易实验，对比加入候选因子前后的策略表现，评估其增量贡献。将收益、风险及失败原因反馈给下一轮 Miner，推动研究假设持续修订与演化。
- **持久化研究记忆（Research Memory，可选）**：基于 SQLite 保存历史训练结果与因子准入证据。Miner 在生成新提案时检索当前研究时点可用的历史记录，复用已有研究经验，减少低效的重复探索。
- **历史时点约束与样本外验证（PIT & Out-of-Sample Validation）**：在模拟历史决策时，仅使用当时已可获取的数据与因子。在较早的验证区间确定交易规则，并保持规则固定，在后续留出区间评估策略表现，降低前视偏差与过拟合风险。
- **结构化因子研究（Research Skill）**：以结构化方式记录因子变更、研究动机与预期效果，使每轮研究迭代具备明确的实验依据与可追溯的变更记录。

系统架构

```mermaid
flowchart TB
    Data["行情、交易日历与特征"] --> Miner["Miner：提出并筛选因子"]
    Proposal["模板、固定候选或 LangGraph + LLM"] --> Miner
    Memory["可选 SQLite 研究记忆"] <-->|"读取已有证据、保存检验结果"| Miner

    subgraph Pipeline["滚动研究主线"]
        Snapshots["带生效日期的因子快照"] --> Screener["Screener：按历史时点给股票打分"]
        Screener --> Trader["Trader：验证并冻结交易规则"]
        Trader --> Holdout["留出期回放：净收益、风险与交易记录"]
    end

    subgraph Weekly["沪深 300 周频 XGBoost 反馈研究"]
        Scores["周频选股评分：四因子基线 vs. 加入一个候选因子<br/>两组使用同一批训练和评分样本"] --> Replay["用相同成交规则做配对回放<br/>标准成本与双倍佣金、滑点"]
        Replay --> Feedback["记录净收益、回撤、换手及逐年差异<br/>replay_summary.json"]
    end

    Miner --> Snapshots
    Data --> Screener
    Data --> Scores
    Miner -->|"每次检验一个候选"| Scores
    Feedback -.->|"校验数据截止日后，供下一轮修订"| Miner
```

周频研究使用 `--llm-weekly-xgboost-feedback` 将回放证据导入下一轮 Miner。回放结束日须不晚于新一轮的信息截止日。Miner 据此修订候选、跳过已测表达式，然后用新候选再次做配对回放。实现细节见[周频 XGBoost 对照与反馈](quant-method/alphacrafter/README.md#周频四因子-xgboost-对照)。

### 代表性结果

**沪深 300 四因子组合**在 2022–2023 年确定配置，冻结后用 2024–2025 年的 485 个交易日评估。两档结果均已扣除交易成本。

| 指标                       | 标准成本 | 两倍佣金与滑点 |
| -------------------------- | -------: | -------------: |
| 累计净收益                 |  +28.87% |        +28.09% |
| 年化净收益                 |  +14.08% |        +13.73% |
| 夏普比率（无风险利率为 0） |     1.17 |           1.14 |
| 最大回撤                   |  −8.27% |        −8.34% |

标准成本下，策略累计净收益比匹配仓位和费用的指数参考高 **0.23 个百分点**。两档回撤均超过 8% 上限，策略未通过正式准入。冻结规则、账本复核和数据限制见[四因子留出实验](docs/alphacrafter/POSITIVE_HOLDOUT.md)。

| 想做什么                | 入口                                                                                                                | 所需输入                                  |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------- | ----------------------------------------- |
| 跑一次离线示例          | [quant-method/alphacrafter/run_offline_example.py](quant-method/alphacrafter/run_offline_example.py)                 | 脚本自动生成示例数据                      |
| 运行美股滚动研究        | [quant-method/alphacrafter/run_pipeline.py](quant-method/alphacrafter/run_pipeline.py)                               | S&P 500 特征面板与交易日历                |
| 用模型挖掘因子          | [quant-method/alphacrafter/miner_lite.py](quant-method/alphacrafter/miner_lite.py)                                   | 特征面板、交易日历、LangGraph 和模型密钥  |
| 重放沪深 300 四因子实验 | [quant-method/alphacrafter/run_frozen_positive_holdout.py](quant-method/alphacrafter/run_frozen_positive_holdout.py) | 沪深 300 行情、历史成分、日历和开发期缓存 |

<a id="1-配置环境"></a>

## 快速开始

先用合成数据体验一次完整流程。脚本运行无需联网、真实行情或 API 密钥。首次克隆和安装依赖通常需要联网，所需时间取决于下载速度。命令适用于 Bash 或 Zsh。若系统的 `python3` 不在 3.10–3.13 范围内，请改用受支持的解释器创建环境，例如 `python3.13 -m venv .venv`。

```bash
git clone https://github.com/Aureliohehe/AlphaX.git
cd AlphaX

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements/core.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pip check

DEMO_RUN="quant-method/machine-learn/data/qlib/offline_example_$(date +%Y%m%d-%H%M%S)"
python quant-method/alphacrafter/run_offline_example.py --output-dir "$DEMO_RUN"
python -m json.tool "$DEMO_RUN/pipeline/summary.json"
```

在输出目录的 `pipeline/` 子目录中，先看 `status.json` 是否为 `completed`。打开 `summary.json`，`holdout` 是留出期的收益和风险指标，`holdout_invested_days` 是持仓天数。`trader/selection.json` 记录冻结的交易规则，`manifest.json` 记录输入与配置。示例数据预先构造了可预测关系，收益用于验证流程和结算。

也可以从[本地研究工作台](report/web/README.md)的「运行中心」启动离线演示，或在「因子挖掘」页选一个 Alpha158 风格的研究问题开始。

## 完整研究复现

以下命令从仓库根目录运行。每段独立指定环境和数据路径，可以在新终端单独执行。第 1、2、4 步使用快速开始中创建的核心环境。

### 1. 准备 S&P 500 数据

已有特征面板及对应日历时，可直接运行下一步。Git 仓库包含成分快照和行情清单。完整行情和特征缓存保存在本地，压缩后的特征面板可能超过 1 GB。

```bash
source .venv/bin/activate
PANEL=quant-method/machine-learn/data/processed/sp500_features_label_dates.csv.gz

python quant-method/machine-learn/download_market_data.py --workers 8
python quant-method/machine-learn/build_features.py --output "$PANEL"
```

下载结果位于 `quant-method/machine-learn/data/raw/sp500/`。特征构建会同时输出 `.calendar.csv` 和 `.manifest.json`。默认日历由行情日期合并而成，个股名单来自固定快照。严格的 PIT 研究还需要核验历史成员及交易日历，详见[美股数据来源审计](docs/alphacrafter/DATA_PROVENANCE_AUDIT.md)。

### 2. 运行滚动因子流水线

```bash
source .venv/bin/activate
PANEL=quant-method/machine-learn/data/processed/sp500_features_label_dates.csv.gz
CALENDAR="$PANEL.calendar.csv"
RUN="quant-method/machine-learn/data/qlib/pipeline_$(date +%Y%m%d-%H%M%S)"

python quant-method/alphacrafter/run_pipeline.py \
  --input "$PANEL" \
  --calendar "$CALENDAR" \
  --require-explicit-label-dates \
  --allow-feature-warmup-sessions 120 \
  --output-dir "$RUN" --dry-run
```

预检会检查数据覆盖并打印执行计划。通过后，重跑上面的代码块，去掉最后的 `--dry-run` 即可启动正式实验。完整实验会多次读入面板。默认使用模板生成候选，也可用 `--candidate-file` 载入固定候选 JSON。

| 产物                                             | 查看什么                                         |
| ------------------------------------------------ | ------------------------------------------------ |
| `status.json`、`logs/`                       | 实验状态和失败原因                               |
| `rounds.csv`、`snapshots/`                   | 各轮通过筛选的因子及生效日期                     |
| `screener_holdout/predictions.csv`             | 留出区间内每天的股票评分                         |
| `trader/selection.json`                        | 验证期选定并固定的交易规则，无可用规则时保持空仓 |
| `summary.json`、`trader/holdout_returns.csv` | 留出区间的汇总指标和逐日收益                     |

[流水线参数、时点规则与故障排查](docs/alphacrafter/PIPELINE.md)

团队复跑可先用离线参考实验核对产物。正式美股研究可用 `--formal-research` 检查带审查记录的历史成分、行情特征与日历，候选对照需提前冻结分组和留出窗口。 [数据门禁与复跑流程](docs/alphacrafter/PIPELINE.md#正式研究的数据门禁)

### 3. 用 DeepSeek 和 LangGraph 挖因子

使用 Python 3.13 创建独立环境。此例用已准备好的特征面板和日历。如果终端尚未配置 `DEEPSEEK_API_KEY`，命令会提示输入密钥。

```bash
python3.13 -m venv .venv-llm
source .venv-llm/bin/activate
python -m pip install --require-hashes -r requirements/core.lock
python -m pip install --no-build-isolation --require-hashes -r requirements/llm.lock
python -m pip install --no-deps --no-build-isolation -e '.[llm]'
python -m pip check

if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
  printf 'DeepSeek API Key: '
  read -rs DEEPSEEK_API_KEY
  printf '\n'
fi
export DEEPSEEK_API_KEY

PANEL=quant-method/machine-learn/data/processed/sp500_features_label_dates.csv.gz
CALENDAR="$PANEL.calendar.csv"
RUN="quant-method/machine-learn/data/qlib/miner_llm_$(date +%Y%m%d-%H%M%S)"

python quant-method/alphacrafter/miner_lite.py \
  --input "$PANEL" \
  --calendar "$CALENDAR" \
  --require-explicit-label-dates \
  --llm-model deepseek-chat \
  --llm-agents 3 \
  --llm-count 12 \
  --output-dir "$RUN"
```

结果见 `candidate_metrics.csv`、`accepted_factors.json` 和 `llm_candidate_audit.json`。启用研究记忆需提供 `--memory-db`、`--research-market` 和 `--memory-universe`。试用外部研究 Skill 时可传入 `--llm-factor-mine-skill-dir <本地检出目录>`。下面是一次修改因子的迭代记录示例：

```json
{"op_type":"modify_factor","hypothesis":"较长窗口有助于降低短期噪声",
 "change":"将波动率回看窗口从 20 个交易日延长至 30 个",
 "expected":"不同训练时段的因子排名更稳定"}
```

要做独立检验，先在测试区间开始前确定候选。用今天生成的候选重测已经观察过的历史区间时，应把结果标为回顾性研究。配置和案例见 [Miner、反馈搜索与 Skill](quant-method/alphacrafter/README.md)及[可选依赖说明](requirements/README.md#可选运行依赖与静态检查)。

### 4. 重放沪深 300 四因子实验

沪深 300 使用独立的跨日持仓模拟。先按[沪深 300 数据审计](docs/alphacrafter/CSI300_DATA_AUDIT.md)和[四因子留出实验](docs/alphacrafter/POSITIVE_HOLDOUT.md#产物与复现)准备行情、历史成分、交易日历及指定的开发期缓存，再运行：

```bash
source .venv/bin/activate
python quant-method/alphacrafter/run_frozen_positive_holdout.py \
  --output-dir "quant-method/machine-learn/data/qlib/csi300_replay_$(date +%Y%m%d-%H%M%S)"
```

已保留原始产物时，可以用 `quant-method/alphacrafter/verify_positive_holdout.py` 复核净值、费用和交易记录。

## 项目结构

```text
quant-method/
├── alphacrafter/
│   ├── run_offline_example.py  离线示例
│   ├── run_pipeline.py         滚动研究与续跑
│   ├── miner_lite.py           候选生成与统计筛选
│   ├── langgraph_miner.py      并行分派模型提案
│   ├── screener_lite.py        按历史时点评分
│   ├── trader_lite.py          选定交易规则与模拟
│   ├── alphax/miner_memory.py  SQLite 研究记忆
│   ├── alphax/factor_dsl.py    因子表达式校验与求值
│   └── factor_mine_skill.py    外部因子研究 Skill 适配
└── machine-learn/
    ├── download_market_data.py  下载行情
    ├── build_features.py       构建特征和标签
    └── data/                   本地行情、缓存和产物
report/
└── web/                        本地 React 工作台及 Python 服务
requirements/                   核心与可选依赖锁文件
docs/                           架构、实验记录与数据审计
```

延伸阅读：[项目综述](docs/PROJECT_OVERVIEW.md)、[架构说明](docs/ARCHITECTURE.md)、[工程化规划](docs/ENGINEERING_ROADMAP.md)。

## 常见问题

- **找不到特征面板或交易日历。** 先完成[数据准备](#1-准备-sp-500-数据)，在仓库根目录执行相应的完整代码块。下载失败时查看 `quant-method/machine-learn/data/raw/sp500/manifest.json`。
- **预检提示日期覆盖不足。** 核对面板、日历和研究区间。使用旧缓存时，可以把 `--holdout-end` 设为数据实际覆盖的最后一个交易日。
- **输出目录已存在。** 为新实验使用新目录。续跑已中断的滚动流水线时，沿用原参数和目录，并加 `--resume`。
- **模型提示缺少依赖或密钥。** 确认已激活 `.venv-llm`，且运行 Miner 的终端已配置 `DEEPSEEK_API_KEY`。
- **怎样验证安装是否正常？** 在核心环境运行 `make test-smoke PYTHON=python` 检查端到端流程，或运行 `make test PYTHON=python` 执行核心测试。[依赖与可选集成测试](requirements/README.md)

## 免责声明

本项目用于量化研究与教学。历史模拟和合成数据示例不构成投资建议，也不代表未来收益。

## 许可证

仓库目前尚未通过 `LICENSE` 文件声明许可证。
