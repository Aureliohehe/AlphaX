# AlphaX

[![Python 3.10–3.13](https://img.shields.io/badge/Python-3.10%E2%80%933.13-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Tests](https://github.com/Aureliohehe/AlphaX/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/Aureliohehe/AlphaX/actions/workflows/tests.yml)

**AlphaX 是一个可复跑的量化因子研究框架，也提供本地 Web 工作台。** 它将研究假设转化为可计算的因子表达式，按历史决策时点筛选候选，在验证期冻结交易规则，并在后续留出区间评估。安装核心依赖后，可用内置合成数据跑通全链路，无需行情文件或模型密钥。

[快速开始](#快速开始) · [运行截图](#运行截图) · [复跑与比较](#复跑与比较) · [研究流程](#研究流程) · [真实数据研究](#真实数据研究) · [部署与持久化](#部署与持久化) · [测试与贡献](#测试与贡献)

## 核心功能

| 功能 | 实际能力 |
| --- | --- |
| 因子挖掘 | 使用内置模板、固定候选 JSON 或 LangGraph 编排的多 Agent 模型提案。Miner 校验表达式、去重，按 1 日和 5 日标签计算 IC、Rank IC、覆盖率和换手等指标。 |
| 本地因子搜索 | 从种子表达式调整窗口、替换算子或组合表达式。按训练期稳定性和输出相似度筛选候选，可按反馈、轮转或 UCB 分配搜索预算。 |
| 因子与模型联合实验 | 用原始和增广因子池分别训练两套已登记的模型配置，分解因子增量、模型增量及两者的交互效应。支持 Ridge 和 XGBoost。 |
| 时点与覆盖率 | 有版本记录时可重建历史决策快照。配对评估同时报告完整目标样本覆盖率与公共样本结果，便于发现候选因缺失值而避开的样本。 |
| 策略验证与成交审计 | Trader 在验证期选择并冻结规则，无可行配置时可保持现金。美股日内、沪深 300 跨日和 Qlib 回测均可导出成交假设、订单与逐日收益账本。 |
| [ResearchBench](docs/alphacrafter/10_RESEARCH_BENCH.md) | 用相同候选预算比较随机、模板、无记忆模型、记忆、结构化知识与混合搜索。记录失败提案、样本外存活率、配对预测增量和双成本组合表现。 |
| [系统 Benchmark](docs/alphacrafter/11_SYSTEM_BENCHMARK.md) | 版本化任务集评估 Agent 运行时、会话恢复、DSL/PIT、计算吞吐和 ResearchBench 离线策略；区分 Mock 与真实模型，保留成功/失败/超时/异常原始行并输出重复统计、JSON/CSV 和 Markdown 报告。 |
| [全局研究账本](docs/alphacrafter/09_RESEARCH_LEDGER.md) | 用统一指纹关联批量流水线、配对评估、模型训练和回测。每次执行单独记录，可追查失败重试、产物变化、统计样本、基线及晋升依据。 |
| 研究 Agent 与记忆 | 工作台和 CLI 支持持久化会话、从已完成的回复派生分支，以及由研究者启动的配对评估。Miner 可用 SQLite 保存和检索研究证据。 |
| 增量实验 | 沪深 300 周频 XGBoost 研究在相同样本与成交规则下比较四因子基线和逐项加入候选后的表现。回放结果可供后续提案使用，回放结束日须不晚于新一轮的信息截止日。 |
| 本地工作台 | 浏览因子库、配置挖掘和独立回测、查看运行日志和历史结果。研究总览支持切换净值、回撤和超额收益，并导出当前曲线。 |

## 运行截图

以下画面来自本地启动的 AlphaX 工作台。离线示例和历史归档分别使用内置合成数据和已有实验产物。

**运行中心** · 从页面启动离线流程，任务完成后可查看退出码、日志及产物路径。示例收益只用于验证流程。

![AlphaX 运行中心显示离线流程已完成、退出码为 0 以及执行日志](docs/images/workbench-offline-run.png)

**研究总览** · 加载已有沪深 300 冻结实验，展示两档成本、匹配指数净值与因子增量复核。

![AlphaX 研究总览显示四因子回测净值曲线、回撤门槛和增量实验](docs/images/workbench-research-overview.png)

**因子挖掘** · 选择波动率模板后，页面展示候选表达式预览与研究配置。启动模型挖掘还需配置数据、LangGraph 和模型凭据。

![AlphaX 因子挖掘页展示波动率研究模板、候选表达式和研究配置](docs/images/workbench-factor-mining.png)

## 快速开始

<a id="1-配置环境"></a>

| 场景 | 环境要求 |
| --- | --- |
| 离线 CLI | Python 3.10–3.13、pip。首次安装依赖需要能够访问包索引或已准备好的本地镜像。 |
| Web 工作台 | 核心 Python 环境、Node.js 18+、npm 和浏览器。构建使用 esbuild，运行时由 Python 提供静态文件。 |
| 可选环境 | LLM 锁文件以 Linux x86_64 / Python 3.13 验证，Qlib 与 XGBoost 锁文件的参考环境为 Linux x86_64 / Python 3.12。详见[依赖说明](requirements/README.md#可选运行依赖与静态检查)。 |

以下命令适用于 Bash 或 Zsh。已检出仓库时，从仓库根目录的虚拟环境命令开始。若系统 `python3` 版本不符合范围，请换用受支持的解释器，例如 `python3.13`。

```bash
git clone https://github.com/Aureliohehe/AlphaX.git
cd AlphaX

python3 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements/core.lock
python -m pip install --no-deps --no-build-isolation -e .
python -m pip check
```

### 运行离线 CLI

```bash
DEMO_RUN="$(mktemp -d)/offline-example"
python quant-method/alphacrafter/run_offline_example.py --output-dir "$DEMO_RUN"
python -m json.tool "$DEMO_RUN/pipeline/status.json"
```

成功时 `status.json` 显示 `"status": "completed"`。在同一 `pipeline/` 目录中可查看以下产物。

| 产物 | 内容 |
| --- | --- |
| `manifest.json`、`artifacts.json`、`logs/` | 实验输入、配置、产物索引和分阶段日志 |
| `rounds.csv`、`snapshots/` | 因子准入轮次和按日可见的因子库 |
| `screener_holdout/predictions.csv` | 留出期逐日股票评分 |
| `trader/selection.json` | 验证期冻结的交易规则 |
| `summary.json`、`trader/holdout_returns.csv` | 留出评估汇总和逐日收益 |
| `holdout_evaluation/execution_policy.json` | 成交规则、计量单位、费用参数与口径指纹 |
| `holdout_evaluation/execution_orders.csv` | 信号、下单和成交的日期与阶段，成交金额、费用及未成交原因 |
| `holdout_evaluation/execution_daily.csv` | 毛收益、成本率、净收益、基准、换手率及多空敞口 |

### 复跑与比较

在同一终端中再跑一次离线示例。比较工具从两个口径文件所在目录读取对应的逐日账本。

```bash
REPEAT_RUN="$(mktemp -d)/offline-repeat"
python quant-method/alphacrafter/run_offline_example.py --output-dir "$REPEAT_RUN"
python quant-method/alphacrafter/execution_models.py \
  "$DEMO_RUN/pipeline/holdout_evaluation/execution_policy.json" \
  "$REPEAT_RUN/pipeline/holdout_evaluation/execution_policy.json"
```

本次合成数据复跑覆盖 19 个交易日、152 条订单记录。输出中 `comparable` 为 `true`，`mean_daily_delta` 下六项日均差值均为零。比较其他实验时，差值按第二次运行减第一次运行计算。若成交假设、信号日、执行日或基准序列不一致，工具会列出 `different_assumptions` 并省略增量。数据快照和样本覆盖率仍需单独核对。

### 查询研究账本

运行示例后，在同一环境查看执行历史和审计统计。用 `list` 返回的 `run_id` 运行 `python -m alphax.ledger show RUN_ID --verify`，可核验产物并查看证据与决定。

```bash
python -m alphax.ledger list
python -m alphax.ledger audit
```

同一实验重跑会保留原定义指纹，并分配新的执行 ID。账本从接入后的新执行开始记录。隔离合成示例和正式研究、恢复异常中断及查询旧归档的方法见[全局研究账本](docs/alphacrafter/09_RESEARCH_LEDGER.md)。

### 启动 Web 工作台

在已激活核心环境的终端中构建并启动工作台。

```bash
npm --prefix report/web ci
npm --prefix report/web run build
python report/web/server.py
```

打开 <http://127.0.0.1:8765>，进入 **运行中心 → 离线流程演示 → 启动任务**。结果保存在 `report/web/.runs/`。全新检出的研究总览需要本地历史实验归档才能显示对应曲线，空白归档不影响离线演示。更多页面与设置见[工作台指南](report/web/README.md)。

### 使用研究会话终端界面（TUI，可选）

TUI 是 `report/tui/` 下的独立 TypeScript + React + Ink 终端应用，使用 Node.js `^22.19 || >=24`；核心 Python 环境不需要安装 Textual。首次使用在核心 Python 环境安装完成后，安装并构建 Node 依赖：

```bash
python -m pip install --require-hashes -r requirements/core.lock
python -m pip install --no-deps --no-build-isolation -e .
npm --prefix report/tui ci
npm --prefix report/tui run build

./tui
```

`./tui` 默认打开仓库内的 `research-local`，也可通过 `ALPHAX_TUI_STORE` 指定目录。空会话进入带原创像素徽记与 `A workspace for quantitative discovery.` 定位语的 `AlphaX` 欢迎页：可用 `↑/↓` 选择三个研究任务建议并 `Enter` 启动，也可直接输入研究问题；`Ctrl+N` 打开 **快速开始**（自动检测项目内置 S&P 500 数据与默认研究区间，`Enter` 创建真实研究会话，`a` 进入高级设置）；已有会话按 `Tab` 查看会话列表，列表内 `Esc`/`Tab` 返回 Welcome。研究页采用轻量时间线（`◆ You` / `α AlphaX Agent` / `│` 轻轨 / `TOOLS` / `◇ RESEARCH RESULT`），Inspector 只保留当前状态、实验切换、上下文与产物导航。`--session`、`--branch`、`--theme` 可指定启动位置和主题，`ALPHAX_TUI_THEME` 可覆盖持久化主题；`--prototype` 打开 Quiet Quant 高保真研究工作台原型（模拟研究流程，界面标注 `SIMULATED`）。Python CLI 的 `python quant-method/alphacrafter/run_research_session.py --store <目录> tui` 会转发到同一 TypeScript 入口。

Phase 1 研究资产流程：Agent 提出结构化 Research Plan 后，TUI 自动打开 `Research Plan` 浮层（`Enter` 批准、`e` 编辑生成新 revision、`Esc` 拒绝）；只有已批准且指纹未漂移的活动 revision 才能提交并执行配对评估、绑定证据。`Ctrl+R` 打开跨会话全局 `◇ EXPERIMENTS` 注册表（`↑/↓` 选择、`Space` 最多选 2 个、`d` 对比、`r` 复现、`Enter` 详情、`Esc` 关闭）；复现子实验始终回到待确认状态。旧版会话评估历史仍通过 `/history` 打开，Inspector 的 `EVALUATIONS` 保留原有评估操作。界面只投影 Python 后端真实证据与机械 Checks，缺失指标显示 `—`，无证据检查保持 `Pending/Unverified`，Phase 1 仍不提供样本外回测或净值曲线；Prototype 的 `SIMULATED` 数据不会写入注册表。设计说明与真实验收截图见 [Quiet Quant DESIGN.md](report/tui/DESIGN.md)，Python 桥接与键位详见 [AlphaCrafter 指南](quant-method/alphacrafter/README.md#研究会话终端界面tui可选)。

TypeScript 前端通过本地 JSON Lines 子进程桥接复用现有 Python 研究会话、SQLite、模型调用、配对评估和权限规则，与 CLI/Web 共用同一份数据；浏览已有会话无需模型密钥。快捷键和命令见 [AlphaCrafter 指南](quant-method/alphacrafter/README.md#研究会话终端界面tui可选)。`make test-tui PYTHON=python` 运行 Node/Ink 测试和 Python 桥接测试。设计规范见 [Quiet Quant DESIGN.md](report/tui/DESIGN.md)，TypeScript 重构背景见 [TUI TypeScript 重构设计](docs/superpowers/specs/2026-12-25-tui-typescript-design.md)，第三方许可说明见 [TUI 第三方声明](docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md)。

## 系统架构

```mermaid
flowchart LR
    Data["行情、成分股与交易日历"] --> Features["特征面板与显式标签结束日"]
    Features --> Miner["Miner · 候选评估与准入"]
    Candidates["模板、固定 JSON 或 LangGraph 提案"] --> Miner
    Search["本地表达式搜索"] -->|候选短名单| Pool["因子池与登记模型的四组对照"]
    Features --> Pool
    Pool -.->|可选反馈| Miner
    Miner <-->|"可选"| Memory["SQLite 研究记忆"]
    Miner --> Snapshots["带生效日的因子快照"]
    Snapshots --> Screener["Screener · 历史时点评分"]
    Features --> Screener
    Screener --> Trader["Trader · 验证期选择并冻结规则"]
    Trader --> Holdout["留出评估 · 净收益、风险与交易账本"]
    Web["React 工作台"] --> Server["本机 Python HTTP 服务"]
    Server -->|"启动和监控本地任务"| Miner
    Holdout -->|"读取可用实验产物"| Server
```

核心计算使用 **Python、NumPy、pandas 和 SciPy**。界面使用 **React 与 esbuild**，由 Python 标准库 HTTP 服务托管。**LangGraph、LiteLLM、Qlib、XGBoost** 按需安装。详见[计算架构与时点约束](docs/ARCHITECTURE.md)。

## 研究流程

要判断新因子是否改善了扣费后的表现，可以分四步检查。离线示例演示滚动流水线，本地搜索、模型对照和版本快照需按下表单独配置。

| 研究问题 | 操作与判断依据 |
| --- | --- |
| 当时能看到哪些数据？ | 用 [PIT 快照工具](docs/alphacrafter/07_POINT_IN_TIME_DATA_PLAN.md#数据入口)区分事件发生、信息可知、调整生效和标签兑现时间。缺少历史成员或修订记录时，快照无法恢复这些信息。 |
| 哪些表达式值得确认？ | 在训练期运行[本地因子搜索](quant-method/alphacrafter/README.md#假设驱动的本地因子搜索)，从报告中提取 `pool_candidates`，保留 `search_id` 追溯筛选过程。使用独立窗口确认短名单。 |
| 收益变化来自因子还是模型？ | 在[联合实验](quant-method/alphacrafter/README.md#因子池与固定模型族联合实验)中设置 `reference_model`，查看 `joint_attribution`。先检查各组目标样本覆盖率，再看公共样本上的预测增量。1 日实验可追加标准和双倍成本回放。 |
| 成交假设是否影响结论？ | 先固定成交配置比较信号，再固定信号改变费用或容量。结合[成交口径说明](docs/alphacrafter/08_EXECUTION_MODELS.md)核对毛收益差、成本率差和净收益差。 |

三套回测的统一账本采用相同的换手率公式，即双边成交总额除以两倍期初净值。Qlib 原始报告保留原公式，数值为统一账本的两倍。美股日内模拟只使用收益标签，股数和成交价留空。沪深 300 使用复权单位并允许跨日持仓。比较风险敞口时还应核对开盘或收盘的计量时点。

## 真实数据研究

### S&P 500 滚动流水线

已有特征面板及匹配日历时，可跳过下载与特征构建。行情、特征缓存和完整实验产物通常保存在本地。现有完整压缩特征面板约 1.6 GB，构建时还需为原始数据和中间文件预留空间。

```bash
PANEL=quant-method/machine-learn/data/processed/sp500_features_label_dates.csv.gz

python quant-method/machine-learn/download_market_data.py --workers 8
python quant-method/machine-learn/build_features.py --output "$PANEL"
```

特征构建会同时输出 `"$PANEL.calendar.csv"` 和 `"$PANEL.manifest.json"`。先预检，再用新输出目录提交实验。

```bash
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

使用现有面板已验证上面的预检命令。通过后去掉 `--dry-run` 启动真实数据实验。默认使用模板生成候选，也可用 `--candidate-file` 提供固定 JSON。数据超过或短于默认窗口时，按实际覆盖调整实验日期。固定成分快照存在历史成分偏差，生成的日历来自行情日期。正式研究应使用审查过的历史成分、特征面板及参考日历，并用 `--formal-research` 检查数据包。详见[流水线](docs/alphacrafter/PIPELINE.md)与[数据来源审计](docs/alphacrafter/DATA_PROVENANCE_AUDIT.md)。

### 用模型挖掘因子

按[依赖说明](requirements/README.md#可选运行依赖与静态检查)创建并激活独立的 Python 3.13 LLM 环境。先准备特征面板、交易日历和模型凭据，再从仓库根目录运行。下例基于仓库的 DeepSeek 入口，线上模型调用本次未验证。

```bash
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
  --llm-model deepseek-chat --llm-agents 3 --llm-count 12 \
  --output-dir "$RUN"
```

查看 `candidate_metrics.csv`、`accepted_factors.json` 和 `llm_candidate_audit.json`。可用 `--memory-db`、`--research-market` 和 `--memory-universe` 启用研究记忆，用 `--llm-factor-mine-skill-dir` 指定本地研究 Skill，或用 `--llm-weekly-xgboost-feedback` 导入已有增量回放。会话、指标与反馈参数见 [AlphaCrafter 指南](quant-method/alphacrafter/README.md)。

### 沪深 300 冻结实验

2022–2023 年选定的四因子配置在 2024–2025 年留出期覆盖 485 个交易日。本次用 `verify_positive_holdout.py` 核对了已有账本与冻结选择。

| 留出期指标 | 标准成本 | 两倍佣金与滑点 |
| --- | ---: | ---: |
| 累计净收益 | +28.87% | +28.09% |
| 年化净收益 | +14.08% | +13.73% |
| Sharpe（无风险利率为 0） | 1.17 | 1.14 |
| 最大回撤 | −8.27% | −8.34% |

标准成本累计净收益比匹配仓位和费用的指数参考高 0.23 个百分点。两档回撤均超过 8% 门槛，策略未通过正式准入。已有实验产物时，可在核心环境复核账本。

```bash
python quant-method/alphacrafter/verify_positive_holdout.py \
  --experiment-dir quant-method/machine-learn/data/qlib/alphacrafter_positive_holdout_20261117
```

完整重放需要沪深 300 行情、历史成分、交易日历、开发期缓存以及读取 HDF5 的 `h5py`。本次验证范围为已有账本复核，完整重放步骤见[冻结实验与复现](docs/alphacrafter/POSITIVE_HOLDOUT.md#产物与复现)和[沪深 300 数据审计](docs/alphacrafter/CSI300_DATA_AUDIT.md)。

## 配置与环境变量

离线任务无需设置以下变量。模型端点、面板、日历、因子库路径与研究窗口可在工作台的「系统设置」中配置。

| 变量 | 默认值 | 用途 |
| --- | --- | --- |
| `ALPHAX_LEDGER` | `~/.local/state/alphax/ledger.sqlite3` | 跨会话共享的本地研究账本文件，建议使用绝对路径。 |
| `DEEPSEEK_API_KEY` | 无 | DeepSeek 凭据。工作台的 API 基础地址留空时读取该变量。 |
| `DEEPSEEK_API_BASE` | `https://api.deepseek.com` | CLI Miner 内置 DeepSeek 请求的基础地址。工作台的研究 Agent 通过系统设置选择自定义地址。 |
| `ALPHAX_LLM_API_BASE` | 无 | CLI Miner 的兼容 Chat Completions 基础地址。设置后优先走自定义端点，需同时设置对应密钥。工作台使用界面中填写的基础地址。 |
| `ALPHAX_LLM_API_KEY` | 无 | 自定义端点的凭据。供 CLI Miner、使用 `--base-url` 的研究会话及配置了自定义端点的工作台读取。 |
| `ALPHAX_WORKBENCH_TOKEN` | 启动时生成一次性令牌 | 本地工作台研究 Agent 的访问令牌；修改并重启后旧令牌与浏览器会话失效。也可用 `report/web/server.py --access-token` 指定。 |
| `ALPHAX_WORKBENCH_USER` | `local` | 已授权工作台用户的显示名称。 |

工作台优先使用界面输入并保存在当前进程内的密钥，再读取对应环境变量。其余设置写入 `report/web/.runs/settings.json`。为服务注入密钥时使用环境变量或主机的机密管理设施，把真实值留在 Git 和日志之外。

## 部署与持久化

**单机运行已验证。** 按[工作台启动步骤](#启动-web-工作台)构建前端后，用具备核心依赖的 Python 从仓库内启动服务。服务绑定 `127.0.0.1`，默认端口为 `8765`，可用 `--port` 切换。本地预检可通过下面的只读接口完成。

```bash
curl -fsS http://127.0.0.1:8765/api/jobs
```

空闲且没有运行记录的新工作台会返回 `[]`。其他本机接口包括 `GET /api/dashboard`（历史研究摘要）、`GET /api/jobs/history`（任务归档）和 `GET /api/jobs/detail?id=<任务 ID>`（状态与日志）。

**远程单用户访问。** 可在云主机上沿用同一启动方式，通过 SSH 本地端口转发访问。该方案本次未在远程主机验证。服务只接受本机 Host，并对写入请求校验本机 HTTP Origin。部署时保持回环监听，通过 SSH 进行身份认证；研究 Agent 的会话接口还要求工作台访问令牌，默认令牌在启动终端输出，也可用 `ALPHAX_WORKBENCH_TOKEN` 固定并在需要时更换以撤销授权。详细流程见[工作台指南](report/web/README.md#访问授权)。

```bash
ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 user@research-host
```

| 需要保留 | 目录或文件 |
| --- | --- |
| 工作台设置、运行记录与实验产物 | `report/web/.runs/`，含 `.execution/` 日志归档 |
| 研究 Agent 会话 | 默认 `report/web/.runs/.research/`，可用 `--research-store PATH` 指向持久目录 |
| 真实行情、因子库与研究产物 | 系统设置指向的本地路径和 CLI 的 `--output-dir` |
| Miner 长期研究记忆 | `--memory-db` 指定的 SQLite 文件 |

工作台一次执行一个实验任务，运行用户需要对输出和会话目录有写权限。默认工作台使用本地文件，启用 Miner 研究记忆时由程序初始化 SQLite。

## 项目导航

| 路径 | 内容 |
| --- | --- |
| [`quant-method/alphacrafter/`](quant-method/alphacrafter/) | Miner、Screener、Trader、滚动实验、因子 DSL 和研究会话 |
| [`quant-method/machine-learn/`](quant-method/machine-learn/) | 行情、特征构建、Qlib 与 XGBoost 模型对照 |
| [`report/web/`](report/web/) | React 工作台及 Python 服务 |
| [`report/benchmarks/`](report/benchmarks/) | 系统 Benchmark 的 fast/full 原始 JSON/CSV 和汇总报告 |
| [`requirements/`](requirements/) | Python 环境锁文件、平台要求和维护方法 |
| [`docs/`](docs/) | 架构、实验报告、数据审计和[工程规划](docs/ENGINEERING_ROADMAP.md) |

## 测试与贡献

在已激活的核心环境中使用 GNU Make 和 `unittest`。改动 Python、前端或依赖时，分别检查受影响入口，提交规则见 [AGENTS.md](AGENTS.md)。

```bash
ALPHAX_LEDGER="$(mktemp -d)/tests.sqlite3" make test PYTHON=python
python -m unittest discover -s integration -p test_workbench_agent.py -v
```

`make test-smoke PYTHON=python` 可单独运行滚动流水线集成测试。前端开发用 `npm --prefix report/web run watch`，在同一 Python 服务地址刷新页面。可选环境与 lint 命令见[依赖说明](requirements/README.md)，CI 定义见[测试工作流](.github/workflows/tests.yml)。

如果实验目录已存在，离线示例应换一个新目录。续跑中断的 `run_pipeline.py` 实验，可保留原参数和目录并加 `--resume`。若预检提示交易日覆盖不足，先核对面板、外部参考日历及窗口端点。 [排查与恢复](docs/alphacrafter/PIPELINE.md)

## 许可证与用途

仓库尚未通过 `LICENSE` 文件声明许可证。项目用于量化研究和教学。历史模拟与合成示例不构成投资建议，也不代表未来收益。

研究会话 TUI 使用 React 与 Ink（MIT），并参考/改编自 dsh-TUI 的设计模式与小型 MIT 逻辑；版权与许可全文记录在 [`docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md`](docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md)。
