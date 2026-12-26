"""Interactive execution-log prototype backed by a simulated Agent."""

from __future__ import annotations

from dataclasses import dataclass, replace
from itertools import zip_longest
import json
from pathlib import Path
import re
import subprocess

from rich.console import Console
from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Button, Markdown, Static, TextArea

from . import dsh_chrome, layout, prototype_style, view


COMMANDS = {
    "/run": "演示工具执行和流式回复",
    "/permission": "演示一次写入审批",
    "/fail": "演示工具失败",
    "/disconnect": "切换模拟连接",
    "/help": "打开键盘帮助",
    "/quit": "退出原型",
}
STATES = {
    "idle": ("○ 空闲", "muted"),
    "queued": ("· 排队", "muted"),
    "planning": ("◐ 规划中", "running"),
    "running": ("◐ 执行中", "running"),
    "streaming": ("◐ 回复中", "running"),
    "waiting": ("· 等待", "muted"),
    "approval": ("! 等待授权", "warning"),
    "cancelling": ("◐ 正在取消", "running"),
    "cancelled": ("— 已取消", "muted"),
    "done": ("✓ 已完成", "success"),
    "failed": ("× 失败", "error"),
    "disconnected": ("× 已断开", "error"),
}

DIFF = """@@ -16,3 +16,4 @@ retry_delay
+    cap = policy.max_delay
     base = policy.base_delay
-    delay = base << attempt
+    delay = min(cap, base << attempt)
     return delay"""
CONTEXT_WINDOW = 64_000
CONTEXT_PARTS = (
    ("系统", "bar-system", 5_800),
    ("用户", "bar-prompt", 4_200),
    ("回复", "bar-assistant", 5_100),
    ("推理", "bar-thinking", 1_700),
    ("工具", "bar-tools", 4_200),
)
CONTEXT_USED = sum(tokens for _, _, tokens in CONTEXT_PARTS)
PANEL_TITLES = ("工作区", "文件", "上下文")
PANEL_ICONS = ("≡", "#", "◉")
TOOL_OUTPUT = "\n".join(
    f"tests/test_retry.py::{case}  PASSED"
    for case in ("test_zero_retries", "test_jitter_bounds", "test_backoff_cap", "test_retry_reset")
)
LONG_OUTPUT = TOOL_OUTPUT + "\n" + "\n".join(
    f"tests/test_backoff_matrix.py::case_{index:02}  PASSED" for index in range(1, 65)
) + "\n68 passed in 0.42s"
REPLY = "**验证通过**。重试间隔由 `max_delay` 限制，68 项测试通过。"
STREAM_TEXT = "验证通过。重试间隔由 max_delay 限制，68 项测试通过。"
HELP = """F6 / Shift+F6    在输入区、执行日志和工作区之间切换
Ctrl+B           切换工作区侧栏
← / →            侧栏聚焦时调整宽屏栏宽
Shift+← / →      切换侧栏标签
↑ / ↓            日志聚焦时选择事件
Space / Enter    折叠工具输出 / 打开完整输出
PageUp / End     浏览日志 / 跟随最新输出
Shift+Enter      换行（也可使用 Ctrl+J）
/                命令补全（Esc 关闭、Enter 确认）
@                工作区文件引用
Ctrl+C           取消当前模拟执行
F8               查看待审批操作
F10              退出原型

/run、/permission、/fail 和 /disconnect 可演示不同状态。
原型只模拟执行。文件列表来自当前 Git 工作区。"""


def _git(workspace: Path, *args: str) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(workspace), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _paired(left: Text, right: Text, width: int) -> Text:
    gap = width - right.cell_len
    if gap < 4:
        right.truncate(width, overflow="ellipsis")
        return right
    left.truncate(gap - 2, overflow="ellipsis")
    left.append(" " * (gap - left.cell_len))
    left.append_text(right)
    return left


@dataclass
class Entry:
    kind: str
    label: str
    status: str = ""
    meta: str = ""
    output: str = ""
    expanded: bool = False


INITIAL_LOG = (
    Entry("user", "修复重试间隔的上限，并用回归测试验证边界条件。"),
    Entry("reply", "`retry_delay` 的指数退避未设上限。先检查策略配置，再验证边界。"),
    Entry("tool", "read_file  src/retry.py", "done", "120 ms", "retry_delay(attempt, policy)"),
    Entry("diff", "diff  src/retry.py", "done", "+2 −1", DIFF, True),
    Entry("tool", "shell  pytest -q tests/test_retry.py", "done", "420 ms", LONG_OUTPUT, True),
    Entry("reply", REPLY),
)


class EventRow(Vertical):
    def __init__(self, entry: Entry):
        classes = {"user": "user major", "reply": "major", "stream": "major"}.get(entry.kind)
        super().__init__(classes=classes or "tool-row")
        self.entry = entry
        self._head_width = 0

    def compose(self) -> ComposeResult:
        yield Static(classes="event-head", markup=False)
        yield Static(classes="event-output", markup=False)
        if self.entry.kind in ("reply", "stream"):
            yield Markdown(
                self.entry.label if self.entry.kind == "reply" else None,
                classes="event-markdown", open_links=False,
            )

    def on_mount(self) -> None:
        if self.entry.kind == "stream":
            self.query_one(Markdown).display = False
        self.refresh_entry()

    def refresh_entry(self) -> None:
        self._paint_head()
        entry = self.entry
        output = self.query_one(".event-output", Static)
        output.display = entry.expanded and bool(entry.output)
        self.set_class(output.display and entry.kind in ("tool", "diff"), "expanded-tool")
        if output.display:
            if entry.kind == "stream":
                output.update(Text(entry.output, style=self.app.ink("text")))
            else:
                output.update(self.app.output_text(entry, preview=True, width=max(1, self.size.width - 4)))

    def on_resize(self, event: events.Resize) -> None:
        if self.is_mounted and event.size.width != self._head_width:
            self.refresh_entry()

    def _paint_head(self) -> None:
        app = self.app
        entry = self.entry
        self._head_width = self.size.width
        head = Text(no_wrap=entry.kind not in ("user", "reply", "stream"), overflow="ellipsis")
        if entry.kind == "user":
            head.append("›  ", app.ink("user", bold=True))
            head.append(view.sanitize_terminal_text(entry.label), app.ink("user"))
        elif entry.kind in ("reply", "stream"):
            head.append("●  Agent", app.ink("accent", bold=True))
            if entry.status:
                label, role = STATES[entry.status]
                head.append("   " + label, app.ink(role))
        else:
            label, role = STATES[entry.status]
            marker = "▾" if entry.expanded else "▸"
            if entry.status == "done":
                role = {"diff": "tool-edit", "tool": "tool-read"}.get(entry.kind, role)
                if entry.label.startswith("shell "):
                    role = "tool-exec"
                head.append(f"{marker} ", app.ink("muted"))
                verb, _, target = entry.label.partition("  ")
                head.append(verb, app.ink(role, bold=True))
                head.append(f"  {target}", app.ink("text"))
            else:
                head.append(f"{marker} {label}   ", app.ink(role))
                head.append(entry.label, app.ink("text"))
            # The status and target have priority over timing in narrow panes.
            budget = max(1, self._head_width - 3)
            if entry.meta and (not self._head_width or Text(entry.meta).cell_len + head.cell_len + 3 <= budget):
                head.append("   " + entry.meta, app.ink("muted"))
            if self._head_width:
                head.truncate(budget, overflow="ellipsis")
        self.query_one(".event-head", Static).update(head)

    async def finalize_reply(self) -> None:
        markdown = self.query_one(Markdown)
        await markdown.update(self.entry.output)
        markdown.display = True
        self.entry.expanded = False
        self.entry.kind = "reply"
        self.entry.status = ""
        self.refresh_entry()


class Timeline(VerticalScroll, can_focus=True):
    BINDINGS = [
        Binding("up", "step(-1)", show=False),
        Binding("down", "step(1)", show=False),
        Binding("space", "expand", show=False),
        Binding("enter", "details", show=False),
        Binding("end", "follow", show=False),
    ]

    def __init__(self):
        super().__init__(id="timeline", can_focus=True)
        self.selected: EventRow | None = None

    def on_focus(self) -> None:
        if self.selected is None:
            rows = list(self.query(EventRow))
            visible_rows = [row for row in rows if row.region.overlaps(self.scrollable_content_region)]
            if visible_rows:
                self._select(visible_rows[-1], scroll=False)
        else:
            self.selected.add_class("selected")

    def on_blur(self) -> None:
        if self.selected:
            self.selected.remove_class("selected")

    def _select(self, row: EventRow, *, scroll: bool = True) -> None:
        if self.selected:
            self.selected.remove_class("selected")
        self.selected = row
        row.add_class("selected")
        if scroll:
            self.scroll_to_widget(row, animate=False)

    def action_step(self, delta: int) -> None:
        rows = list(self.query(EventRow))
        if rows:
            index = rows.index(self.selected) if self.selected in rows else 0
            self._select(rows[max(0, min(len(rows) - 1, index + delta))])

    def action_expand(self) -> None:
        if self.selected and self.selected.entry.kind in ("tool", "diff"):
            self.selected.entry.expanded = not self.selected.entry.expanded
            self.selected.refresh_entry()
            self.call_after_refresh(self.scroll_to_widget, self.selected, animate=False)

    def action_details(self) -> None:
        if self.selected and self.selected.entry.kind == "permission":
            self.app.action_review_permission()
        elif self.selected and self.selected.entry.kind in ("tool", "diff"):
            entry = self.selected.entry
            self.app.push_screen(DetailDialog(entry.label, self.app.output_text(entry)))

    def action_follow(self) -> None:
        self.scroll_end(animate=False)
        self.call_after_refresh(self.app.clear_unread)

    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        super().watch_scroll_y(old_value, new_value)
        if self.is_mounted and new_value >= self.max_scroll_y - 1:
            self.app.clear_unread()


class WorkspaceRail(VerticalScroll, can_focus=True):
    BINDINGS = [
        Binding("left", "resize(4)", show=False),
        Binding("right", "resize(-4)", show=False),
        Binding("shift+left", "switch(-1)", show=False),
        Binding("shift+right", "switch(1)", show=False),
    ]

    def action_resize(self, amount: int) -> None:
        self.app.resize_rail(amount)

    def action_switch(self, delta: int) -> None:
        self.app.step_panel(delta)

    def on_focus(self) -> None:
        self.app.paint_panel_focus()

    def on_blur(self) -> None:
        self.app.paint_panel_focus()


class PanelBar(Static):
    """Textual view of the active-title and icon layout from PanelBar.tsx."""

    def on_resize(self, event: events.Resize) -> None:
        self.paint_tabs()

    def paint_tabs(self) -> None:
        width = self.size.width
        if width < 8:
            return
        app = self.app
        active = app.panel_index
        role = "accent" if app.query_one(WorkspaceRail).has_focus else "muted"
        text = Text("◀", style=app.ink(role), no_wrap=True, overflow="crop")
        for slot in dsh_chrome.panel_slots(PANEL_TITLES, active, width):
            text.append(" " * max(0, slot.left - text.cell_len))
            selected = slot.index == active
            label = Text(PANEL_TITLES[active] if selected else PANEL_ICONS[slot.index],
                         style=app.ink("accent" if selected else role, bold=selected))
            label.truncate(slot.width, overflow="ellipsis")
            label.align("center", slot.width)
            text.append_text(label)
        text.truncate(width - 1, overflow="crop", pad=True)
        text.append("▶", app.ink(role))
        self.update(text)

    def on_click(self, event: events.Click) -> None:
        width = self.size.width
        column = event.screen_x - self.content_region.x
        self.app.query_one(WorkspaceRail).focus()
        if column in (0, width - 1):
            self.app.step_panel(-1 if column == 0 else 1)
            return
        for slot in dsh_chrome.panel_slots(PANEL_TITLES, self.app.panel_index, width):
            if slot.left <= column < slot.left + slot.width:
                self.app.select_panel(slot.index)
                break


class SplitSeam(Static):
    """One-cell divider with the junctions and drag origin from SidePanelLayout."""

    def __init__(self):
        super().__init__(id="seam", markup=False)
        self._drag: tuple[int, int] | None = None

    def on_resize(self, event: events.Resize) -> None:
        junctions = {1, max(1, event.size.height - 2)}
        self.update("\n".join("├" if row in junctions else "│" for row in range(event.size.height)))

    def on_mouse_down(self, event: events.MouseDown) -> None:
        if event.button == 1:
            self._drag = (event.screen_x, self.app.query_one("#panel").size.width)
            self.capture_mouse()

    def on_mouse_move(self, event: events.MouseMove) -> None:
        if self._drag:
            origin, width = self._drag
            self.app.set_rail_width(width + origin - event.screen_x)

    def on_mouse_up(self, event: events.MouseUp) -> None:
        if self._drag:
            self.on_mouse_move(event)
            self._drag = None
            self.release_mouse()


class PromptFrame(Vertical):
    def on_resize(self, event: events.Resize) -> None:
        self.paint_edges()

    def paint_edges(self) -> None:
        width = self.size.width
        label = Text("F8 待授权", self.app.ink("canvas", background="warning")) if self.app.permission_row else None
        self.query_one("#prompt-top", Static).update(dsh_chrome.prompt_edge(width, upper=True, label=label))
        self.query_one("#prompt-bottom", Static).update(dsh_chrome.prompt_edge(width, upper=False))


class ContextStrip(Static):
    def on_resize(self, event: events.Resize) -> None:
        width = self.size.width
        weights = tuple(tokens for _, _, tokens in CONTEXT_PARTS)
        used, unclassified, free = dsh_chrome.context_bar_columns(weights, CONTEXT_USED, CONTEXT_WINDOW, width)
        text = Text(no_wrap=True, overflow="crop")
        for (_, role, _), count in zip(CONTEXT_PARTS, used):
            text.append(" " * count, self.app.ink("text", background=role))
        text.append(" " * unclassified, self.app.ink("text", background="bar-assistant"))
        readout = Text(f"21k/64k  {CONTEXT_USED / CONTEXT_WINDOW:.1%}")
        if readout.cell_len + 1 > free:
            readout = Text(f"{CONTEXT_USED / CONTEXT_WINDOW:.0%}")
        if readout.cell_len + 1 <= free:
            free_text = " " * (free - readout.cell_len - 1) + readout.plain + " "
        else:
            free_text = " " * free
        text.append(free_text, self.app.ink("secondary", background="bar-free"))
        self.update(text)


class Composer(TextArea):
    class Submitted(Message):
        def __init__(self, value: str):
            super().__init__()
            self.value = value

    async def _on_key(self, event: events.Key) -> None:
        if self.app.completion_key(event.key):
            event.stop()
            event.prevent_default()
        elif event.key == "enter":
            event.stop()
            event.prevent_default()
            self.post_message(self.Submitted(self.text))
        elif event.key in ("shift+enter", "ctrl+j"):
            event.stop()
            event.prevent_default()
            self.insert("\n")
        else:
            await super()._on_key(event)


class DetailDialog(ModalScreen):
    BINDINGS = [Binding("escape", "close", show=False)]

    def __init__(self, heading: str, body: str | Text):
        super().__init__()
        self.heading = heading
        self.body = body

    def compose(self) -> ComposeResult:
        classes = "detail-dialog short" if str(self.body).count("\n") < 8 else "detail-dialog"
        with Vertical(id="dialog", classes=classes):
            yield Static(self.heading, id="dialog-heading", markup=False)
            with VerticalScroll(id="detail-body", can_focus=True):
                yield Static(self.body, markup=False)
            yield Static("↑/↓ 滚动   Esc 返回", id="dialog-hint")

    def on_mount(self) -> None:
        self.query_one("#detail-body").focus()

    def action_close(self) -> None:
        self.dismiss()


class ApprovalDialog(ModalScreen[str]):
    BINDINGS = [Binding("escape", "later", show=False)]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog", classes="approval-dialog", can_focus=False):
            yield Static("等待写入授权", id="dialog-heading")
            yield Static(
                "操作   写入工作区文件\n"
                "目标   config/retry.toml\n"
                "变更   max_delay = 30\n\n"
                "仅授权本次模拟写入。"
            )
            with Horizontal(id="decisions"):
                yield Button("查看详情", id="details")
                yield Button("允许一次", id="allow")
                yield Button("拒绝", id="deny")
            yield Static("Tab 切换   Enter 确认   Esc 稍后处理", id="dialog-hint")

    def on_mount(self) -> None:
        self.query_one("#details").focus()

    def on_resize(self, event: events.Resize) -> None:
        if self.is_mounted:
            self.query_one("#dialog").set_class(event.size.width < 38, "compact")
            decisions = self.query_one("#decisions")
            decisions.set_class(event.size.width < 38, "compact")
            decisions.set_class(event.size.width < 32, "stacked")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "details":
            self.app.push_screen(DetailDialog("拟写入的变更", "[retry]\nmax_delay = 30"))
        elif event.button.id in ("allow", "deny"):
            self.dismiss(event.button.id)

    def action_later(self) -> None:
        self.dismiss("later")


class ExecutionLogPrototype(App[None]):
    TITLE = "AlphaX · 执行日志原型"
    AUTO_FOCUS = "#draft"
    CSS = prototype_style.CSS
    BINDINGS = [
        Binding("f6", "cycle(1)", show=False, priority=True),
        Binding("shift+f6", "cycle(-1)", show=False, priority=True),
        Binding("ctrl+b", "rail", show=False, priority=True),
        Binding("ctrl+c", "cancel_run", show=False, priority=True),
        Binding("f8", "review_permission", show=False),
        Binding("f10", "quit", show=False),
        Binding("f1", "help", show=False),
    ]

    def __init__(self, workspace: Path, *, ansi: bool = False):
        self.palette = prototype_style.ANSI if ansi else prototype_style.TRUECOLOR
        super().__init__(ansi_color=ansi)
        self.workspace = workspace
        self.branch = view.sanitize_terminal_text(_git(workspace, "rev-parse", "--abbrev-ref", "HEAD").strip())
        self.files = tuple(
            name for name in _git(workspace, "ls-files", "-z").split("\0")
            if name and name.isprintable()
        )
        self.state = "done"
        self.connected = True
        self.rail_open = True
        self.narrow_rail_open = False
        self.rail_columns = 35
        self.panel_index = 0
        self.timer: Timer | None = None
        self.run_row: EventRow | None = None
        self.stream_row: EventRow | None = None
        self.permission_row: EventRow | None = None
        self.ticks = 0
        self.unread = 0
        self.options: list[tuple[str, str]] = []
        self.option_index = 0
        self.suggestion_key: tuple[int, int, str] | None = None

    def ink(self, role: str, *, background: str | None = None, bold: bool = False, reverse: bool = False) -> Style:
        return Style(
            color=self.palette[role].removeprefix("ansi_"),
            bgcolor=self.palette[background].removeprefix("ansi_") if background else None,
            bold=bold,
            reverse=reverse,
        )

    def get_css_variables(self) -> dict[str, str]:
        return super().get_css_variables() | {f"craft-{role}": color for role, color in self.palette.items()}

    def compose(self) -> ComposeResult:
        yield Static(id="top", markup=False)
        with Horizontal(id="body"):
            with Vertical(id="conversation"):
                yield Static(id="timeline-heading", markup=False)
                with Timeline():
                    for entry in INITIAL_LOG:
                        yield EventRow(replace(entry))
                yield Static(id="notice", markup=False)
                yield Static(id="suggestions", markup=False)
                with PromptFrame(id="composer"):
                    yield Static(id="prompt-top", classes="prompt-edge", markup=False)
                    with Horizontal(id="prompt-row"):
                        yield Static("❯", id="composer-marker")
                        yield Composer(id="draft", placeholder="发送消息   / 命令   @ 文件")
                    yield Static(id="prompt-bottom", classes="prompt-edge", markup=False)
                yield ContextStrip(id="context-strip", markup=False)
            yield SplitSeam()
            with Vertical(id="panel"):
                yield PanelBar(id="panel-tabs", markup=False)
                yield Static("", id="rail-rule")
                with WorkspaceRail(id="rail", can_focus=True):
                    yield Static(id="rail-content", markup=False)
                yield Static("Shift+←/→ 标签   Ctrl+B", id="panel-hint")
        with Horizontal(id="bottom"):
            yield Static(id="bottom-status", markup=False)
            yield Button("F10 退出", id="exit-button", action="app.quit", compact=True, flat=True)

    def on_mount(self) -> None:
        self.query_one("#notice").display = False
        self.query_one("#suggestions").display = False
        self._layout(self.size.width)
        self._paint()
        self.draft.focus()
        if not layout.can_split(self.size.width):
            self.timeline.call_after_refresh(self.timeline.scroll_end, animate=False)

    @property
    def draft(self) -> Composer:
        return self.query_one("#draft", Composer)

    @property
    def timeline(self) -> Timeline:
        return self.query_one(Timeline)

    def on_resize(self, event: events.Resize) -> None:
        if not self.is_mounted:
            return
        self._layout(event.size.width)
        self._paint(event.size.width)
        self.call_after_refresh(self._size_composer)

    def _layout(self, columns: int) -> None:
        rail = self.query_one(WorkspaceRail)
        panel = self.query_one("#panel")
        rail_had_focus = self.focused is rail
        wide = layout.can_split(columns)
        panel.display = rail.display = self.rail_open if wide else self.narrow_rail_open
        self.query_one(SplitSeam).display = wide and self.rail_open
        panel.styles.width = max(
            layout.PANEL_MIN_COLUMNS, min(self.rail_columns, columns - layout.CHAT_MIN_COLUMNS - 1),
        ) if wide else "100%"
        conversation = self.query_one("#conversation")
        conversation.display = wide or not self.narrow_rail_open
        if not conversation.display and self.focused is not rail:
            rail.focus()
        elif not rail.display and rail_had_focus:
            self.draft.focus()

    def _paint(self, columns: int | None = None) -> None:
        width = max(1, (self.size.width if columns is None else columns) - 4)
        top = Text("AlphaX", style=self.ink("accent", bold=True), no_wrap=True)
        connected = Text(
            "● 模拟连接" if self.connected else "× 模拟断开",
            style=self.ink("success" if self.connected else "error"),
        )
        if width >= 38:
            path = str(self.workspace)
            try:
                path = "~/" + str(self.workspace.relative_to(Path.home()))
            except ValueError:
                pass
            branch = Text(f"git {self.branch}" if self.branch else "无 Git", style=self.ink("muted"))
            branch.truncate(max(8, width // 3), overflow="ellipsis")
            directory = Text(path, style=self.ink("secondary"))
            budget = max(1, width - top.cell_len - branch.cell_len - connected.cell_len - 8)
            if directory.cell_len > budget:
                directory = Text(f"…/{self.workspace.name}", style=self.ink("secondary"))
                directory.truncate(budget, overflow="ellipsis")
            top.append("   ")
            top.append_text(directory)
            top.append("   ")
            top.append_text(branch)
        self.query_one("#top", Static).update(_paired(top, connected, width))

        # Reserve the button's ten columns and its left margin.
        width = max(1, width - 11)
        bottom = Text("deepseek-flash   审查" if width >= 47 else "deepseek-flash",
                      style=self.ink("secondary"), no_wrap=True)
        status = Text("F8 审批" if self.permission_row else "写入需确认",
                      style=self.ink("warning" if self.permission_row else "muted"))
        if width >= 71:
            status.append("   F6 焦点   Ctrl+B 工作区   F1 帮助", self.ink("muted"))
        elif width >= 47:
            status.append("   ^B 工作区   F1", self.ink("muted"))
        self.query_one("#bottom-status", Static).update(_paired(bottom, status, width))

        title = Text("执行日志", style=self.ink("accent", bold=True))
        state, role = STATES[self.state]
        title.append(f"   {state}", self.ink(role))
        if self.unread:
            title.append(f"   {self.unread} 条新事件 · End 跟随", self.ink("focus"))
        self.query_one("#timeline-heading", Static).update(title)
        self.query_one(PromptFrame).paint_edges()
        self._paint_rail()

    def _paint_rail(self) -> None:
        if self.panel_index == 1:
            text = Text("变更文件  1\n\n", style=self.ink("muted"))
            text.append("  src/retry.py  ", self.ink("text", bold=True))
            text.append("+2 ", self.ink("success"))
            text.append("−1\n", self.ink("error"))
            text.append("  选中日志中的 diff 按 Enter 查看", self.ink("muted"))
        elif self.panel_index == 2:
            text = Text("Context   21k / 64k\n\n", style=self.ink("accent", bold=True))
            for label, role, tokens in CONTEXT_PARTS:
                text.append("  ■ ", self.ink(role))
                text.append(f"{label}   {tokens:,}\n", self.ink("secondary"))
            text.append("\n  8.2k 输入 · 1.6k 输出", self.ink("muted"))
        else:
            text = self._rail_overview()
        self.query_one("#rail-content", Static).update(text)

    def _rail_overview(self) -> Text:
        text = Text("任务", style=self.ink("muted"))
        active = self.state in ("planning", "running", "streaming", "approval", "cancelling")
        if self.state == "idle":
            task_status = "queued"
        else:
            task_status = self.state
        task_label, task_role = STATES[task_status]
        completed = 3 if self.state == "done" else 2 if active or self.state in ("failed", "cancelled") else 1
        text.append(f"   {completed}/3\n", self.ink("muted"))
        text.append("  ✓ 定位重试上限\n", self.ink("success"))
        text.append("  " + ("· 检查变更" if completed == 1 else "✓ 检查变更") + "\n",
                    self.ink("muted" if completed == 1 else "success"))
        text.append("  " + task_label + "  验证", self.ink(task_role))

        text.append("\n\n子代理\n", self.ink("muted"))
        text.append("  verifier", self.ink("text", bold=True))
        text.append("   ◐ 运行中" if active and self.state != "approval" else "   ○ 空闲",
                    self.ink("running" if active and self.state != "approval" else "muted"))

        text.append("\n\n文件变更\n  ", self.ink("muted"))
        text.append("src/retry.py   ", self.ink("text"))
        text.append("+2 ", self.ink("success"))
        text.append("−1", self.ink("error"))
        text.append("\n\nContext", self.ink("muted"))
        text.append("  21k / 64k  ·  33%", self.ink("secondary"))
        text.append("\nToken", self.ink("muted"))
        text.append("    8.2k 入  ·  1.6k 出", self.ink("secondary"))
        return text

    def output_text(self, entry: Entry, *, preview: bool = False, width: int = 0) -> Text:
        lines = view.sanitize_terminal_text(entry.output).splitlines()
        if entry.kind == "diff" and preview and width >= 62:
            hunks = dsh_chrome.patch_hunks(lines)
            if hunks:
                return self._side_by_side_diff(hunks, width)
        text = Text(overflow="fold")
        if preview and entry.kind != "diff" and len(lines) > 5:
            text.append(f"… 省略 {len(lines) - 3} 行 · Enter 查看完整输出\n", self.ink("muted"))
            lines = lines[-3:]
        for index, line in enumerate(lines):
            if index:
                text.append("\n")
            if entry.kind == "diff" and line.startswith(("+", "-")):
                add = line.startswith("+")
                text.append(line, self.ink("success" if add else "error", background="add-bg" if add else "del-bg"))
            else:
                role = "muted" if line.startswith("@@") else "code"
                text.append(line, self.ink(role))
        return text

    def _side_by_side_diff(self, hunks: list[tuple[str, list[dsh_chrome.PatchLine]]], width: int) -> Text:
        left = (width - 1) // 2
        right = width - left - 1
        text = Text(no_wrap=True, overflow="crop")
        text.append("原内容", self.ink("muted"))
        text.append(" " * (left - 6))
        text.append("│ 修改后", self.ink("muted"))
        for _, lines in hunks:
            for old, new in dsh_chrome.align_patch(lines):
                old_rows = self._patch_cell(old, old.old_number if old else None, left)
                new_rows = self._patch_cell(new, new.new_number if new else None, right)
                for old_row, new_row in zip_longest(old_rows, new_rows):
                    text.append("\n")
                    text.append_text(old_row if old_row is not None else Text(" " * left))
                    text.append("│", self.ink("rule"))
                    if new_row is not None:
                        text.append_text(new_row)
        return text

    def _patch_cell(self, entry: dsh_chrome.PatchLine | None, number: int | None, width: int) -> list[Text]:
        if entry is None:
            return []
        background = {"+": "add-bg", "-": "del-bg"}.get(entry.marker)
        role = {"+": "success", "-": "error"}.get(entry.marker, "muted")
        gutter = f"{number:>3} {entry.marker} " if number is not None else f"    {entry.marker} "
        cells = []
        source = Text(entry.text, style=self.ink("code"))
        for index, line in enumerate(source.wrap(self.console, width - len(gutter), overflow="fold")):
            cell = Text(gutter if index == 0 else " " * len(gutter), self.ink(role, background=background))
            cell.append_text(line)
            cell.pad_right(max(0, width - cell.cell_len))
            cells.append(cell)
        return cells

    def _following(self) -> bool:
        return self.timeline.scroll_y >= self.timeline.max_scroll_y - 1

    async def _append(self, entry: Entry) -> EventRow:
        following = self._following()
        row = EventRow(entry)
        await self.timeline.mount(row)
        if following:
            self.timeline.call_after_refresh(self.timeline.scroll_end, animate=False)
        else:
            self.unread += 1
        return row

    def clear_unread(self) -> None:
        if self.unread and self._following():
            self.unread = 0
            self._paint()

    def action_cycle(self, delta: int) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        conversation = self.query_one("#conversation")
        rail = self.query_one(WorkspaceRail)
        targets = [self.draft, self.timeline] if conversation.display else []
        if rail.display:
            targets.append(rail)
        current = targets.index(self.focused) if self.focused in targets else 0
        targets[(current + delta) % len(targets)].focus()

    def action_rail(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        if layout.can_split(self.size.width):
            self.rail_open = not self.rail_open
        else:
            self.narrow_rail_open = not self.narrow_rail_open
        self._layout(self.size.width)
        self.call_after_refresh(self._size_composer)

    def resize_rail(self, amount: int) -> None:
        self.set_rail_width(self.query_one("#panel").size.width + amount)

    def set_rail_width(self, width: int) -> None:
        if layout.can_split(self.size.width):
            self.rail_columns = max(layout.PANEL_MIN_COLUMNS, min(48, width))
            self._layout(self.size.width)

    def select_panel(self, index: int) -> None:
        self.panel_index = index
        self.query_one(WorkspaceRail).scroll_home(animate=False)
        self.query_one(PanelBar).paint_tabs()
        self._paint_rail()

    def step_panel(self, delta: int) -> None:
        self.select_panel((self.panel_index + delta) % len(PANEL_TITLES))

    def paint_panel_focus(self) -> None:
        self.query_one(SplitSeam).set_class(self.query_one(WorkspaceRail).has_focus, "panel-focus")
        self.query_one(PanelBar).paint_tabs()

    def action_help(self) -> None:
        if not isinstance(self.screen, ModalScreen):
            self.push_screen(DetailDialog("执行日志 · 键盘操作", HELP))

    def _notice(self, message: str = "") -> None:
        widget = self.query_one("#notice", Static)
        widget.update(message)
        widget.display = bool(message)

    def _size_composer(self) -> None:
        maximum = 2 if self.size.height < 22 else 5
        self.query_one("#composer").styles.height = 2 + max(1, min(maximum, self.draft.wrapped_document.height))

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area is self.draft:
            self._size_composer()
            self._update_options()

    def on_text_area_selection_changed(self, event: TextArea.SelectionChanged) -> None:
        if event.text_area is self.draft:
            self._update_options()

    def _update_options(self) -> None:
        row, col = self.draft.cursor_location
        prefix = self.draft.document.get_line(row)[:col]
        match = re.search(r"(?:^|\s)([@/][^\s]*)$", prefix)
        key = (row, match.start(1), match.group(1)) if match else None
        if key == self.suggestion_key:
            return
        self.suggestion_key = key
        self.options = []
        self.option_index = 0
        if key:
            token = key[2]
            if token.startswith("/") and row == 0 and key[1] == 0:
                if token not in COMMANDS:
                    self.options = [(command, description) for command, description in COMMANDS.items()
                                    if command.startswith(token)]
            elif token.startswith("@"):
                query = token[1:].casefold()
                for name in self.files:
                    if query in name.casefold():
                        reference = "@" + (json.dumps(name, ensure_ascii=False) if " " in name else name)
                        self.options.append((reference, ""))
                        if len(self.options) == 5:
                            break
        self._paint_options()

    def _paint_options(self) -> None:
        widget = self.query_one("#suggestions", Static)
        widget.display = bool(self.options)
        text = Text(no_wrap=True, overflow="ellipsis")
        for index, (value, description) in enumerate(self.options):
            if index:
                text.append("\n")
            selected = index == self.option_index
            text.append(("› " if selected else "  ") + value,
                        self.ink("focus" if selected else "text", bold=selected))
            if description:
                text.append("   " + description, self.ink("muted"))
        widget.update(text)

    def completion_key(self, key: str) -> bool:
        self._update_options()
        if not self.options or self.suggestion_key is None:
            return False
        if key == "escape":
            self.options = []
        elif key in ("up", "down"):
            self.option_index = (self.option_index + (1 if key == "down" else -1)) % len(self.options)
        elif key in ("enter", "tab"):
            row, start, _ = self.suggestion_key
            value, _ = self.options[self.option_index]
            self.draft.replace(value + (" " if value.startswith("@") else ""),
                               (row, start), self.draft.cursor_location)
            self.options = []
        else:
            return False
        self._paint_options()
        return True

    async def on_composer_submitted(self, event: Composer.Submitted) -> None:
        text = event.value.strip()
        if not text:
            return
        if text == "/help":
            self.draft.load_text("")
            self.action_help()
            return
        if text == "/quit":
            self.exit()
            return
        if text == "/disconnect":
            if self.timer or self.permission_row or self.state == "cancelling":
                self._notice("先结束当前执行，再切换模拟连接。")
                return
            self.connected = not self.connected
            self.state = "idle" if self.connected else "disconnected"
            self.draft.load_text("")
            self._notice()
            self._paint()
            return
        if not self.connected or self.timer or self.permission_row or self.state == "cancelling":
            self._notice("当前无法发送。草稿已保留。")
            return
        self.draft.load_text("")
        self._notice()
        await self._append(Entry("user", "验证重试边界并运行测试。" if text == "/run" else text))
        if text == "/permission":
            self.state = "approval"
            self.permission_row = await self._append(
                Entry("permission", "write  config/retry.toml", "approval", "F8 审批")
            )
            self.action_review_permission()
        else:
            self.state = "planning"
            self.run_row = await self._append(Entry("tool", "shell  pytest -q tests/test_retry.py",
                                                    "queued", expanded=True))
            self.ticks = 0
            self.stream_row = None
            self.timer = self.set_interval(0.08, lambda: self._tick(text == "/fail"))
        self._paint()

    async def _tick(self, fail: bool) -> None:
        following = self._following()
        previous_state = self.state
        self.ticks += 1
        row = self.run_row
        if self.ticks == 6:
            self.state = row.entry.status = "running"
            row.entry.output = "收集测试用例…"
            row.refresh_entry()
        elif self.ticks in (12, 18, 24, 30):
            count = self.ticks // 6 - 1
            row.entry.output = "\n".join(TOOL_OUTPUT.splitlines()[:count])
            row.entry.meta = f"{count}/4"
            row.refresh_entry()
        elif self.ticks == 36:
            row.entry.status = "failed" if fail else "done"
            row.entry.meta = "0.42 s"
            row.entry.output = "FAILED  test_backoff_cap\nexpected <= 30, got 32" if fail else LONG_OUTPUT
            row.refresh_entry()
            if fail:
                self._finish("failed")
            else:
                self.state = "streaming"
                self.stream_row = await self._append(Entry("stream", "", "streaming", expanded=True))
        elif self.ticks > 36:
            stream = self.stream_row
            written = (self.ticks - 36) * 2
            stream.entry.output = STREAM_TEXT[:written]
            stream.refresh_entry()
            if written >= len(STREAM_TEXT):
                stream.entry.output = REPLY
                await stream.finalize_reply()
                self._finish("done")
        if following:
            self.timeline.scroll_end(animate=False)
        if self.state != previous_state:
            self._paint()

    def _finish(self, state: str) -> None:
        if self.timer:
            self.timer.stop()
        self.timer = None
        self.state = state

    def action_cancel_run(self) -> None:
        if not self.timer or isinstance(self.screen, ModalScreen):
            return
        self._finish("cancelling")
        self._paint()
        self.set_timer(0.25, self._mark_cancelled)

    def _mark_cancelled(self) -> None:
        row = self.stream_row or self.run_row
        if row is not None:
            row.entry.status = "cancelled"
            row.refresh_entry()
        self.state = "cancelled"
        self._paint()

    def action_review_permission(self) -> None:
        if self.permission_row and not isinstance(self.screen, ModalScreen):
            self.push_screen(ApprovalDialog(), callback=self._permission_done)

    def _permission_done(self, decision: str) -> None:
        row = self.permission_row
        if not row or decision not in ("allow", "deny"):
            return
        row.entry.status = "done" if decision == "allow" else "cancelled"
        row.entry.meta = "模拟允许一次" if decision == "allow" else "已拒绝"
        row.refresh_entry()
        self.permission_row = None
        self.state = row.entry.status
        self._paint()


def run_prototype(workspace: Path, *, ansi: bool | None = None) -> int:
    if ansi is None:
        ansi = Console().color_system != "truecolor"
    ExecutionLogPrototype(workspace, ansi=ansi).run()
    return 0
