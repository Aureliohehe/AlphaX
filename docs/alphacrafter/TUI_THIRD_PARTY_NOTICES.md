# AlphaX TUI 第三方许可声明

AlphaX 研究会话终端界面包含参考并移植自 [dsh-TUI](https://github.com/ccch1mneyyy/dsh-TUI) 的小型设计模式和纯逻辑实现，未引入其 Node、React 或 Ink 运行时，也未复制其组件代码。对应 AlphaX 源码位于 `quant-method/alphacrafter/alphax/tui/`：

- `layout.py`：分栏最小列宽、比例裁剪、缩放和几何纯函数，改编自 dsh-TUI 的 `src/components/sidePanel/dimensions.ts`。
- `theme.py`：语义颜色角色划分、`auto` 背景选择和 OSC 11 背景响应解析参考 dsh-TUI 的 `src/theme.ts`。日间和夜间配色参考其雾蓝主题。
- `app.py`：会话区、工具卡、输入框和评估侧栏的视觉层级参考 dsh-TUI 的工作区。
- 交互分层、退出梯级和聚焦规则的交互规格参考 dsh-TUI 的 `docs/interaction.md`，实现在 AlphaX `alphax/tui/app.py` 与 `view.py` 中。

## dsh-TUI 许可

MIT License

Copyright (c) 2026, chimney (ccch1mneyyy)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
