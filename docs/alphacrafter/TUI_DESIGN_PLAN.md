# AlphaX 研究会话 TUI 设计计划

对应 issue：[为研究会话增加终端交互界面（TUI）](https://github.com/Aureliohehe/AlphaX/issues/13)
设计参考：[dsh-TUI](https://github.com/ccch1mneyyy/dsh-TUI)（本机源码 `/root/infra/dsh-TUI`，MIT License，Copyright (c) 2026 chimney (ccch1mneyyy)）

## 目标与边界

在终端中提供与 Web 工作台核心流程等价的交互式研究会话：浏览/创建/打开会话、切换分支、发送研究问题、实时查看流式回复和工具调用、取消运行、查看并运行配对评估，以及查看历史终态；无模型密钥时仍可浏览和检查已有会话。

首版只绑定本地存储和现有 CLI 规则：

- 直接复用 `ResearchSessions`、`run_agent` 和现有模型适配器，不经过 Web 服务，也不新增会话真相来源。
- 与 CLI/Web 交替打开同一 `--store` 时共享同一 SQLite、分支、评估和产物；TUI 只额外保存界面偏好。
- 复用现有修正后的行为：评估产物缺失显示为不可用（#1）、远程端点 HTTPS/回环 HTTP 规则（#3）、存储所有者权限（#5）、轮次截止时间与取消覆盖完整模型请求（#6）。
- 不纳入首版：Miner/回测/任务执行等 Web 全站页面、多后端 Agent、插件市场、图片/Sixel/Kitty 渲染、多用户服务端访问控制、自定义模型供应商管理。它们保持由现有 CLI/Web 承担。

## 前置修复与合入顺序

TUI 不复制下列修复，只复用它们合入后的既有约束。实现阶段（#14–#19）可以先在 `main` 上并行推进纯界面与控制器，最终验收（#18）前按以下顺序合入并复核：

1. #1 评估产物缺失显示为不可用（已合入 `main`，PR #7）与 #2 CLI `list` 子命令（已合入 `main`，PR #8）。
2. #5 研究会话存储默认仅所有者可访问（PR #10）：先确保 TUI 创建的会话目录与 CLI 使用相同的权限规则。
3. #3 远程模型端点 HTTPS / 回环 HTTP 规则（PR #9）：TUI 复用同一端点校验与错误文案。
4. #6 轮次截止时间和取消覆盖完整模型请求（PR #11）：TUI 的取消按钮与退出清理依赖该生命周期保证阻塞请求及时结束。

在上述修复合入前，TUI 阶段 PR 采用堆叠分支（每个阶段基于上一阶段），合入顺序为 #14 → #15 → #19 → #16 → #17 → #18，最后在 #13 汇总验收记录。

首版入口沿用 issue 提案：

```bash
python quant-method/alphacrafter/run_research_session.py --store ./research-local tui
```

可追加 `--session <id>`、`--branch <id>`、`--theme <name>` 便于脚本打开指定位置。

## 从 dsh-TUI 学习的模式

| 模式 | dsh-TUI 中的做法 | AlphaX TUI 的采用方式 |
| --- | --- | --- |
| 会话记录是真源 | `AgentSession` 与共享投影器负责事件投影，组件不持有会话真相；历史回放与 live 使用同一事件语义（`src/agent/session.ts`、`src/channel/projection.ts`） | TUI 只消费 `ResearchSessions.show()` 与 `send(on_event=...)` 事件；本地状态仅用于草稿、焦点、展开项和临时流式缓冲，刷新后从存储重建 |
| 语义化主题 token | `src/theme.ts` 定义 `accent`、`text`、`subtle`、`success`、`error`、工具卡面等语义角色；`ThemeProvider` 读取显式偏好/环境变量/持久化选择，并用 OSC 11 探测终端背景，超时回落深色 | 定义 AlphaX 语义主题（day/night/ansi），从现有 Web CSS 变量映射角色，不把颜色写死在组件里；支持 `auto` 背景探测、`NO_COLOR` 和 16 色回退 |
| 响应式分栏几何 | `src/components/sidePanel/dimensions.ts` 用纯函数按最小列宽决定是否分栏、裁剪比例与缩放，不写散落阈值 | 把聊天列/侧栏几何做成纯函数并可单测；宽屏分栏显示评估/会话信息，窄屏改为单列加浮层，极小终端给出可读降级 |
| 键盘优先与分级退出 | `src/screens/Chat.tsx` 统一编排 overlay 优先级、全局键、输入键和 slash 命令；`docs/interaction.md` 定义 `Enter`/`Ctrl+Enter`/`Ctrl+C`/`Esc` 的分层语义 | 使用一个显式输入模式状态机：浮层 > 选择器/表单 > 输入框 > 全局快捷键；`Esc` 逐层关闭，`Ctrl+C` 运行中先取消、空闲先清输入再确认退出 |
| 克制的信息层次 | 思考/工具卡折叠，详情可展开；状态栏只显示当前工作状态和关键指标；帮助面板集中列键位与命令 | 转录区默认只展示问题、回复、折叠工具卡和评估卡；原始工具参数/输出、上下文压缩详情按需展开；底部状态栏只显示运行态、分支、模型调用/工具计数和关键提示 |
| 可测试的交互内核 | 布局/投影/键盘路径与终端 I/O 分离，边界和快捷键有独立测试 | `TuiController`、视图模型、布局和主题不依赖真实 TTY；用受控本地模型替身、临时存储和模拟按键/尺寸驱动测试 |

## 技术选型与复用边界

### 渲染栈

| 方案 | 结论 | 原因 |
| --- | --- | --- |
| 直接运行/嵌入 dsh-TUI | 不采用 | dsh-TUI 是 Node/TS + React 19 + 定制 Ink/Yoga 渲染器与 Cordis 插件体系，源码体量大、依赖 Node 24，并绑定 DSH/Claude/Codex/ACP 会话协议与 JSONL 数据源；AlphaX 是 Python + SQLite 研究会话，直接接入需要额外的 ACP/桥接层与会话镜像，收益低 |
| 纯标准库 curses/ANSI | 不作为首版主线 | 零新增依赖，但 resize、Unicode 宽度、滚动、鼠标、异步刷新和跨终端清理都要自建；dsh-TUI 为同样问题维护了庞大的终端层，不适合首版重复投入 |
| Python `textual` 可选依赖 | **采用** | 提供异步事件循环、布局与滚动容器、输入控件、resize、鼠标/粘贴、主题变量和无头测试夹具；AlphaX 核心环境不强制安装，保持现有核心依赖精简 |

实现上以 Python `textual` 作为终端引擎，新增可选 extra，例如 `pip install -e '.[tui]'`，并在 `requirements/tui.in` / `requirements/tui.lock` 固定已验证版本。`run_research_session.py ... tui` 在缺少可选依赖时退出并给出安装提示，不让核心 CLI/测试因 TUI 依赖不可用。CI 增加可选 TUI 测试任务，核心 `make test-alphacrafter` 仍可在无 Textual 环境运行。

### 可复用的 dsh-TUI 代码

不引入 dsh-TUI 的 Node 运行时；仅选择性移植体积小、边界清楚且经 MIT 许可的纯逻辑，并在源文件头/文档保留版权与许可声明：

- `src/components/sidePanel/dimensions.ts` 的最小列宽/比例/缩放几何模型（Python 等价实现与边界测试）。
- `src/theme.ts` 的语义角色划分与 `auto` 背景选择规则；具体色值以 AlphaX Web 主题变量为准，避免直接复制品牌视觉资产。
- `docs/interaction.md` 中的按键分层、退出梯级、窄屏降级与真实终端验证清单，作为交互规格参考而非整页照搬。

其余组件（React/Ink 组件、Cordis 服务、后端适配器）只学习结构，不复制到 AlphaX。

## 架构

```mermaid
flowchart LR
    T["run_research_session.py tui"] --> A["Textual App\n屏幕 / 浮层 / 主题"]
    A --> C["TuiController\n动作与状态机"]
    C --> V["视图投影\n会话 / 转录 / 评估 / 布局"]
    V --> A
    C -->|"后台线程: send / evaluate"| S["ResearchSessions"]
    S --> DB["SQLite + 本地产物"]
    S --> R["run_agent / 模型适配器"]
    C --> P["界面偏好\n~/.config/alphax/tui.json"]
```

建议目录：

| 路径 | 职责 |
| --- | --- |
| `quant-method/alphacrafter/alphax/tui/controller.py` | 无终端依赖的动作与状态模型：会话列表/打开/新建、分支、发送/取消、评估启动/刷新、错误与状态转换 |
| `quant-method/alphacrafter/alphax/tui/view.py` | 从 `show()`、事件和评估摘要投影为渲染友好的转录块、工具卡、状态行和提示 |
| `quant-method/alphacrafter/alphax/tui/layout.py` | 纯函数几何：列宽、侧栏可否展开、缩放、窄屏/极窄屏降级 |
| `quant-method/alphacrafter/alphax/tui/theme.py` | 语义色板、day/night/ansi、auto 检测与 `NO_COLOR` 降级 |
| `quant-method/alphacrafter/alphax/tui/prefs.py` | 读取/保存主题、键位覆盖（如首版允许）和最近使用会话；损坏时回退默认值，不保存密钥 |
| `quant-method/alphacrafter/alphax/tui/app.py` | Textual 屏幕与组件接线，只做 I/O、绘制和把按键/事件转给 controller |
| `quant-method/alphacrafter/run_research_session.py` | 增加 `tui` 子命令、参数解析与可选依赖错误提示 |

### 线程与并发模型

- `ResearchSessions.send()` 与 `evaluate()` 在执行线程中调用；`on_event` 只把结构化事件放入线程安全队列，由 Textual 定时/回调在 UI 线程消费，避免在网络回调中直接刷新组件。
- `send()` 传入 `is_cancelled=停止事件.is_set`，控制器在用户取消时置位事件；依赖 #6 的完整请求生命周期保证阻塞中的连接/响应头/流读取也会结束。评估运行在后台线程中调用 `evaluate()` 并轮询/刷新数据库摘要。
- 每个会话同一时刻最多一个活动轮次；切换会话或分支时若仍有运行，先提示并保持后台状态可见，不静默丢失。外部 CLI/Web 占用锁时把 `RunLockBusy` 转为明确提示，并在重新打开/刷新时调用现有恢复逻辑。
- 退出时取消活动中请求、等待有限时间让 worker 结束；未收敛的轮次由现有 `recover_turns` 在下次读取时标记 `interrupted`。界面异常不吞掉终态记录。

## 界面与交互

### 屏幕结构

1. **会话首页**
   - 顶部显示 `α AlphaX`、当前 `--store` 简略路径和模型/端点状态；不展示密钥。
   - 主区按创建时间从新到旧列出会话：股票池、信息截止日、创建时间、最近状态摘要（可取每个会话摘要中的轮次/评估计数），输入即筛选。
   - 操作：`Enter` 打开、`n` 新建、`?` 帮助、`q` 退出；空存储显示新建引导，列表读取不要求模型密钥。
   - 新建会话表单复用 CLI 的有效范围字段（市场、股票池标识、训练起止、信息截止日），提交前校验日期顺序和输入文件路径；路径解析沿用 `prepare_scope`，失败显示服务返回的具体错误。

2. **研究会话页**
   - 顶栏：`universe`、分支选择器（主分支/命名分支）、`as_of`、模型名和会话 ID；窄屏省略次要信息，保留分支和截止日。
   - 转录区：按轮次显示用户问题、助手最终回复或失败状态、折叠的工具调用卡、上下文压缩记录；运行中在对应位置显示流式草稿与 spinner/状态文案。未知状态（如 `unavailable` 评估）明确显示原因，不隐藏会话其他内容。
   - 评估：宽屏侧栏列出配对评估卡，显示状态、对照/变体表达式、1 日/5 日指标摘要和原因；支持启动、重试、查看详情；缺失产物显示“结果不可用”。窄屏用 `Ctrl+B` 打开/关闭全屏浮层面板。评估卡不阻塞转录流式更新。
   - 输入区：多行输入，`Enter` 发送，`Shift+Enter`/`Ctrl+J` 换行；运行中显示“正在取消/等待结束”，不把新输入误发给上一轮。模型密钥缺失、端点无效、存储权限错误等直接显示原始可操作原因。
   - 底部状态行：左/中显示运行状态、模型调用与工具调用计数、上下文压缩提示；右侧显示当前分支和 `?` 帮助/取消提示。只在关键状态变化时重绘，流式文本批量合并以减少闪烁。

3. **浮层/面板**
   - 分支选择与创建（从已完成轮次创建命名分支）、帮助（快捷键与 slash 命令）、主题选择、新会话表单、评估详情/结果摘要。
   - 输入焦点始终可见；浮层打开时独占按键并按 `Esc` 逐层关闭。

### 键位与命令

沿用 dsh-TUI 的“空闲/运行/浮层”分层思路，首版不做 steer/follow-up 并发队列：

| 场景 | 按键/命令 | 行为 |
| --- | --- | --- |
| 通用 | `?` | 打开帮助；`Esc` 关闭 |
| 通用 | `/sessions`、`/new`、`/branch`、`/evals`、`/theme`、`/help`、`/quit` | 等价快捷入口；未知命令作为普通输入文本发送（与 dsh-TUI 一致，避免吞掉以 `/` 开头的研究问题） |
| 首页 | `↑/↓`、`Enter`、`n`、直接打字 | 选择/打开/新建/筛选 |
| 输入框 | `Enter` | 空闲时发送当前消息 |
| 输入框 | `Shift+Enter`/`Ctrl+J`、`Backspace`、`Home/End`、方向键 | 换行与基本编辑；粘贴保留多行文本 |
| 运行中 | `Esc` 或 `Ctrl+C` | 请求取消当前轮次；结束前显示等待状态，不立即退出界面 |
| 空闲 | `Ctrl+C` | 有草稿先清空；空输入连续两次确认退出 |
| 空闲 | `Ctrl+D` | 空输入连续两次确认退出 |
| 会话页 | `Tab`/分支快捷键 | 聚焦分支选择器，选后重载该分支历史；不混淆输入框 Tab |
| 会话页 | `Ctrl+B` | 宽屏切换评估侧栏；窄屏打开/关闭评估浮层 |
| 帮助/浮层 | `↑/↓`、`Enter`、`Esc` | 导航/确认/返回，不透传到下层输入 |

`Ctrl+O` 展开/收起当前选中的工具卡/长文本详情；鼠标首版仅对可点击行、按钮和滚轮滚动启用，文本拖选留给终端原生修饰键，不做自定义鼠标选区。

### 响应式与主题

- 复用/移植 dsh-TUI 的纯几何思路：聊天最小列宽与侧栏最小列宽相加再加分隔列才允许分栏；宽屏默认约 68% 聊天宽度。窄于分栏阈值时隐藏侧栏；低于极窄阈值时进一步缩短提示、隐藏次要 meta，极小尺寸显示可读的“终端窗口过小”占位而不是布局溢出。
- 缺省主题 `alpha-night`/`alpha-day` 来自工作台 `:root` 语义变量（paper/surface/line/ink/muted/accent/green/warning/error/console），再提供 16 色 ANSI 回退。支持 `ALPHAX_TUI_THEME`/`--theme` 覆盖、`/theme` 切换并持久化；`auto` 通过 OSC 11 探测背景并在短超时后回落深色，探测不阻塞首屏。`NO_COLOR` 或 `TERM=dumb` 时降级为无颜色提示并明确拒绝交互模式。
- 所有模型/工具/会话文本进入终端前剥离或转义 ANSI 控制序列、OSC 和危险控制字符（保留换行、制表），避免模型输出污染终端标题/剪贴板或破坏屏幕。宽度计算使用东亚宽字符安全的库/方法，不按 `len(str)` 估算。

## 自动测试与验收

| 层级 | 覆盖 | 断言 |
| --- | --- | --- |
| 控制器单测 | 会话列表顺序/筛选、新建校验、打开/刷新、发送流式事件、取消、分支切换、评估启动与缺失产物 | 用临时存储和受控本地模型替身；验证状态转换、终态、错误文案、下一轮可继续、历史可读 |
| 布局/主题单测 | 分栏边界宽度、缩放比例、窄屏降级、auto 回落、ANSI/NO_COLOR、恶意 ANSI 清洗 | 纯函数边界表；固定宽度下不溢出；控制序列不进入渲染文本 |
| 无头 UI 测试 | Textual 测试夹具模拟按键、粘贴、resize、浮层优先级、焦点与滚动 | 80/120/40 列下关键内容可见；`Esc` 分层；`Ctrl+C` 取消不退出；退出后无悬挂任务 |
| PTY 冒烟 | 真实伪终端启动/退出、取消、异常路径和终端状态恢复 | 备用屏、光标、raw 模式和信号处理被还原；stdout 不泄漏密钥；不因取消/超时留下残留线程或锁 |
| 与 CLI/Web 互通 | TUI 新建/续写后在 CLI `show` 读取；CLI 创建的会话在 TUI 打开并继续 | 同一 SQLite 与分支/evaluation ID 完全一致；Web 认证不成为 TUI 绕过路径（TUI 直接按本机存储权限访问） |

实现顺序：

1. **骨架与依赖**：锁定 `tui` 可选依赖与测试环境，定义 `TuiController` 状态/事件接口与纯布局、主题骨架，先写控制器单测。
2. **会话主路径**：首页、会话页、本地模型替身流式回复、取消与下一轮、错误显示、无密钥浏览；打通 PTY 清理测试。
3. **分支、评估与侧栏**：分支切换/创建、评估状态/操作、缺失产物不可用展示、宽窄屏切换和浮层。
4. **打磨与文档**：帮助/主题/偏好、ANSI 清洗、长会话折叠与性能、真实终端/中文/窄屏验证，补充 README 入口与快捷键说明，并回写 issue #13 验收记录。

首版以“能用现有存储稳定完成一轮研究会话并继续下一轮”为完成线；键位自定义、外部编辑器、异步 follow-up 队列、鼠标文本选区和主题插件根据真实使用反馈再排期。

## 实现与验收

阶段 0–5 已在 `quant-method/alphacrafter/alphax/tui/` 落地（`cli.py`、`app.py`、`controller.py`、`view.py`、`layout.py`、`theme.py`、`prefs.py`），入口为 `run_research_session.py ... tui`。实现覆盖会话首页、新建/筛选/打开、转录与流式取消、分支、配对评估侧栏/浮层、帮助/主题/偏好、长会话尾部窗口与工具详情折叠、外部锁与中断轮次恢复、终端清理；无头测试与 PTY 冒烟测试通过 `make test-tui PYTHON=python` 运行，核心测试 `make test-alphacrafter` 仍不依赖 Textual。第三方 MIT 署名与许可全文见 [`TUI_THIRD_PARTY_NOTICES.md`](TUI_THIRD_PARTY_NOTICES.md)。
