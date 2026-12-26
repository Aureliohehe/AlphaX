# AlphaX TUI — Quiet Quant Design System

> Stage 1 Design Foundation. 本文档是 AlphaX 终端工作台的视觉与交互规范源文件；
> 实现位于 `report/tui/`，语义主题 token 在 `src/theme.ts`，布局与排版内核在
> `src/layout.ts`，符号表在 `src/symbols.ts`。

## 1. 产品定位与品牌

AlphaX 是面向量化研究者的 **Agent 研究工作台**：围绕因子挖掘与筛选、策略研究与
回测、多 Agent 协作、量化实验管理和研究结果审查。它不是行情终端，也不是通用
Agent CLI 换一套金融配色。

**品牌标识（原创，v2 视觉升级）**

- 品牌标记：`◈ AlphaX`（几何菱形标记 + 字标），`◈` 使用 `accent`，`AlphaX` 使用
  `strong`/bold；品类说明 `quantitative research` 使用 `secondary`，窄屏时省略。
- Agent 标识：`α Agent`（连接 AlphaX 的希腊字母 alpha），状态仍使用统一语义符号。
- 结果标识：`◇ RESEARCH RESULT` / `◇ EQUITY CURVE`，`◇` 使用 `accent`。
- 欢迎页视觉中心：居中的 `◈ / AlphaX / Your quantitative research partner.`、
  `START RESEARCH` 与三项可交互研究任务建议。
- 顶栏不再使用旧版 `像素鲸`、`aster`、`αx` 或其他外部产品标识。

**设计原则**

1. **会话优先**：Transcript 是视觉中心；Inspector 可折叠，不与 transcript 争夺主视觉。
2. **克制**：不使用完整边框堆叠、卡片墙、霓虹色、渐变、Emoji、ASCII Art 或装饰性分隔。
3. **对齐即结构**：通过列对齐、留白（0/1/2 cell）、语义颜色与字重（normal/bold）建立层级。
4. **风险不美化**：亏损、回撤、缺失数据、失败/取消状态必须如实、显眼但不喧闹。
5. **数据诚实**：不伪造曲线与回测指标；数据不足时展示空状态；演示数据必须明确标注。
6. **键盘优先**：主要操作无需鼠标，所有状态变化有即时反馈；保留现有可用快捷键。

## 2. Theme Tokens — Quiet Quant

### 2.1 固定基础 token

| Token | Hex | 语义用途 |
| --- | --- | --- |
| `background` | `#101715` | 根背景、反色文字（如 `onAccent`） |
| `surface` | `#19231E` | Inspector 区、输入区、选中行底、工具卡/浮层表面 |
| `border` | `#303C35` | 极细分割线、输入光标/边缘、次级结构 |
| `foreground` | `#D6DED5` | 正文、数值、用户消息正文 |
| `muted` | `#84958B` | 元信息、标签、说明、非活跃状态 |
| `accent` | `#B5CBA9` | 品牌、当前选中、焦点、正在运行、关键交互 |
| `success` | `#91B99B` | 完成、通过、正向状态 |
| `warning` | `#D3B77C` | 警告、取消、待确认、数据缺失提示 |
| `error` | `#D18C8C` | 错误、失败、严重风险值 |

所有组件颜色必须通过 `ThemeColors` 语义角色取得，禁止在组件中写死颜色字面量。

### 2.2 派生语义角色（v2 强化文字层级）

`ThemeColors` 额外提供兼容与语义别名，均从以上九个基础 token 派生：

| Role | Value | 用途 |
| --- | --- | --- |
| `strong` | `#EFF4EE` | 关键数值、主标题、当前输入、选中主标签 |
| `heading` | `#E4ECE4` | 组件/区域标题（`AGENTS`、`RESEARCH RESULT`、`INSPECTOR` 等，配合 bold） |
| `secondary` | `#ADBCB1` | 次要正文、表头、描述、控件提示（不滥用 `muted`） |
| `onAccent` | `background` | accent 底色上的文字 |
| `selected` | `surface` | 选中行底色，配合 `accent` 前缀 `›` |
| `prompt` | `surface` | Composer 表面 |
| `tool` | `surface` | 工具调用摘要/详情表面 |
| `user` | `foreground` | 用户消息正文；人物标签用 `muted` |
| `info` | `accent` | 中性提示 |
| `subtle` | `muted` | 兼容别名 |

降级映射：ANSI 256 中 `strong=#FFFFFF`、`heading=#EEEEEE`、`secondary=#B2BEB5`；
ANSI 16 中 `strong/heading=whiteBright`、`secondary=white`。Muted (`#84958B`) 只用于
真正的 tertiary 元信息（路径、时间戳、非活跃状态），不再承担标题与正文职责。

### 2.3 颜色降级

`detectColorMode(env)` 按终端能力选择调色板，`resolveTheme()` 自动应用：

| 模式 | 触发条件 | 行为 |
| --- | --- | --- |
| `truecolor` | `COLORTERM=truecolor/24bit`、`FORCE_COLOR=3`、`TERM=*direct*`、`ALPHAX_TUI_COLOR=truecolor` | 使用 2.1 精确 Hex |
| `ansi256` | `TERM=*256color*`、`FORCE_COLOR=2` | 使用 xterm-256 近似色（保持色相与明度关系） |
| `ansi16` | 其他 ANSI 终端、`ansi` 主题、`FORCE_COLOR=1` | 命名色：`black/gray/white/green/yellow/red`；状态语义优先于色相 |
| `none` | `NO_COLOR`、`FORCE_COLOR=0`、`ALPHAX_TUI_COLOR=none` | 返回空调色板；交互式 TUI 入口拒绝启动并提示，非交互 CLI 不受影响 |

- 主题名：`quiet-quant`（默认，按终端能力自动降级）、`ansi`（强制 16 色）、`auto`
  （等同 `quiet-quant`）。旧偏好 `alpha-night` / `alpha-day` 自动迁移为 `quiet-quant`。
- `alpha` 语义优先级：焦点/选中 > 运行中；完成用 success；警告/取消用 warning；失败用 error。
  负收益/回撤使用 `error` 或 `warning`，不得隐藏或弱化为 muted。

## 3. Layout System

### 3.1 终端断点（列宽）

布局几何常数在 `src/layout.ts`：

| 断点 | 列宽 | 行为 |
| --- | --- | --- |
| `too_small` | `< 32` | 仅显示“终端过小（至少 32 列）”并等待 resize |
| `narrow` | `32 – 92` | 单列；Inspector 默认隐藏，`Ctrl+B` 打开独立 Inspector 视图；Header 紧凑 |
| `wide` | `>= 93` | 双栏：Transcript + 1 列间隔 + Inspector（最小 64 / 28 列） |
| `compact` | `< 80` | 隐藏非必要副标签（如 `quant research`、时间戳可省略） |
| `showSecondary` | `>= 56` | 显示次要工作区/状态信息 |

- `CHAT_MIN_COLUMNS = 64`、`PANEL_MIN_COLUMNS = 28`、`DIVIDER_COLUMNS = 1`。
- 默认分栏比例 `DEFAULT_RATIO = 0.68`（120 列 → 81 / 38）。
- Inspector 可在宽屏中折叠；折叠后 Transcript 占满全宽。窄屏中 Inspector 自动隐藏，
  `Ctrl+B` 切换为独立视图，不挤压 Transcript。

### 3.2 工作台区域

```text
┌ Header (2 行 + 1 行细分隔线) ────────────────────────────────────┐
│ αx AlphaX  quant research                    ● Research        │
│ ~/research/alphax                     CSI 300 · 2019–2025      │
├────────────────────────────────────────┬───────────────────────┤
│ Transcript（视觉中心，开放，无边框）    │ Inspector（可折叠）    │
│  USER 消息 / Agent 回复 / 流式文本      │ AGENTS                 │
│  AgentPipeline / FactorTable           │ PLAN                   │
│  BacktestSummary / EquityCurve         │ EXPERIMENT             │
│  ResearchArtifact / 工具调用 / 错误     │ CONTEXT                │
│                                        │ ARTIFACTS              │
│                                        │ RUN                    │
├────────────────────────────────────────┴───────────────────────┤
│ Composer（多行输入、slash 补全、@ 产物引用、历史）              │
│ Status Bar（模型 · 模式 · 必要快捷键）                          │
└────────────────────────────────────────────────────────────────┘
```

- **Header**：第 1 行品牌/名称 + 研究模式；第 2 行工作区路径 + 标的/范围；下方一条
  `border` 色细线。空间不足时优先保留品牌、模式、工作区；路径用中间省略
  `truncateMiddle()`。
- **Transcript**：左右 `paddingX=1`；不使用外框。消息/组件之间用 1 行空白分组。
  组件内部不再嵌套边框；只允许单选/焦点输入框使用极细边缘。
- **Inspector**：宽屏固定在右侧，宽度由分栏几何决定（`>= 28` 列，默认 ≈ 32%）。
  窄屏作为独立视图；不使用卡片堆叠，分组之间空 1 行，标题使用 muted 大写短标签。
- **Composer**：固定在底部，默认 2 行（输入行 + 提示/补全），最高 8 行；
  slash/mention 补全列表浮在输入区上方，最多 5 项，不推挤 transcript 布局。
- **Status Bar**：固定 1 行，左：模型 · 研究模式 · 状态（必要时），右：必要快捷键；
  窄屏减少右侧快捷键，只保留 `?`。
- **浮层**：帮助、历史/ExperimentDiff、产物预览、审批以居中无外框/单细线表面呈现，
  宽度 `min(columns - 4, 82)`，不改变下层工作台布局。

### 3.3 高度与滚动

- 任何终端高度下 Header、Composer、Status Bar 保持可见；Transcript 在剩余空间内展示。
- 用户向上阅读历史时**不强制滚到底部**；流式输出只追加文本，不重置滚动位置。
  有新内容而用户未在底部时，在 Composer 上方显示一行 muted 提示（如 `↓ 有新输出`）。
- 长会话按轮次窗口加载，保留现有 `Ctrl+E` 加载更早轮次机制；不在本阶段改变数据语义。

## 4. Typography and Symbol Rules

### 4.1 文本层级

终端使用等宽字体，不假设特定字体可用。层级由字重与颜色共同建立：

| 层级 | 样式 | 用途 |
| --- | --- | --- |
| Brand / 主标题 | `accent` + bold | `αx` 标识、关键标题 |
| 正文 | `foreground` | Agent 回复、消息正文、数值 |
| 强调正文 | `foreground` + bold | 表格当前行、关键指标名称 |
| 标签 | `muted`（必要时 bold/大写） | `YOU`、`AGENTS`、列标题、元信息 |
| 交互焦点 | `accent` + 前缀 `›` | 选中行、当前输入、选中产物 |
| 状态 | 语义色 + 状态符号 | 成功/运行/失败/取消 |
| 代码/参数 | `muted` 或 `foreground` 等宽 | 工具参数、表达式、路径（不默认输出原始 JSON） |

- 同一行最多一个 accent 视觉焦点；避免大片同色同权重文本。
- 中文/英文混排宽度使用 `displayWidth()`（CJK 全角=2，组合字符=0），列对齐使用
  `alignCell()`，截断使用 `truncateDisplay()` / `truncateMiddle()`。
- 换行使用 `wrapDisplay()`；路径过长优先中间省略；表格数值列固定宽度、右对齐。
- Markdown 保留标题、粗体、列表、行内代码和表格语义，去除原始标记；JSON 默认以
  摘要/结构化字段展示，原始内容仅在展开详情或产物预览中显示。

### 4.2 符号表（`src/symbols.ts`）

| 符号 | 含义 | 规则 |
| --- | --- | --- |
| `❯` | Composer 输入提示 | 仅在输入区行首 |
| `◈` | AlphaX 品牌标记 | 仅用于品牌字标与欢迎页视觉中心 |
| `α` | Agent 标识 | 仅用于 Agent 消息/状态行 |
| `◇` | 研究结果标识 | 用于 `RESEARCH RESULT` / `EQUITY CURVE` / 工作区标题 |
| `›` | 选中/焦点 | 后跟空格；必须是 accent |
| `·` | 元信息分隔 | 正文中不连续使用 |
| `✓` | 完成/通过 | success 色，或 muted 表示非活跃 |
| `◉` | 运行中 | accent 色 |
| `○` | 等待/待办 | muted 色 |
| `✕` | 失败 | error 色 |
| `⊘` | 已取消 | warning 色 |
| `▸` / `▾` | 折叠 / 展开 | 必须与可展开内容相邻 |
| `→` | 因果/范围指向 | 少量使用 |
| `│` `─` | 极细分隔线 | 仅用于区域分隔，不构成方框 |
| `█` `▒` `░` | 进度/占比条 | 长度固定，避免随文本跳动 |
| `⣿` (Braille) | EquityCurve 曲线 | 2×4 点阵，按行绘制 |
| `▁▂▃▄▅▆▇█` | Sparkline | 仅在空间受限时使用 |

禁止：Emoji（含状态图标）、ASCII Art 大字、装饰性 `★ ✨ 🚀`、多层 `╭─╮` 方框、
与文本无关的波浪线。所有符号在等宽终端中宽度为 1。

## 5. Component Specifications

组件实现位于 `src/components/` 与 `src/prototype/`；数据 props 保持纯函数投影，
Stage 3 直接接入 `ShowData` / AgentEvent，不把业务逻辑放进组件。

### 5.1 AgentPipeline

- 数据：`{ id, name, role?, status: 'pending'|'running'|'completed'|'failed'|'cancelled', elapsedMs?, candidates?, summary?, detail? }`。
- 行格式：`✓ Miner        12 candidates · 3.2s`（名称左对齐，摘要/耗时 muted）。
- 状态符号/颜色：pending `○` muted；running `◉` accent；completed `✓` success；
  failed `✕` error；cancelled `⊘` warning。
- 失败/取消行下一行显示 `reason`（error/warning），不隐藏部分结果；支持展开详情。
- 表格化对齐：名称列固定宽度（最长名称自适应并设上限），候选/耗时列右对齐。

### 5.2 FactorTable

- 数据：`{ id, name, rankIc, icir, coverage, turnover?, description?, expression?, sample?: 'in'|'out' }[]`。
- 列：`Factor`（左对齐）、`Rank IC`（右对齐 8）、`ICIR`（右对齐 7）、
  `Coverage`（右对齐 8），可选 `Turnover`。列间 2 空格，不使用竖线/边框。
- 标题行 `muted`，当前选中行以 `› ` 前缀 + `accent`/bold 标识。
- 排序：`s` 循环切换 `Rank IC ↓` / `ICIR ↓` / `Coverage ↓` / 名称顺序；列标题显示当前排序。
- 展开：`Enter` / `Space` 在选中行下方缩进显示描述、表达式与样本区间；再按折叠。
- 缺失指标显示 `—`（muted），不补零；覆盖率、IC 等按固定小数位与百分号对齐。
- 自身可滚动/选中但默认展示前若干行并显示 `… 还有 N 个因子`；不因动态更新改变列宽。

### 5.3 BacktestSummary

- 数据：`{ label?, simulated?: boolean, inSample: BacktestBlock, outOfSample: BacktestBlock, benchmark?, notes? }`。
- 指标块字段：累计收益、年化收益、Sharpe、最大回撤、换手率、交易成本；
  每块固定行序与列对齐，标签 `muted`，数值 `foreground`。
- 明确区分 **样本内** / **样本外** 两列或两块，标注区间；`simulated` 时必须有
  `SIMULATED` / `模拟数据` 标记，禁止冒充真实回测。
- 风险呈现：负收益、负 Sharpe、回撤使用 error/warning 语义色；不得用 accent 美化。
  缺失字段显示 `不可用` / `—`，不生成推测值。样本外与样本内差异明显时显示 `Δ` 行。
- 基准指标若存在，与策略分列展示，不混在同一数字中。

### 5.4 EquityCurve

- 数据：`{ strategy: number[], benchmark?: number[], width, height, simulated?: boolean }`。
- 渲染：Unicode Braille（盲文点阵 2×4 子像素）优先；空间不足时使用 Block/Sparkline。
  策略 `accent`，基准 `muted`，可显示 0% 基准线。坐标范围取双方并集，避免截断极值。
- 数据不足（`< 2` 点或无法构成有效序列）显示空状态：
  `样本不足，暂不绘制收益曲线`，不生成虚假曲线。
- 必须显示图例（策略/基准）、起止区间/数值摘要与 `simulated` 标记。
- 流式数据增长时保持固定画布尺寸/高度，避免布局跳动。

### 5.5 ExperimentDiff

- 数据：`{ base: ExperimentRecord, variant: ExperimentRecord }`，字段包含因子配置、
  参数、数据范围、回测指标与结果差异。
- 展示为两列/三列对齐 diff：字段 `muted`，`base`、`variant`、`Δ`；无变化用 `·` 或
  `=`，变化用 accent 标记字段名；变差的风险指标用 warning/error，不用 accent 强调。
- 默认只显示有差异的字段，`Ctrl+O` 或 Enter 展开全部；不输出原始 JSON。

### 5.6 ResearchArtifact

- 数据：`{ id, name, type: 'csv'|'python'|'report'|'json'|'other', path?, size?, summary?, preview? }`。
- 列表行：类型短标签（`CSV`/`PY`/`MD`/`JSON`）muted + 文件名 foreground + 摘要 muted；
  选中行 `›` accent。Inspector 与 Transcript 均复用同一组件。
- 交互：`↑/↓` 选择，`Enter` 打开预览浮层（Markdown 渲染/代码等宽/CSV 表格化摘要/
  JSON 结构摘要）；`@` 在 Composer 中引用。预览只读，不修改源文件；数据能力以现有
  后端产物为准，不虚构不存在的文件。

### 5.7 通用组件

- **Header**：两行 + 细线；窄屏紧凑；避免堆积系统状态。
- **Transcript 消息**：用户标签 `YOU · HH:MM` muted，正文 foreground；Agent 标签
  `αx · role · status` accent/muted，正文支持 Markdown/流式光标。
- **ToolCall**：默认单行摘要 `✓ load_panel  CSI300 · 499 names · 0.8s`；`Ctrl+O`
  全局展开参数/输出（限长、清洗 ANSI/控制字符）；长输出折叠并提示。
- **空/加载/失败/取消/重试**：空状态不伪造内容；运行中显示 `◉` 与稳定耗时；
  失败显示原因与可执行提示；取消保留已完成部分并标注 `⊘ 已取消`；可重试操作明确提示。
- **Composer**：多行输入（最多显示最近 6 行，动态高度）；顶部 1 行规则线（Composer
  聚焦时使用 `accent`，否则 `border`）；输入行使用全宽 `surface` 背景带 + 行首 `❯`
  accent 提示，占位文字使用 `secondary`；`/` 命令面板（最多 5 项，选中项高亮并保持
  在可视窗口内，Tab 补全，↑/↓ 选择）；`@` 产物引用；↑/↓ 历史；运行中提示取消键。
  补全浮层不挤压正文。

## 6. Keyboard Interaction Rules

### 6.1 焦点与浮层优先级

焦点栈：`Overlay > Suggestions > focused pane (Composer / Transcript / Inspector)`。
任何时刻只有一个焦点拥有按键；Esc 关闭最上层浮层/补全，再处理焦点回退；
运行中的取消优先于普通输入编辑。

### 6.2 快捷键

| 按键 | 作用 | 说明 |
| --- | --- | --- |
| `Ctrl+B` | 展开/折叠 Inspector | 宽屏切换侧栏；窄屏切换独立 Inspector 视图 |
| `Ctrl+R` | 研究实验历史 | 打开历史列表 + 真实评估差异对比；刷新使用 `/refresh` |
| `Ctrl+O` | 展开/折叠执行详情 | 工具参数/输出、Agent 详情、diff 全量字段 |
| `Ctrl+C` | 取消当前运行 / 清空草稿 / 连续两次退出 | 运行中取消；空闲有草稿清空；空输入双按退出 |
| `Ctrl+D` | 空输入连续两次退出 | 保留现有行为 |
| `Ctrl+E` | 加载更早轮次 | 长会话窗口，保留现有行为 |
| `Ctrl+T` | 切换研究模式 | `Research` / `Review`；模式在 Header 显示 |
| `Tab` / `Shift+Tab` | 切换焦点（或补全） | 补全列表打开时 Tab 接受补全；否则循环 Composer → Transcript → Inspector |
| `↑` / `↓` | 选择/历史/滚动 | 补全列表选择；Composer 历史；FactorTable 行；Inspector 产物；Transcript 滚动 |
| `Enter` | 发送 / 确认 / 展开 | 运行中不发送；浮层中确认；表格展开当前行 |
| `Shift+Enter` / `Ctrl+J` | 换行 | Composer 多行 |
| `Esc` | 关闭浮层 / 取消运行 / 返回 | 逐级退出，不丢失草稿 |
| `/` | 命令面板 | Composer 开头或空输入触发；`/` 命令列表可过滤 |
| `@` | 产物引用补全 | 列出当前研究产物；插入 `@filename` |
| `?` | 快捷键帮助 | 仅在 Composer 为空或浮层外触发；输入中按 `?` 是普通字符 |
| `q` | 首页退出 | 仅在首页筛选为空时；会话页/Composer 中为普通输入 |

`/` 命令集合（保留兼容 + 新增）：`/run`、`/clear`、`/mode`、`/history`、
`/artifacts`、`/branch`、`/evals`、`/theme`、`/help`、`/quit`；未知命令不发送。
`/permission`、`/fail` 用于原型/测试状态演示。

### 6.3 终端兼容与冲突规避

- 不使用 `Ctrl+Q`/`Ctrl+S`（终端流控）、`Ctrl+Z`（挂起）、`Ctrl+W` 等可能被终端/行
  编辑层截获的组合；`Ctrl+C` 在 Ink 中禁用默认退出（`exitOnCtrlC: false`）并由应用
  状态机接管取消/清空/双按退出。
- `Ctrl+B` 在部分终端/readline 中可被绑定为后退字符，本应用接管为 Inspector 开关；
  在帮助中注明。保留 `Esc`、方向键、Tab、Enter 的常规语义。
- 终端 resize 时实时重新计算布局；从宽屏变为窄屏时自动关闭分栏并保留 Inspector 状态
  以便重新打开；`< 32` 列显示最小尺寸提示，不渲染损坏的界面。
- 流式输出期间：组件 key 稳定、列宽固定、进度/耗时占位固定；不重置滚动、不闪烁；
  Tool/Agent 状态只做原地更新。

## 7. Stage 2 High-Fidelity Prototype

原型入口：`report/tui/src/prototype/PrototypeScreen.tsx`，演示数据与状态推导在
`src/prototype/demoData.ts`，布局/转录/浮层构建在 `src/prototype/builders.ts`。
可复用领域组件位于 `src/components/quant/`（AgentPipeline、FactorTable、
BacktestSummary、EquityCurve、ExperimentDiff、ResearchArtifact），均使用
`ThemeColors` 语义角色并通过纯文本行内核渲染，Stage 3 可直接接入真实 `ShowData`
投影。

**启动**

```bash
npm --prefix report/tui ci
npm --prefix report/tui run build
./tui --prototype
# 或
node report/tui/dist/cli.js --prototype
```

**模拟流程**：初始工作台 → `Enter`（或输入问题后 `Enter`）启动 → 用户消息与
Agent 流式文本 → 多 Agent Pipeline → 工具调用摘要 → FactorTable → BacktestSummary
与 EquityCurve → Artifacts。`/fail` 演示失败中断与原因，运行中 `Ctrl+C` 或 `Esc`
取消并保留已完成部分，`/permission` 演示写入审批，`/clear` 重置。所有屏幕与数据
均标注 `SIMULATED`。

**已捕获的真实终端截图**（tmux TrueColor capture，再栅格化为 PNG）：

- [01-workspace-idle.png](docs/screenshots/01-workspace-idle.png)：初始工作台
- [02-research-flow-wide.png](docs/screenshots/02-research-flow-wide.png)：160×51 完整流程
- [03-running-pipeline.png](docs/screenshots/03-running-pipeline.png)：运行中多 Agent 状态
- [04-experiment-history-diff.png](docs/screenshots/04-experiment-history-diff.png)：`Ctrl+R` 历史与 ExperimentDiff
- [05-artifact-preview.png](docs/screenshots/05-artifact-preview.png)：产物只读预览
- [06-narrow-transcript-80.png](docs/screenshots/06-narrow-transcript-80.png)：80 列窄屏转录与响应式回测/曲线
- [07-narrow-inspector-80.png](docs/screenshots/07-narrow-inspector-80.png)：80 列独立 Inspector 视图
- [08-failure-state.png](docs/screenshots/08-failure-state.png)：失败状态与原因
- [09-real-session-wide.png](docs/screenshots/09-real-session-wide.png)：真实研究会话（SQLite 轮次/工具/配对评估/产物）
- [10-real-history-diff.png](docs/screenshots/10-real-history-diff.png)：真实实验历史与评估差异对比
- [11-real-narrow-inspector.png](docs/screenshots/11-real-narrow-inspector.png)：80 列独立 Inspector
- [12-real-streaming.png](docs/screenshots/12-real-streaming.png)：真实 SSE 流式回复运行状态
- [13-ansi-fallback.png](docs/screenshots/13-ansi-fallback.png)：16 色 ANSI 降级主题
- [14-new-session-quickstart.png](docs/screenshots/14-new-session-quickstart.png)：面向新手的快速开始（内置本地数据自动预填）

Stage 3 已将上述组件/布局接入现有 Python bridge 的真实 `ShowData`、AgentEvent、
工具调用、评估与产物数据（不改动业务真源）；真实会话截图来自通过
`report/tui/test/fixtures/seed_session.py` 走真实 `ResearchSessions`/`evaluate_pair`
生成的数据，可在本地复现。

## 8. Stage 3 — Real Session Integration

真实 `AlphaXTuiApp` 会话页现已使用同一套 Quiet Quant 行内核、Header/Inspector/
Composer/Status 布局与语义 token：

- 转录区投影真实 `ShowData.turns` 与 `controller.live`（Markdown、工具调用摘要、
  `Ctrl+O` 展开参数/输出、上下文压缩记录、失败/取消原因）。
- `RESEARCH RESULTS` 展示真实配对评估（`evaluations` / `result.json`）：1d/5d
  control/variant/delta 的 Rank IC、ICIR、Turnover 与 paired rows/sessions；
  缺失样本显示原因，不可用评估不会生成推测数值。
- Inspector 展示真实 Agent 状态、scope（窗口/特征/数据版本）、评估列表、来自
  `model_finished.usage` 的 token 统计、已完成评估产物列表与运行信息；窄屏仍为
  独立视图（`Ctrl+B`）。
- `Ctrl+R` 打开真实实验历史，对比两个已完成评估的真实诊断指标（无虚构年化/
  Sharpe/回撤/净值）；产物详情与 `@result-*.json` 引用均来自真实评估产物。
- 当前研究会话后端仅提供训练期配对诊断，不提供样本外回测或净值曲线；界面明确
  显示“非样本外回测 / 无年化收益 / 最大回撤 / 净值曲线数据”，不伪造曲线或指标。
- 交互：`Tab` 切换 Composer → Transcript → Inspector；Transcript 聚焦时
  `↑/↓/PgUp/PgDn` 滚动且流式输出不会强制拉回底部（有 `↓ 下方还有 N 行` 提示）；
  `/` 命令面板、`@` 产物补全、输入历史、`/refresh`、`/history`、`/artifacts`、
  `/cancel` 等可用；真实终端 PTY 测试覆盖后端桥接、运行、历史浮层与退出清理。


## 9. Stage 4 Visual Refinement Summary

**新手快速开始（可发现性）**：新建会话默认进入 Quick Start，自动检测仓库内置
S&P 500 面板/交易日历并预填研究区间与模型；`Enter` 一次创建真实会话，`a` 才进入
高级设置，内置数据缺失时给出明确原因并自动引导到高级设置。空会话首页 `Enter`
也可直接打开快速开始。

针对真实终端截图做了三轮审计与迭代：

1. **第一轮**：修复 36 行终端下帮助浮层被裁剪（改为分页可滚动帮助）；修复 40/60
   列窄屏的结果标题、诊断说明、样本行、Composer 提示与占位符硬折断；详情中的超长
   `result.json` 路径改为中间省略；新建会话表单改为紧凑单行并适配窄屏。
2. **第二轮**：Home 会话列表时间戳改为 `YYYY-MM-DD HH:mm`，状态栏固定底部；新建
   会话头部统一品牌头；窄屏评估标题自适应；80×24 终端下独立 Inspector 进入紧凑
   模式并保持底部返回提示可见；分支/主题窄屏提示精简。
3. **第三轮**：用本地 SSE 假模型实际驱动 TUI 发送/流式/取消/错误路径并截图审计；
   修复命令面板选中项超过 5 行时滚出可视区域的缺陷；验证帮助浮层 PgUp/PgDn 滚动、
   ANSI 16 色降级配色和流式输出布局稳定性；补充自动化回归测试。


## 10. Stage 4 Visual Refinement v2（用户评审后）

针对用户反馈的 6.5/10 视觉评分与具体问题，进行第二轮视觉体系升级：

1. **文字层级**：新增 `strong` / `heading` / `secondary` 派生 token；关键数值、标题、
   表头与提示建立明显对比；`muted` 收敛为真正的 tertiary 信息。
2. **Welcome 启动页**：新增 `WelcomeScreen`——`◈ AlphaX` 品牌标识 + 定位语 + 三项可
   交互研究任务（Discover new alpha factors / Evaluate factor robustness /
   Compare historical experiments）；支持键盘选择、直接输入研究问题启动真实会话，
   `Ctrl+N` 打开快速开始（自动检测内置 S&P 500 数据），`a` 才进入高级设置。
   Welcome 是独立的稳定启动页状态，不随后台会话列表加载而消失；已有会话按 `Tab`
   进入会话列表，列表内 `Esc`/`Tab` 返回 Welcome。
3. **Inspector**：`padSurfacePanel` 为每一行每个 span 统一铺满 `surface` 背景，
   消除“跟随文字长短的破碎色块”；标题右对齐 `Ctrl+B`；合并 Prototype 的
   Plan/Experiment 为 `PROGRESS`（统一 10 格进度条 + Stage）；默认减少重复信息，
   Context 仅在存在压缩时显示 compactions；窄屏独立视图保持统一背景与返回提示。
4. **Composer**：重做输入区域为聚焦感更强的 surface 输入带 + accent 规则线，
   占位文字与提示层级明确；多行输入动态高度；命令面板选中项始终在可视窗口内。
5. **Research Result 报告化**：Prototype `BacktestSummary` 改为 `◇ RESEARCH RESULT`
   报告块（OOS 年化/Sharpe/最大回撤三项大字指标 + 中文风险提示 + In/Out-of-sample
   明细表 + 渐进披露）；真实配对诊断增加 `1d/5d Δ Rank IC`、Paired rows 关键指标
   tiles 与结构化明细；`EquityCurve` 增加百分比坐标轴、图例收益、X 轴区间与统一
   10 格图例；`ExperimentDiff` / History diff 字段与表头统一英文结构标签、中文仅
   保留正文解释与风险说明；数字严格列对齐。
6. **品牌**：统一 `◈ AlphaX` 字标、`α` Agent 标识、`◇` 结果标识；不复制任何外部
   产品资产。
7. **流式与输入**：Markdown 流式换行改为词感知（英文单词不再从中间断开）；实时
   流式测试、帮助滚动、窄屏 80×24、ANSI 16 色降级均通过真实终端截图验证。

**最终截图（v2）**：

- [final/01-welcome.png](docs/screenshots/final/01-welcome.png)：Welcome 启动页
- [final/02-quick-start.png](docs/screenshots/final/02-quick-start.png)：快速开始
- [final/03-real-session-wide.png](docs/screenshots/final/03-real-session-wide.png)：真实研究会话报告
- [final/04-real-history-diff.png](docs/screenshots/final/04-real-history-diff.png)：真实实验历史/差异
- [final/05-real-narrow-inspector.png](docs/screenshots/final/05-real-narrow-inspector.png)：80 列独立 Inspector
- [final/06-prototype-complete.png](docs/screenshots/final/06-prototype-complete.png)：Prototype 完整研究结果报告
- [final/07-prototype-running.png](docs/screenshots/final/07-prototype-running.png)：Prototype 运行中
- [final/08-prototype-history.png](docs/screenshots/final/08-prototype-history.png)：Experiment History / Diff
- [final/09-welcome-narrow-80x24.png](docs/screenshots/final/09-welcome-narrow-80x24.png)：80×24 Welcome
- [final/10-prototype-ansi.png](docs/screenshots/final/10-prototype-ansi.png)：16 色 ANSI 降级
- [final/11-real-streaming.png](docs/screenshots/final/11-real-streaming.png)：真实 SSE 流式状态

修改前截图保留在 `docs/screenshots/`（01–14），用于前后对比。
