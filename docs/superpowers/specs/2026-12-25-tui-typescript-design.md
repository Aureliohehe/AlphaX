# AlphaX TUI TypeScript 重构设计

日期：2026-12-25

## 目标与原因

当前 `./tui` 与 `run_research_session.py ... tui` 使用 Python + Textual 实现终端界面。决定改用 `dsh-TUI` 同类方案：**TypeScript + React + Ink 系终端渲染模式**，Python 只保留研究会话/Agent/评估后端，作为唯一数据与领域逻辑真源。

目的：

- 终端 UI 使用 React 组件、主题 token、纯函数布局和显式按键/浮层状态机，方便复刻 `dsh-TUI` 的交互质量与视觉层次。
- 不再为 Python 核心环境引入 Textual 可选依赖和锁文件；核心研究环境保持轻量。
- 保留现有会话 SQLite、分支、配对评估、模型适配、权限与端点规则，以及 CLI/Web 互通，不在 TypeScript 复制领域逻辑。
- 用可自动测试的 React/Ink 组件和 Python JSONL 桥接层替代现有 Textual 无头/PTY 测试。

## 范围

### 纳入

- 研究会话 TUI 功能对齐：首页列表/筛选/新建会话；会话页转录、流式草稿、工具卡、上下文压缩、状态行、输入发送/换行/取消；分支切换与创建；配对评估侧栏/浮层、启动/重试、缺失产物不可用、详情；帮助/主题/偏好；slash 命令；长会话尾部窗口与加载更早轮次、工具详情展开、外部锁与中断轮次恢复；响应式分栏与窄屏占位；终端清理。
- `./tui --prototype` 的 Agent 执行日志演示工作区改为 TypeScript 实现，保留现有演示数据与按键语义。
- 入口兼容：`./tui` 成为 Node 启动器；`python quant-method/alphacrafter/run_research_session.py --store ... tui [--prototype] [--session] [--branch] [--theme]` 保留为兼容入口，内部转发到 TypeScript CLI。
- 主题/偏好：保留 `alpha-night`、`alpha-day`、`ansi`、`auto`，`ALPHAX_TUI_THEME`、`--theme`，偏好文件 `${XDG_CONFIG_HOME:-~/.config}/alphax/tui.json`；只保存界面偏好，不保存密钥。
- 测试与 CI：新增 Node/TypeScript TUI 测试任务；Python 核心测试不依赖 Node/Textual；保留 Python 桥接层测试与 CLI/TUI/Web 互通验证。

### 非目标

- 不把研究会话 Agent、模型协议、因子 DSL、配对评估（pandas/numpy）、SQLite 持久化或权限逻辑重写为 TypeScript。
- 不引入 Cordis/DeepSeek Harness 插件运行时；只借鉴 `dsh-TUI` 的 React 组织、主题、几何、按键分层与界面模式。
- 不实现 dsh-TUI 的插件生态、多后端 agent、图片/Sixel/Kitty 渲染、MCP 等与当前 AlphaX 研究 TUI 无关的能力。
- 不改变 CLI/Web 的现有语义；TypeScript TUI 仅作为同一存储上的另一个客户端。

### 反目标

- 不在 TypeScript 中直接读写 SQLite 或复制研究评估规则，避免与 CLI/Web 产生两套真相。
- 不让 TUI 成为绕过现有存储权限、端点 HTTPS/回环校验或模型凭据规则的旁路。
- 不在终端日志/错误/偏好文件中泄漏模型凭据。
- 不为重构破坏现有 40/80/120 列、中文宽字符、取消/超时、外部锁和信号退出的行为。

## 选定的方案

采用**方案 A**：TypeScript/React/Ink 前端 + Python 本地桥接进程。

- 渲染层：标准 `ink`（React 19）作为首版终端渲染依赖，不复制 dsh-TUI 的自研 `src/ink/` 和 Yoga 引擎；用组件、主题 token、布局纯函数、浮层状态机复刻其架构模式。后续若出现明确性能/终端协议瓶颈，再评估局部替换渲染层。
- 项目位置：`report/tui/`（与 `report/web/` 并列的独立 npm/TypeScript 包）。
- 包管理：使用 `npm` 和 `package-lock.json`，与现有 `report/web` 保持一致；Node 版本沿用 dsh-TUI 目标范围 `^22.19 || >=24`，CI 使用 Node 24。
- 后端桥接：TS 启动一个 Python 子进程，使用 **JSON Lines over stdio** 双向协议。Python 侧新增薄桥接模块（如 `quant-method/alphacrafter/alphax/tui_bridge.py`），复用 `ResearchSessions`、`run_agent`、评估器与锁；不把现有 Python TUI 作为后端依赖。
- 退出路径：TS 退出/信号时发送 `close`、取消活动轮次/评估、限时等待桥接子进程退出，最后恢复备用屏/光标/raw 模式；桥接子进程检测 stdin EOF 也会自行取消并退出。

未采用方案 B（无常驻进程，逐命令轮询）的原因：流式回复、取消、评估状态与锁事件需要稳定事件通道，常驻 JSONL 桥更简单且可测试。未采用方案 C（全量重写为 TypeScript）的原因：研究会话、因子评估与数据契约复用成本过高，且会破坏 CLI/Web 一致性。

## 架构

```text
report/tui (TypeScript, React 19, Ink)
  cli.tsx            参数/环境/主题/语言选择，启动 bridge，渲染 Ink App，信号与清理
  bridge/client.ts   子进程生命周期、JSONL 请求/响应、事件队列、取消/关闭
  controller/        TUI 状态机：会话列表/打开/新建、发送/取消、分支、评估、恢复
  view/              show() 与 AgentEvent -> 转录块/工具卡/评估卡/状态行；ANSI 清洗
  layout/            分栏几何、缩放、窄屏/极窄占位、CJK 显示宽度
  theme/             alpha-night/day/ansi/auto、OSC 11、NO_COLOR 规则
  prefs.ts           ~/.config/alphax/tui.json 读写与损坏回退
  screens/           Home、Session、Branch、Evaluation、Help、Theme、NewSession
  components/        顶栏、状态栏、转录、工具卡、浮层、输入与 chrome
  prototype/         --prototype 执行日志演示工作区
        │ JSON Lines (stdio)
        ▼
Python bridge (quant-method/alphacrafter/alphax/tui_bridge.py)
  list_sessions / create_session / open_session / refresh
  send (后台线程 + 流式事件) / cancel
  switch_branch / fork_branch
  start_evaluation / retry_evaluation
  close
        │
        ▼
ResearchSessions (SQLite + artifacts + locks) -> run_agent / evaluate_pair
```

### 桥接协议

请求：`{"id":"<monotonic>","method":"send","params":{...}}\n`

成功响应：`{"id":"<...>","ok":true,"result":{...}}\n`

错误响应：`{"id":"<...>","ok":false,"error":{"code":"...","message":"..."}}\n`

异步事件：

```json
{"event":"agent_event","requestId":"...","kind":"text_delta","data":{"text":"..."}}
{"event":"turn_finished","requestId":"...","result":{...}}
{"event":"turn_failed","requestId":"...","error":"..."}
{"event":"evaluation_finished","evaluationId":"...","result":{...}}
{"event":"evaluation_failed","evaluationId":"...","error":"..."}
```

- `send` 立即返回 `requestId`，后续事件异步推送；`cancel` 设置取消事件；`open_session`/`refresh` 处理恢复与外部锁；`close` 取消活动工作并退出。
- 错误统一映射为可操作文案：模型密钥缺失、端点校验失败、存储权限、`RunLockBusy`、未知会话/分支、评估缺失产物。
- Python 侧只向 stdout 写协议 JSON，诊断写 stderr；TS 捕获 stderr 仅用于调试，不写入会话或显示密钥。
- TS 侧维护与 Python bridge 一一对应的动作接口，便于用假 bridge 做无头状态机测试。

### Python 兼容与清理

- 删除 `quant-method/alphacrafter/alphax/tui/` 下 Textual 实现（`app.py`、`prototype.py`、`dsh_chrome.py`、`prototype_style.py` 等）、`textual` 可选依赖、`requirements/tui.in`/`tui.lock` 与对应 Python 无头/PTY 测试；新增桥接模块与桥接测试。
- `run_research_session.py` 的 `tui` 子命令改为转发的薄入口：解析 `--store/--session/--branch/--theme/--prototype`，定位 Node 与 `report/tui`，把参数传给 TS CLI；保留原有帮助文本与缺依赖提示（改为提示 `npm --prefix report/tui ci && npm --prefix report/tui run build`）。
- `./tui` 启动器调用 `report/tui` 构建产物；`ALPHAX_TUI_STORE` 与默认 `research-local` 保持兼容。
- 文档：更新根 README、`quant-method/alphacrafter/README.md`、`requirements/README.md`、TUI 设计/验收记录；保留并更新 `docs/alphacrafter/TUI_THIRD_PARTY_NOTICES.md`（dsh-TUI 设计模式 + React/Ink 许可说明）。

## 界面与交互对齐

- 使用 React 组件 + Ink 的渲染/输入模型；纯函数 `layout` 保留 64/28/1、默认比例 0.68、缩放 0.20、分栏阈值 93、极窄阈值 32 的几何规则与单元格宽度计算。
- 首页、会话页、状态行、浮层优先级与现有快捷键/slash 命令保持一致：`Enter` 发送、`Shift+Enter`/`Ctrl+J` 换行、运行中 `Esc`/`Ctrl+C` 取消、空闲 `Ctrl+C`/`Ctrl+D` 二次确认退出、`Tab` 分支、`Ctrl+B` 评估、`Ctrl+E` 更早轮次、`Ctrl+O` 工具详情、`Ctrl+R` 刷新恢复、`?` 帮助；`/sessions`、`/new`、`/branch`、`/evals`、`/theme`、`/help`、`/quit` 与未知命令按普通消息发送。
- 长会话默认只渲染尾部窗口（默认 20 轮，可配置），流式事件按帧/批次合并；清洗模型/工具/会话文本中的 ANSI/OSC/C0/C1 控制字符，保持换行和制表符。
- 主题与偏好：保留语义色角色（paper/surface/line/ink/muted/subtle/accent/success/warning/error/info/tool 等）；`auto` 通过 OSC 11 短超时探测，失败回落夜间；`NO_COLOR`/`TERM=dumb` 的现有拒绝规则与提示文案保持一致（由 TS CLI 在启动 bridge 前检查）。
- `--prototype` 执行日志演示：在 TS 中复刻现有 dsh-chrome 工作区视觉与 `Ctrl+B`/`F6`/`/run`/`/fail` 演示，不再依赖 Python Textual。

## 测试与 CI

- Node 单元测试（`node --test` + `tsx` 或编译后运行）：bridge protocol/client、controller 状态机（假 bridge）、view 投影/ANSI 清洗、layout 几何/CJK、theme/OSC11、prefs 损坏回退。
- Ink 无头交互测试（`ink-testing-library` 或等价流捕获）：首页/新建、流式、取消、错误、分支、评估、浮层优先级、slash/帮助/主题、40/80/120 列和极窄占位、长会话尾窗、工具折叠。
- Python 桥接测试：JSON Lines 请求/响应、`send` 流式事件、取消/超时/错误、分支/评估、外部锁、stdin EOF 清理、不泄漏密钥；在核心 Python 环境运行。
- PTY 冒烟：以真实伪终端启动 `./tui`，验证备用屏/光标/raw 模式恢复、取消、SIGTERM、tmux/SSH/窄终端环境；测试脚本使用 Node 或系统 `script`，不依赖 Python Textual。
- CLI/TUI 互通：TS TUI 创建/续写后在 CLI `list/show` 可读，CLI 创建会话可在 TS TUI 打开并续写；同一 SQLite/分支/评估 ID。
- CI：新增 `tui` Node 任务（Node 24，`npm ci`、`npm run typecheck`、`npm run build`、`npm test`）；核心 Python 任务不安装 Node/Textual 依赖；`make test-tui` 调用 TS 测试与桥接测试。

## 迁移阶段

1. **桥接与 TS 内核**：新增 Python JSONL bridge 与协议测试；初始化 `report/tui`（tsconfig/package/CI），实现 bridge client、controller、view/layout/theme/prefs 纯函数与单测。
2. **研究会话 Ink UI**：实现首页、会话页、流式/取消、新建、分支、评估侧栏/浮层、帮助/主题、slash、响应式与长会话；无头交互测试通过。
3. **入口与原型切换**：TS CLI 接通 `./tui` 与 Python `tui` 转发；迁移 `--prototype` 演示；PTY 冒烟通过。
4. **删除旧栈与文档验收**：移除 Python Textual 代码/依赖/测试与锁文件，更新 CI/Makefile/README/第三方声明；全量 Python 核心、TS TUI、PTY、CLI/Web 互通检查通过。

## 风险与约束

- Python bridge 的 stdout 必须严格 JSONL，任何库的 print 日志都会破坏协议；所有诊断写 stderr，桥接层禁止 `print` 到 stdout（除协议写出函数）。
- TS 与 Python 的会话状态时机：TS 以 bridge 返回的 `show()` 快照为真源；流式草稿只在本地临时显示，终态后刷新快照。
- 迁移期两套 TUI 并存可能产生文档/测试冲突；按阶段切换入口并在最终阶段删除旧实现。
- Node/Ink 依赖需锁定版本并纳入许可声明；CI 不依赖本机已有 Node 缓存。
- 必须保持与现有 Python CLI/Web 存储权限、HTTPS 端点、取消/锁行为一致；桥接层不得绕过 `ResearchSessions`。
