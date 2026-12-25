# AlphaX 研究会话 TUI 设计计划

旧版 Python + Textual 设计已被 TypeScript 重构取代，当前设计与实现计划见：

- 设计文档：[TUI TypeScript 重构设计](../superpowers/specs/2026-12-25-tui-typescript-design.md)
- 实现计划：[TUI TypeScript 重构计划](../superpowers/plans/2026-12-25-tui-typescript.md)

当前实现位于 `report/tui/`（TypeScript + React + Ink），Python 侧通过 `quant-method/alphacrafter/alphax/tui_bridge.py` 的 JSON Lines 桥接进程复用研究会话、模型调用、配对评估与存储规则。入口为 `./tui` 或：

```bash
python quant-method/alphacrafter/run_research_session.py --store ./research-local tui
```

安装、构建、快捷键、slash 命令、主题与常见错误见 [`quant-method/alphacrafter/README.md`](../../quant-method/alphacrafter/README.md#研究会话终端界面tui可选)。
