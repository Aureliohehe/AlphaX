# AlphaX Phase 1 设计：Experiment Registry + Research Plan

日期：2026-12-26

## 目标与原因

AlphaX 当前 TUI 已具备成熟的会话、分支、流式输出和配对诊断展示，但研究资产仍以 **Session → Turn → Evaluation** 为中心组织：

- `ResearchSessions` 只持久化 `sessions / turns / events / evaluations`；
- “Experiment” 目前只是绑定单个 session 的 paired evaluation，ID 由 `session_id + pair` 生成，不能跨 session 复用或比较；
- 没有结构化的 Research Plan、批准门禁、父实验、代码版本、统一实验指纹或实验注册中心；
- 真实后端只有训练期配对诊断，TUI 的 Prototype 回测/收益曲线不能代表真实能力。

下一阶段不再继续扩充配色、动画或通用 CLI 功能。Phase 1 建立一个可长期积累的量化研究资产层：

> **Experiment 是 store 级全局资产，跨 Session 共享并允许父子谱系；Research Plan 是进入执行前的强制确认协议。**

Phase 1 的核心闭环为：

**结构化 Research Plan → 用户确认 → 注册 Experiment → Evaluation/Artifact 作为证据绑定 → Experiments 列表可检查、对比、复现。**

## 目标（Goals）

1. Agent 在执行评估前提出结构化 Research Plan，明确假设、数据范围、训练/验证区间、评价指标、控制/实验变量和否定条件。
2. 用户显式确认（`Enter Approve` / `e Edit` / `Esc Cancel`）后计划才冻结并进入可执行状态；编辑产生新 revision，不能原地篡改已批准协议。
3. 新增 store 级 Experiment Registry，记录可追溯的实验来源、配置、数据指纹、代码版本、状态、证据与产物。
4. 将真实 paired evaluation 绑定为 Experiment 的证据，而不是孤立于会话的临时卡片。
5. TUI 提供 Research Plan 批准卡片、Experiments 列表/详情、选择对比和复现入口；不增加无必要的全局快捷键。
6. 复用 `alphax/experiment.py` 已有的 fingerprint/版本/产物清单思路和现有 `ResearchSessions` 锁与事务机制。
7. 第一阶段提供**机械化、可验证**的 Research Quality Checks 基础框架；没有真实证据的检查只能显示 `Pending / Unverified`，不能由 LLM 宣称通过。

## 非目标（Non-Goals）

- 不实现真实样本外回测、净值曲线、组合构建或收益归因引擎。
- 不实现 Factor Workspace、完整实验演化树可视化、后台实验队列或长期研究记忆（保留字段和边界，Phase 4/5 再做）。
- 不改变 Prototype 的 `SIMULATED` 演示定位，也不把 Prototype 数据写入真实 Registry。
- 不重写 Python 为 TypeScript 真源；所有 Registry/Plan 业务逻辑、校验与持久化留在 Python 侧，TUI 只读 bridge 投影并发起命令。
- 不增加实时行情、自动交易、新闻聚合、持仓管理或通用 Coding Agent 功能。
- 不为了 Registry 增加新的大型依赖；沿用现有 SQLite、标准库、React/Ink 与 JSONL bridge。

## 反目标（Anti-Goals）

- 不得伪造指标、收益曲线、质量检查通过状态或样本外验证结论。
- 不得允许未批准/已过期 fingerprint 的 Research Plan 启动评估或回测。
- 不得把 LLM 文本声明当作 Guardrail 通过证据；检查结果必须来自结构化元数据或机械校验。
- 不得破坏已有 Session/CLI/Web 数据与锁语义；旧 session/evaluation 必须继续可读。
- 不得为“看起来像实验管理”而增加大量仅前端模拟的 Registry 组件而缺少后端真源。

## 约束（Constraints）

- 现有 store 根目录包含 `sessions.sqlite3`、`sessions/<sessionId>/...`；数据指纹和 pinned input 校验由 `research_pair.prepare_scope/evaluate_pair` 维护。
- 现有 `ResearchSessions` XML/SQLite schema 由 `research_branches.migrate(db)` 迁移，当前 `PRAGMA user_version = 1`；新 schema 需要兼容已有库并可重复启动。
- TUI 与 Python 通过 `report/tui/src/bridge/*` ↔ `quant-method/alphacrafter/alphax/tui_bridge.py` JSON Lines 协议通信；不允许 TS 直接读写 SQLite。
- 现有 Agent 工具为 `list_features / validate_expression / recall_evidence / submit_pair_evaluation / get_pair_evaluation`；模型上下文限定训练期窗口。
- 旧 evaluation 已存在且可能没有 experiment 关联；兼容读取优先于强制迁移。
- 当前 CI 核心环境无 `textual`/Node 依赖，TUI 测试由 `make test-tui` 覆盖；全部既有 Python/TS/PTY 测试必须保持通过。

## 方案比较

### 方案 A：Session 内扩展 Experiment 视图

仅在现有 `evaluations` 表增加少量展示字段，在 TUI 用当前 session 的 evaluation 模拟 Experiments 列表。

- 优点：改动最小，几乎不需要迁移。
- 缺点：无法跨 session 复用、比较、复现；没有真正的全局实验资产；容易继续把 Session 当核心对象；后续 Factor Workspace/Lineage/Queue 都要重做 schema。
- 结论：否决。它只解决展示，不解决研究资产持久化。

### 方案 B：独立 Experiment 服务与独立存储文件

新建独立 SQLite/目录作为实验库，由独立 Python 服务或 CLI 管理，TUI 同时连接 Session bridge 与 Experiment 服务。

- 优点：边界清晰，理论上可独立演进。
- 缺点：多进程/双 store 一致性与事务复杂；evaluation 产物、dataset fingerprint、锁和 session 上下文需要跨库拼接；容易产生第二套真源。
- 结论：否决。Phase 1 的 Experiment 与 Session/Evaluation 强关联，分开存储会过早增加复杂度。

### 方案 C：同一 store 内的全局 Experiment 领域层（选定）

在现有 `ResearchSessions` 使用的同一个 SQLite store 中新增 Experiment/Plan/Evidence/Artifact 表和 Python 领域模块；通过现有 bridge 暴露 API；TUI 增加 Plan 卡片与 Experiments 视图。

- 优点：单事务、单锁、单真源；复用 scope/data fingerprint、evaluation artifact、迁移机制与 bridge；支持跨 session 全局检索与后续 lineage。
- 缺点：需要改造 schema migration、agent 工具链和 bridge 协议；必须谨慎处理旧 evaluation 兼容。
- 结论：**选定**。它最符合“可复现、可追溯、可积累研究资产”的目标，同时避免引入独立服务。

## 领域模型与存储

### 1. Experiment

一次可追溯的研究实验，全局属于当前 store，可关联来源 session/branch/turn，也可独立存在。

建议字段：

```text
experiments
  id                     TEXT PRIMARY KEY        -- uuid/hex，短显示 exp-<8hex>
  created_at             TEXT NOT NULL
  updated_at             TEXT NOT NULL
  parent_experiment_id   TEXT NULL REFERENCES experiments(id)
  source_session_id      TEXT NULL REFERENCES sessions(id)
  source_branch_id       TEXT NULL
  source_turn_id         INTEGER NULL
  title                  TEXT NOT NULL             -- 由 hypothesis/因子简短摘要生成，可编辑
  plan_status            TEXT NOT NULL             -- awaiting_confirmation|approved|rejected|superseded|stale
  run_status             TEXT NOT NULL             -- idle|queued|running|completed|failed|cancelled
  active_revision        INTEGER NOT NULL DEFAULT 1
  active_plan_id         TEXT NULL
  config_fingerprint     TEXT NULL
  dataset_fingerprint    TEXT NULL
  code_version           TEXT NULL
  evaluation_config_json TEXT NOT NULL
  created_by             TEXT NOT NULL DEFAULT 'local_user'
```

状态约束：

- `plan_status` 与 `run_status` 分离：计划等待确认时 `run_status = idle`。
- 只有 `plan_status = approved` 且 revision/fingerprint 未变更才允许执行/排队评估或复现执行。
- 修改计划不会修改旧 revision，而是产生 `revision + 1`，并重置 `plan_status = awaiting_confirmation`。
- 当 pinned data 或代码版本在批准/执行前发生变化，revision 变为 `stale`，`plan_status` 同步为 `stale`；必须创建新 revision 重新确认，不能继续执行。
- `rejected`/`superseded` 保留在历史中，不删除。

### 2. Research Plan Revision

结构化研究协议，按 revision 不可变追加保存。

```text
experiment_plan_revisions
  experiment_id          TEXT NOT NULL REFERENCES experiments(id)
  revision               INTEGER NOT NULL
  plan_id                TEXT NOT NULL
  created_at             TEXT NOT NULL
  state                  TEXT NOT NULL             -- awaiting_confirmation|approved|rejected|superseded|stale
  plan_fingerprint       TEXT NOT NULL             -- sha256(canonical(plan payload))
  hypothesis             TEXT NOT NULL
  protocol_json          TEXT NOT NULL
  scope_snapshot_json    TEXT NOT NULL             -- 提案时冻结的 pinned session scope 快照
  dataset_fingerprint    TEXT NOT NULL             -- scope.data_version + panel/calendar 哈希的组合快照
  code_version           TEXT NOT NULL             -- commit 或 commit+dirty:<hash>
  config_fingerprint     TEXT NOT NULL             -- 可复现配置指纹（见下）
  created_from           TEXT NOT NULL             -- agent|user_edit|reproduce
  approved_at            TEXT NULL
  notes                  TEXT NULL
  PRIMARY KEY (experiment_id, revision)
```

`protocol_json` 最小字段：

```json
{
  "market": "us",
  "universe": "S&P 500",
  "as_of": "2022-12-30",
  "train_start": "2016-01-04",
  "train_end": "2019-12-31",
  "validation": { "start": "2020-01-01", "end": "2021-12-31" },
  "prediction_horizons": ["1d", "5d"],
  "metrics": ["rank_ic", "rank_icir", "coverage", "turnover"],
  "primary_metric": { "horizon": "5d", "name": "delta_rank_ic" },
  "control": { "expression": "..." },
  "variant": { "expression": "..." },
  "falsification_criteria": "5d Δ Rank IC <= 0 或 ICIR 不改善 / 覆盖率低于阈值",
  "notes": "..."
}
```

说明：

- Phase 1 的 Research Plan **必须绑定到已 pin 的 session scope**（`market/universe/as_of/train_start/train_end`、`scope.data_version` 与 panel/calendar sha256）；不允许计划自行漂移到不同 universe/数据集。修改数据范围必须创建新的 session/scope，而不是在旧实验上静默改字段。
- 当前评估器只真实产出 `1d/5d` horizon 与 `rank_ic / rank_icir / turnover` 指标；`protocol_json` 的 horizons/metrics 必须是对现有能力的子集，其他值在计划校验阶段拒绝。
- `validation` 窗口在 Phase 1 仅作为协议记录与检查项，**没有真实样本外评估器时必须显示 `Pending / Unverified`**，不能当作已验证结果。
- 表达式使用现有 `canonical_expression()` 规范化；控制/实验变量必须有可渲染且可验证的 AST/表达式，且两者不能相同。
- `primary_metric` 为必填字段，例如 `{ "horizon": "5d", "name": "delta_rank_ic" }`；Registry 列表与对比只展示该字段对应的真实结果，不猜指标。
- `hypothesis` 与 `falsification_criteria` 自由文本保存并纳入 `plan_fingerprint`；计算 `config_fingerprint` 不依赖自由文本。

### 3. Experiment Evidence

将 evaluation 或其他未来证据绑定到 Experiment，而不是替换现有 session evaluation 表。

```text
experiment_evidence
  experiment_id          TEXT NOT NULL REFERENCES experiments(id)
  plan_revision          INTEGER NOT NULL            -- 必须指向已批准的 revision
  plan_fingerprint       TEXT NOT NULL
  config_fingerprint     TEXT NOT NULL
  session_id             TEXT NOT NULL REFERENCES sessions(id)
  evaluation_id          TEXT NOT NULL
  evidence_kind          TEXT NOT NULL             -- paired_training_diagnostic|out_of_sample|backtest|...
  created_at             TEXT NOT NULL
  PRIMARY KEY (experiment_id, plan_revision, session_id, evaluation_id)
  FOREIGN KEY (experiment_id, plan_revision) REFERENCES experiment_plan_revisions(experiment_id, revision)
  FOREIGN KEY (session_id, evaluation_id) REFERENCES evaluations(session_id, id)
```

- Phase 1 只写入 `paired_training_diagnostic`。
- 证据、质量检查、Registry 主指标与 diff 都按 **当前 `active_revision` + `config_fingerprint`** 过滤；旧 revision 的证据保留用于历史审计，但不会自动算作新 revision 的通过证据。
- 旧 evaluation 不自动生成假 hypothesis 或假 experiment；仍可通过原 session history 读取，Registry 不伪造其来源。显式登记旧评估可在后续阶段提供；Phase 1 不做隐式迁移。

### 4. Experiment Artifact

记录实验关联的产物引用，不移动/复制现有文件。

```text
experiment_artifacts
  experiment_id          TEXT NOT NULL REFERENCES experiments(id)
  artifact_id            TEXT NOT NULL
  kind                   TEXT NOT NULL             -- evaluation_result|backtest|report|dataset_manifest|...
  path                   TEXT NOT NULL             -- 相对 store root 或绝对路径，只读引用
  sha256                 TEXT NULL
  created_at             TEXT NOT NULL
  PRIMARY KEY (experiment_id, artifact_id)
```

Phase 1 至少登记 evaluation 的 `result.json` 引用。

### 5. Fingerprint 与溯源

复用 `alphax/experiment.py` 的等宽/排序 JSON SHA-256 思路，但 Phase 1 在 `research_experiments.py` 提供独立 helper，避免耦合旧 pipeline run 目录：

- `plan_fingerprint`：对 revision 的完整协议（含 hypothesis/falsification/metrics/windows/expressions/primary_metric）规范化 JSON 后计算。
- `config_fingerprint`：对可复计算条件计算：
  - `market/universe/as_of/train_start/train_end` 与 configured validation；
  - `control/variant` canonical AST；
  - horizons、metrics、primary_metric 与 evaluation policy version；
  - `dataset_fingerprint`（`scope.data_version` + panel/calendar sha256）；
  - `code_version`（见下）。
- **冻结时机**：`propose_research_plan` 创建 revision 时即复制并保存 `scope_snapshot_json`、`dataset_fingerprint`、`code_version`、`config_fingerprint`。`approve_plan` 重新验证当前 session scope pinned inputs 与代码版本仍与 revision 快照一致；不一致则拒绝批准并把 revision 标记为 `stale`，需要 `edit_plan` 生成新 revision。执行（`evaluate`）前再次验证，任何漂移都拒绝发布结果。
- **代码版本**：记录 `git commit`；工作区 dirty 时必须记录 `commit+dirty:<sha256>`（对 `git diff`/未跟踪源码清单做摘要），不能把有未提交改动的代码当成相同版本。若无法取得 git 信息，记录 `null` 并在 Guardrails 标记 warning，不伪造提交号。
- 相同 `config_fingerprint` 的 Experiment 在 Registry 标记为 `duplicate of <id>`，`reproduce` 或新建时返回警告，避免重复计算。
- 一个 evaluation 可以显式关联多个 Experiment，但仅当它们的 `config_fingerprint` 相同；否则视为不同配置，不允许共享证据。

### 6. Guardrails（Phase 1 最小机械检查）

检查结果附 `evidence` 引用，状态枚举：`checked | warning | failed | pending | unverified`。LLM 不能直接写入通过结果；由后端根据持久化数据计算：

| 检查项 | Phase 1 行为 |
| --- | --- |
| `protocol_complete` | 校验必填字段、control/variant 有效且不同，缺失则 failed |
| `data_fingerprint` | 校验 scope pinned inputs 与 panel/calendar sha256；缺失或失配 failed/warning |
| `date_split` | 校验 `train_start <= train_end <= as_of`；validation 与 train 不重叠且在其后 |
| `code_version` | git commit 可取得 checked，否则 warning |
| `evaluation_evidence` | 当前 active revision 有 completed evaluation/evidence 为 checked，否则 pending |
| `revision_consistency` | 当前 evidence 的 plan_fingerprint/config_fingerprint 是否匹配 active revision；不匹配则清除当前指标并 warning |
| `lookahead_bias` | Phase 1 只能检查已有 policy/label 元数据完整性；无法证明时 `unverified`，不得报 checked |
| `survivorship_bias` | 无机械证据，`unverified` |
| `out_of_sample_validation` | 无真实 OOS 评估，`pending` |
| `cost_and_sensitivity` | 无真实执行证据，`pending` |

后续阶段扩展真实检查实现；Phase 1 先建立稳定 schema、状态语义与展示。

## 后端接口与兼容

### Python 模块

新增 `quant-method/alphacrafter/alphax/research_experiments.py`（名称可调整）：

- 纯函数：canonical plan 校验、fingerprint、checks、registry row 投影。
- `ExperimentRegistry` 或由 `ResearchSessions` 委派的方法：
  - `create_plan(session_id/branch_id, plan, source='agent')`
  - `get_experiment(id)` / `list_experiments(filter)`
  - `approve_plan(experiment_id, revision)`
  - `edit_plan(experiment_id, base_revision, patch)` → 创建新 revision，等待确认
  - `reject_plan(experiment_id, revision)`
  - `attach_evaluation(experiment_id, session_id, evaluation_id)`
  - `reproduce_experiment(experiment_id, target_session_id?)` → 默认使用源 experiment 的 `source_session_id`，目标 session scope 必须与源 revision 快照一致；否则返回明确错误，不创建可执行子实验。
  - `compare_experiments(ids)`（至少 2 个；元数据/配置/证据/指标 diff）
- `ResearchSessions.__init__` 调用 schema migration，确保旧库升级且幂等：
  - 新增表使用 `CREATE TABLE IF NOT EXISTS`；
  - 扩展 `research_branches.migrate` 的版本上限/迁移链到 v2，旧 v0/v1 自动升级，不丢数据。

### Agent 工具与门禁

- 新增工具 `propose_research_plan`：接受 hypothesis、protocol 字段、control/variant 表达式等，创建 `awaiting_confirmation` 的 Experiment + revision，返回 `experiment_id/revision/plan_fingerprint/status`。
- `submit_pair_evaluation` 接受 `experimentId`；**Agent 工具与 TUI/bridge 新流程要求必须有已批准且当前 revision 的 Experiment**。若当前 session 恰有一个 approved 且未变更的 experiment 且未传 `experimentId`，可自动绑定；存在多个 approved 时返回歧义错误，要求显式传入，不猜测。
- 校验控制/实验变量必须与已批准 protocol 的 canonical control/variant 完全一致；控制/实验表达式必须不同；不得用已批准计划提交任意其他 pair。
- **门禁必须在两个时点检查**：提交/排队时检查一次；`evaluate()` 执行前再次检查 experiment 当前 revision/fingerprint、plan_status 与 pinned scope/代码快照。若执行前计划被编辑、拒绝、superseded 或数据/代码变化，则拒绝对照评估并写入明确失败原因，不发布 `result.json`。
- 兼容旧数据：已存在的历史 evaluation 仍可读取/展示；直接 Python `ResearchSessions` 的 legacy unplanned 路径（仅用于旧数据/兼容测试）明确标记为未注册，不进入 Registry 作为正式 evidence。新 TUI bridge 不提供绕过计划门禁的新评估提交入口。
- `ResearchContext`/system prompt 更新，要求 Agent 在提交评估前先提出并确认计划，并在输出中引用 experiment ID。

### Bridge 协议

在 `tui_bridge.py` 增加方法（JSON Lines 协议不变）：

- `list_experiments` — 返回当前 store 的 Registry 摘要（支持 session/query/status 过滤）；
- `get_experiment` — 返回详情、plan revisions、evidence、artifacts、checks；
- `approve_plan` / `edit_plan` / `reject_plan`；
- `reproduce_experiment`；
- `compare_experiments`；
- 可选事件 `experiment_updated` / `plan_proposed`，由 controller 刷新 TUI；
- `show` 响应可附带当前 session 关联的 `experiments` 摘要或 latest pending plan ID，避免额外请求；不改变现有 `turns/evaluations` 字段语义。

所有输入在 Python 侧校验；TS 不解析业务规则，只展示错误文案。

## TUI 交互设计（Phase 1 最小闭环）

### 1. Research Plan 确认

当 session 存在 `awaiting_confirmation` 计划时，Transcript 或 Inspector 顶部显示结构化协议块（不伪造指标）：

```text
◇ RESEARCH PLAN   exp-a1b2c3d4 · Awaiting confirmation
Hypothesis      平滑后的低波动因子相比短窗口因子具有更稳定的截面预测能力。
Universe        S&P 500
Training        2016-01-04 – 2019-12-31
Validation      2020-01-01 – 2021-12-31 (Pending)
Horizons        1d / 5d
Metrics         Rank IC · ICIR · Coverage · Turnover
Control         -ts_std(return_1d, 20)
Variant         -ts_mean(ts_std(return_1d, 20), 5)
Falsification   5d Δ Rank IC <= 0 或 ICIR 不改善

Enter Approve · e Edit · Esc Cancel
```

交互：

- `Enter` 调用 `approve_plan`，成功后更新状态为 approved，并刷新 Registry/Transcript；
- `e` 打开 Plan Editor 浮层（字段分组，Tab 切换字段，文本编辑；保存生成新 revision，状态回到 awaiting_confirmation，Esc 取消编辑不改变原 revision）；
- `Esc` 取消当前 revision（保留审计记录，状态 rejected），回到 Composer；
- 运行中禁止批准/切换；确认操作在对应焦点/浮层内生效，不新增全局快捷键。

### 2. Experiments Registry

Inspector 的 `EXPERIMENTS` 升级为当前 session 关联实验列表；`Ctrl+R` 从“当前 session 的实验历史”升级为全局 `◇ EXPERIMENTS` Registry（不再新增快捷键）。列表支持按当前 session 过滤/全部切换或默认全部、搜索仅通过上下文输入，不增加复杂焦点：

```text
◇ EXPERIMENTS   4 runs
Experiment   Stage                Primary metric     Updated
exp-014      Training diagnostic  5d Δ Rank IC 0.031  2026-12-26 10:00
exp-016      Approved             —                   ...
exp-021      Running              —                   ...

Enter Inspect · Space Select · d Compare · r Reproduce · Esc Close
```

- `Stage` 严格由 status/evidence 计算：`Awaiting confirmation`, `Approved`, `Running`, `Training diagnostic`, `Failed`, `Cancelled`；不使用伪造的 `Validated` 标签。
- `Primary metric` 仅从已完成 evaluation artifact 读取，并注明指标名；无证据显示 `—`。
- `Space` 最多选择 2 条；`d` 打开 `EXPERIMENT DIFF` 对比两个实验（复用现有 diff 风格，显示配置、数据、代码版本、状态、证据和真实指标差异）。
- `r` 基于当前已批准 revision 创建复现子实验：复制协议/配置，写入 `parent_experiment_id` 与 `created_from='reproduce'`；默认使用源 experiment 的 `source_session_id`，也可指定兼容 target session。**子实验一律创建为 `awaiting_confirmation`**（不会自动执行或继承批准状态），必须重新 `Enter Approve`；目标 session 的 scope/data fingerprint 必须与源 revision 快照一致（不一致时提示并阻止批准，需新建/编辑计划）。不得复用旧结果冒充新实验。
- `Enter` 打开详情：Hypothesis、Protocol、Dataset fingerprint、Code version、Evaluation config、Evidence、Artifacts、Quality checks；只读。
- `Primary metric` 与 `run_status` 选择规则：protocol 必须显式声明 `primary_metric`；Registry 从当前 active revision 的**最新一条已完成 evaluation** 提取该指标（若 primary_metric 为 delta 则取 `variant_minus_control`，否则取 control/variant 对应字段，按协议显式角色），若没有完成证据显示 `—`。`run_status` 按当前 revision 证据状态聚合：任何 `running` → `running`，否则有任何 `queued` → `queued`，否则取最新一条终态（completed/failed/cancelled）；多轮 evidence 在详情显示列表，不用成功结果掩盖最新失败或取消。
- 旧 session 的未关联 evaluations 仍在原有 history/detail 路径可见，但不出现在 Registry 的已注册实验中。

### 3. Quality Checks 展示

Registry 详情/Inspector 的 `CHECKS` 面板固定展示检查项及状态/证据摘要：

- `Checked` 必须附机械证据（如 fingerprint hash / 字段校验结果）；
- `Warning/Failed` 使用 warning/error 语义色；
- `Pending/Unverified` 不伪装通过，明确说明原因（如“尚无真实 OOS 评估”）。

## 迁移与实施阶段

1. **Schema 与领域层**：新增 migration v2、`research_experiments.py`、CRC/fingerprint/checks 单测；现有 session/evaluation 数据保持可读。
2. **Agent/Bridge 接入**：`propose_research_plan` 工具、evaluation 绑定、approve/edit/reject/reproduce/compare bridge 方法与 Python 集成测试。
3. **TUI Research Plan**：Plan 投影、确认/编辑/取消交互、Ink 无头交互测试。
4. **Experiments Registry**：全局列表/详情/对比/复现、Inspector 关联显示、TS 测试。
5. **验收与文档**：更新 `report/tui/DESIGN.md`、README 与真实终端截图；全量 `make test-tui`、核心 Python 测试与 CI 通过。

## 验收标准

- [ ] 旧 store 启动时自动升级 schema，原有 sessions/branches/turns/evaluations/artifacts 可读且不丢失。
- [ ] Agent 提议计划后生成唯一的 Experiment + Plan revision，状态为 `awaiting_confirmation`，免费文本 hypothesis 与结构化协议均可查看。
- [ ] 未批准计划无法启动评估/回测并返回明确、可操作错误；修改计划生成新 revision 并使旧批准失效；排队后、执行前计划变化或数据/代码漂移会被执行门禁再次拦截且不发布结果。
- [ ] 批准后可提交与协议 canonical control/variant 一致的对照评估；evaluation 通过 evidence 表绑定当前 active revision 的 Experiment，结果和 artifacts 可在 Registry 详情中查看；不同 revision 的旧证据不计入当前检查。
- [ ] `config_fingerprint` 相同的数据/配置组合被识别为 duplicate；`r` 复现创建带 `parent_experiment_id` 的新实验并保持 `awaiting_confirmation`，不复制旧结果冒充完成；数据/代码版本变化会产生 `stale` 或要求新 revision。
- [ ] Registry 可跨 session 列出实验，显示真实 Stage/指标/状态；`Space + d` 对比两个实验，`Enter` 详情操作不修改数据。
- [ ] Guardrails 由机械校验计算，至少覆盖 protocol_complete、data_fingerprint、date_split、code_version、evaluation_evidence；OOS/survivorship/sensitivity 在无证据时为 `Pending/Unverified`。
- [ ] Prototype 仍只展示 `SIMULATED` 数据，不写入真实 Registry。
- [ ] 现有 Node/Ink、Python bridge、PTY、核心 Python 测试全部通过；`make test-tui` 与 CI 全绿。
