"""Textual application for browsing and continuing research sessions."""

from __future__ import annotations

import os
from pathlib import Path
import signal
import sys
import threading

from rich.style import Style
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.geometry import Region
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Input, Static, TextArea

from . import controller as controller_module
from . import branding, layout, prefs, theme, view


HELP_TEXT = """AlphaX 研究会话 TUI 帮助

全局
  ?              打开帮助
  Esc            关闭当前浮层 / 取消运行中的轮次
  /sessions      返回会话首页
  /new           新建会话
  /branch        打开分支选择器
  /evals         打开配对评估侧栏/浮层
  /theme         选择主题（alpha-night、alpha-day、ansi、auto）
  /help          打开帮助
  /quit          退出 TUI
  未知 / 命令按普通消息发送

首页
  ↑/↓            选择会话
  Enter          打开选中会话
  n              新建会话（筛选为空时）
  输入文字        即时筛选会话
  q              退出（筛选为空时）

会话页
  Enter          发送消息
  Shift+Enter / Ctrl+J  插入换行
  运行中 Esc / Ctrl+C    请求取消当前轮次
  空闲 Ctrl+C    清空草稿；空输入连续两次退出
  空闲 Ctrl+D    空输入连续两次退出
  Tab            打开分支选择器
  Ctrl+B         宽屏切换评估侧栏；窄屏打开/关闭评估浮层
  配对评估面板    ↑/↓ 选择，Enter 启动/重试或查看评估详情，Esc 返回输入框
  Ctrl+E         长会话加载更早轮次
  Ctrl+O         展开/收起工具参数与输出详情
  Ctrl+R         重新读取会话并恢复中断/被占用状态
  浮层           ↑/↓ 选择，Enter 确认，Esc 返回上一层
"""

THEME_OPTIONS = (
    ("alpha-night", "alpha-night · 雾蓝夜间"),
    ("alpha-day", "alpha-day · 雾蓝日间"),
    ("ansi", "ansi · 16 色回退"),
    ("auto", "auto · 自动探测背景（失败回落夜间）"),
)


def _style(palette: theme.Theme, role: str, *, background: str | None = None, bold: bool = False) -> Style:
    return Style(
        color=palette.colors.get(role),
        bgcolor=palette.colors.get(background) if background else None,
        bold=bold,
    )


def _status_role(status: str) -> str:
    return {
        "completed": "success",
        "failed": "error",
        "cancelled": "warning",
        "interrupted": "warning",
        "running": "accent",
    }.get(status, "muted")


class PromptInput(TextArea):
    class Submitted(Message):
        def __init__(self, value: str):
            super().__init__()
            self.value = value

    class HelpRequested(Message):
        pass

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "question_mark":
            event.stop()
            event.prevent_default()
            self.post_message(self.HelpRequested())
            return
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            self.post_message(self.Submitted(self.text))
            return
        if event.key in ("shift+enter", "ctrl+j"):
            event.stop()
            event.prevent_default()
            self.insert("\n")
            return
        await super()._on_key(event)


class FilterInput(Input):
    class NewSession(Message):
        pass

    class QuitRequest(Message):
        pass

    class HelpRequested(Message):
        pass

    async def _on_key(self, event: events.Key) -> None:
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            screen = self.screen
            action = getattr(screen, "action_open_selected", None)
            if action is not None:
                action()
            return
        if not self.value and event.key == "n":
            event.stop()
            event.prevent_default()
            self.post_message(self.NewSession())
            return
        if not self.value and event.key == "q":
            event.stop()
            event.prevent_default()
            self.post_message(self.QuitRequest())
            return
        if not self.value and event.key == "question_mark":
            event.stop()
            event.prevent_default()
            self.post_message(self.HelpRequested())
            return
        await super()._on_key(event)


class HomeScreen(Screen):
    BINDINGS = [
        Binding("up", "move_selection(-1)", show=False, priority=True),
        Binding("down", "move_selection(1)", show=False, priority=True),
        Binding("question_mark", "help", show=False, priority=True),
    ]

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.selected = 0
        self.message = ""

    def compose(self) -> ComposeResult:
        yield Static(id="home-header", markup=False)
        yield FilterInput(placeholder="筛选研究会话", id="session-filter")
        yield VerticalScroll(Static(id="session-list", markup=False), id="home-scroll", can_focus=False)
        yield Static(id="home-status", markup=False)

    def on_mount(self) -> None:
        self._render_header()
        self.reload_rows()
        self.query_one("#session-filter", FilterInput).focus()

    def on_resize(self, event: events.Resize) -> None:
        if self.is_mounted:
            self._render_header()

    def on_screen_resume(self) -> None:
        try:
            self.reload_rows()
        except Exception:  # pragma: no cover - screen may be resuming before mount
            pass

    def reload_rows(self) -> None:
        query = self.query_one("#session-filter", FilterInput).value
        self.rows = view.session_rows(self.app.controller.list_sessions(query))
        if self.selected >= len(self.rows):
            self.selected = max(0, len(self.rows) - 1)
        self._render_rows()
        self._update_status()

    def _render_header(self) -> None:
        palette = self.app.ui_theme
        columns = self.size.width - 5
        text = Text()
        if columns >= branding.WORDMARK_COLUMNS and self.size.height >= 24:
            text.append_text(branding.wordmark(palette, columns))
            text.append("\n\n")
        text.append("α  AlphaX  /  ", _style(palette, "accent", bold=True))
        text.append("研究会话", _style(palette, "ink", bold=True))
        text.append(f"\n{self.app.store_display}", _style(palette, "subtle"))
        self.query_one("#home-header", Static).update(text)

    def _render_rows(self) -> None:
        palette = self.app.ui_theme
        text = Text(no_wrap=True, overflow="ellipsis")
        if not self.rows:
            filtering = bool(self.query_one("#session-filter", FilterInput).value)
            empty = "没有匹配的会话" if filtering else "暂无研究会话\n按 n 新建会话"
            text.append(empty, _style(palette, "muted"))
        else:
            for index, row in enumerate(self.rows):
                if index:
                    text.append("\n\n")
                selected = index == self.selected
                marker = "› " if selected else "  "
                label = row["universe"] or row["session_id"][:8]
                text.append(marker + label, _style(
                    palette, "accent" if selected else "ink",
                    background="selected" if selected else None, bold=True,
                ))
                text.append(f"\n  {row['as_of']} · {row['detail']}", _style(palette, "muted"))
                if row["created_at"]:
                    text.append(f" · {row['created_at']}", _style(palette, "subtle"))
        self.query_one("#session-list", Static).update(text)

    def _update_status(self) -> None:
        text = Text(f"{len(self.rows)} 个会话", style=_style(self.app.ui_theme, "accent"))
        if self.message:
            text.append(f" · {self.message}", _style(self.app.ui_theme, "warning"))
        text.append("\n↑/↓ 选择   Enter 打开   n 新建   ? 帮助   q 退出", _style(self.app.ui_theme, "muted"))
        self.query_one("#home-status", Static).update(text)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "session-filter":
            self.selected = 0
            self.reload_rows()

    def on_filter_input_new_session(self, _event: FilterInput.NewSession) -> None:
        self.app.push_screen(NewSessionScreen(), callback=self._new_session_done)

    def on_filter_input_quit_request(self, _event: FilterInput.QuitRequest) -> None:
        self.app.exit()

    def on_filter_input_help_requested(self, _event: FilterInput.HelpRequested) -> None:
        self.action_help()

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen())

    def _new_session_done(self, session_id: str | None) -> None:
        if session_id:
            self.app.open_session(session_id)

    def action_move_selection(self, delta: int) -> None:
        if not self.rows:
            return
        self.selected = (self.selected + delta) % len(self.rows)
        self._render_rows()
        scroll = self.query_one("#home-scroll", VerticalScroll)
        scroll.scroll_to_region(Region(0, 1 + self.selected * 3, 1, 2), animate=False, x_axis=False)

    def action_open_selected(self) -> None:
        if not self.rows:
            return
        self.app.open_session(self.rows[self.selected]["session_id"])


class NewSessionScreen(ModalScreen[str | None]):
    BINDINGS = [
        Binding("escape", "cancel", show=False, priority=True),
        Binding("enter", "submit", show=False, priority=True),
    ]
    FIELDS = (
        ("market", "市场 (us/cn)", "us"),
        ("universe", "股票池标识", ""),
        ("panel", "面板 CSV 路径（相对当前目录或绝对路径）", ""),
        ("calendar", "交易日历 CSV 路径", ""),
        ("as_of", "信息截止日 YYYY-MM-DD", ""),
        ("train_start", "训练开始日 YYYY-MM-DD", ""),
        ("train_end", "训练结束日 YYYY-MM-DD", ""),
        ("memory_db", "研究记忆 SQLite（可选）", ""),
        ("model", "模型名称", "deepseek-flash"),
        ("base_url", "模型基础地址（可选）", ""),
    )

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="new-dialog", can_focus=False):
            yield Static("新建研究会话", id="new-title")
            for name, label, default in self.FIELDS:
                yield Static(label, classes="field-label")
                yield Input(value=default, id=f"new-{name}")
            yield Static("", id="new-error")
            with Horizontal(id="new-actions"):
                yield Button("取消", id="new-cancel")
                yield Button("保存", id="new-save", variant="primary")
            yield Static("Enter 保存 · Esc 取消 · Tab 切换字段", classes="hint")

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_submit(self) -> None:
        values = {name: self.query_one(f"#new-{name}", Input).value.strip() for name, _, _ in self.FIELDS}
        config = {
            "market": values["market"],
            "universe": values["universe"],
            "panel": values["panel"],
            "calendar": values["calendar"],
            "as_of": values["as_of"],
            "train_start": values["train_start"],
            "train_end": values["train_end"],
        }
        if values["memory_db"]:
            config["memory_db"] = values["memory_db"]
        model = {"name": values["model"], "base_url": values["base_url"]}
        try:
            session_id = self.app.controller.create_session(config, Path.cwd(), model)
        except Exception as error:  # noqa: BLE001 - actionable form error instead of closing
            self.query_one("#new-error", Static).update(str(error))
            return
        self.dismiss(session_id)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "new-cancel":
            self.action_cancel()
        elif event.button.id == "new-save":
            self.action_submit()


class HelpScreen(ModalScreen[str | None]):
    BINDINGS = [
        Binding("escape", "close", show=False, priority=True),
        Binding("question_mark", "close", show=False, priority=True),
        Binding("enter", "close", show=False, priority=True),
    ]

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="help-dialog", can_focus=False):
            yield Static(HELP_TEXT, id="help-text", markup=False)
        yield Static("Esc / ? / Enter 关闭帮助", classes="hint", id="help-hint")

    def action_close(self) -> None:
        self.dismiss(None)


class ThemeScreen(ModalScreen[str | None]):
    BINDINGS = [
        Binding("escape", "cancel", show=False, priority=True),
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("enter", "select", show=False, priority=True),
    ]

    def __init__(self):
        super().__init__()
        self.selected = 0

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="theme-dialog", can_focus=False):
            yield Static("主题", id="theme-title")
            yield Static(id="theme-list", markup=False)
            yield Static("↑/↓ 选择 · Enter 应用并保存 · Esc 取消", classes="hint")

    def on_mount(self) -> None:
        current = getattr(self.app, "theme_choice", None)
        if current:
            self.selected = next((index for index, (name, _) in enumerate(THEME_OPTIONS) if name == current), 0)
        self._render_list()

    def _render_list(self) -> None:
        palette = self.app.ui_theme
        text = Text()
        for index, (name, label) in enumerate(THEME_OPTIONS):
            selected = index == self.selected
            marker = "› " if selected else "  "
            current = " · 当前" if name == getattr(self.app, "theme_choice", None) else ""
            if index:
                text.append("\n")
            text.append(f"{marker}{label}{current}", _style(
                palette, "accent" if selected else "ink",
                background="selected" if selected else None, bold=selected,
            ))
            if name != "auto":
                sample = theme.get_theme(name)
                text.append("  ")
                for role in ("paper", "tool", "accent", "user"):
                    text.append("  ", Style(bgcolor=sample.colors[role]))
        self.query_one("#theme-list", Static).update(text)

    def action_move(self, delta: int) -> None:
        self.selected = (self.selected + delta) % len(THEME_OPTIONS)
        self._render_list()

    def action_select(self) -> None:
        choice = THEME_OPTIONS[self.selected][0]
        if choice == "auto":
            background = theme.detect_background()
            resolved = theme.resolve_theme("auto", env=self.app.env, background=background)
        else:
            resolved = theme.resolve_theme(choice, env=self.app.env)
        self.app.ui_theme = resolved
        self.app.theme_choice = choice
        prefs.update_pref("theme", choice, self.app.prefs_path, self.app.env)
        self.app.refresh_css(animate=False)
        self.dismiss(choice)

    def action_cancel(self) -> None:
        self.dismiss(None)


class BranchScreen(ModalScreen[str | None]):
    AUTO_FOCUS = ""
    BINDINGS = [
        Binding("escape", "cancel", show=False, priority=True),
        Binding("up", "move(-1)", show=False, priority=True),
        Binding("down", "move(1)", show=False, priority=True),
        Binding("enter", "confirm", show=False, priority=True),
    ]

    def __init__(self):
        super().__init__()
        self.branches: list[dict] = []
        self.selected = 0
        self.show_data: dict = {}

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="branch-dialog", can_focus=False):
            yield Static("分支", id="branch-title")
            yield Static(id="branch-list", markup=False)
            yield Static("从已完成轮次创建命名分支", classes="field-label")
            yield Static("已完成轮次 ID", classes="field-label")
            yield Input(id="branch-turn", placeholder="例如 3")
            yield Static("新分支名称（可选）", classes="field-label")
            yield Input(id="branch-name", placeholder="例如 窗口 A")
            yield Static("", id="branch-error")
            with Horizontal(id="branch-actions"):
                yield Button("切换所选分支", id="branch-switch")
                yield Button("创建分支", id="branch-create", variant="primary")
                yield Button("关闭", id="branch-close")
            yield Static("↑/↓ 选择分支 · Enter 切换（表单聚焦时创建）· Esc 关闭", classes="hint")

    def on_mount(self) -> None:
        self.show_data = self.app.controller.show or {}
        self.branches = list(self.show_data.get("branches") or [])
        current_id = (self.show_data.get("branch") or {}).get("id")
        self.selected = next((index for index, branch in enumerate(self.branches)
                              if branch.get("id") == current_id), 0)
        completed = [turn for turn in self.show_data.get("turns") or [] if turn.get("status") == "completed"]
        turn_input = self.query_one("#branch-turn", Input)
        if completed:
            turn_input.value = str(completed[-1]["id"])
        self._render_list()
        self.set_focus(None)

    def _render_list(self) -> None:
        if not self.branches:
            self.query_one("#branch-list", Static).update("暂无分支")
            return
        current_id = (self.show_data.get("branch") or {}).get("id")
        palette = self.app.ui_theme
        text = Text()
        for index, branch in enumerate(self.branches):
            selected = index == self.selected
            marker = "› " if selected else "  "
            label = view.branch_label(branch)
            current = " · 当前" if branch.get("id") == current_id else ""
            if index:
                text.append("\n")
            text.append(marker + label, _style(palette, "accent" if selected else "ink", bold=selected))
            text.append(f"  {branch.get('id', '')[:8]} · head {branch.get('head_turn_id')}{current}",
                        _style(palette, "muted"))
        self.query_one("#branch-list", Static).update(text)

    def action_move(self, delta: int) -> None:
        if not self.branches:
            return
        self.selected = (self.selected + delta) % len(self.branches)
        self._render_list()

    def _form_focused(self) -> bool:
        focused = self.focused
        return focused is not None and getattr(focused, "id", "") in ("branch-turn", "branch-name")

    def action_confirm(self) -> None:
        if self._form_focused():
            self.action_create()
        else:
            self.action_switch()

    def action_switch(self) -> None:
        if not self.branches:
            return
        branch_id = self.branches[self.selected]["id"]
        try:
            self.app.controller.switch_branch(branch_id)
        except Exception as error:  # noqa: BLE001 - overlay stays open with actionable error
            self.query_one("#branch-error", Static).update(str(error))
            return
        self.dismiss(branch_id)

    def action_create(self) -> None:
        raw_turn = self.query_one("#branch-turn", Input).value.strip()
        name = self.query_one("#branch-name", Input).value.strip() or None
        try:
            turn_id = int(raw_turn)
        except ValueError:
            self.query_one("#branch-error", Static).update("完成轮次 ID 必须是正整数")
            return
        try:
            created = self.app.controller.fork_branch(turn_id, name)
        except Exception as error:  # noqa: BLE001 - overlay stays open with actionable error
            self.query_one("#branch-error", Static).update(str(error))
            return
        self.dismiss(created["id"])

    def action_cancel(self) -> None:
        self.dismiss(None)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "branch-switch":
            self.action_switch()
        elif event.button.id == "branch-create":
            self.action_create()
        elif event.button.id == "branch-close":
            self.action_cancel()


def _metric(value) -> str:
    if value is None:
        return "不可用"
    try:
        return f"{float(value):.4f}"
    except (TypeError, ValueError):
        return str(value)


def format_evaluation_card(card: view.EvaluationCard, *, selected: bool = False) -> str:
    marker = "› " if selected else "  "
    lines = [f"{marker}{card.evaluation_id[:8]} · {card.status}", f"   尝试 {card.attempts}"]
    if card.unavailable:
        lines.append(f"   结果不可用：{card.reason or '评估产物缺失'}")
    elif card.reason:
        lines.append(f"   原因：{card.reason}")
    lines.append(f"   对照：{card.control}")
    lines.append(f"   变体：{card.variant}")
    for horizon in ("1d", "5d"):
        item = card.horizons[horizon]
        if item["paired_rows"] is None:
            suffix = f"（{item['reason']}）" if item["reason"] else ""
            lines.append(f"   {horizon}：无结果{suffix}")
            continue
        control = item["control"] or {}
        variant = item["variant"] or {}
        delta = item["delta"] or {}
        lines.append(
            f"   {horizon}  对照 IC {_metric(control.get('rank_ic'))}\n"
            f"       变体 IC {_metric(variant.get('rank_ic'))}\n"
            f"       差 {_metric(delta.get('rank_ic'))} · 配对 {item['paired_rows']}"
        )
        if item["reason"]:
            lines.append(f"      {item['reason']}")
    return "\n".join(lines)


class EvaluationPanel(Static):
    can_focus = True
    BINDINGS = [
        Binding("up", "move(-1)", show=False),
        Binding("down", "move(1)", show=False),
        Binding("enter", "activate", show=False),
        Binding("escape", "close_panel", show=False),
    ]

    class StartRequested(Message):
        def __init__(self, evaluation_id: str):
            super().__init__()
            self.evaluation_id = evaluation_id

    class DetailRequested(Message):
        def __init__(self, evaluation_id: str):
            super().__init__()
            self.evaluation_id = evaluation_id

    class CloseRequested(Message):
        pass

    def __init__(self, *, id: str | None = None, empty_text: str | None = None):
        super().__init__("", markup=False, id=id)
        self.cards: tuple[view.EvaluationCard, ...] = ()
        self.selected = 0
        self._selected_line = 0
        self.empty_text = empty_text or "暂无配对评估\n会话模型提交配对评估后在此显示状态、指标与不可用原因"

    def set_cards(self, cards) -> None:
        previous = self.selected_card.evaluation_id if self.selected_card is not None else None
        self.cards = tuple(cards)
        if previous is not None:
            self.selected = next((index for index, card in enumerate(self.cards)
                                  if card.evaluation_id == previous), 0)
        if self.cards:
            self.selected = min(self.selected, len(self.cards) - 1)
        else:
            self.selected = 0
        self.update(self.render_text())

    @property
    def selected_card(self) -> view.EvaluationCard | None:
        if not self.cards:
            return None
        return self.cards[self.selected]

    def render_text(self) -> Text:
        palette = self.app.ui_theme
        text = Text()
        if not self.cards:
            title, _, detail = self.empty_text.partition("\n")
            text.append(title, _style(palette, "accent", bold=True))
            if detail:
                text.append("\n\n" + detail, _style(palette, "subtle"))
            return text
        text.append(f"配对评估 ({len(self.cards)})", _style(palette, "accent", bold=True))
        for index, card in enumerate(self.cards):
            selected = index == self.selected
            title, _, detail = format_evaluation_card(card, selected=selected).partition("\n")
            text.append("\n\n")
            if selected:
                self._selected_line = len(text)
            text.append(title, _style(
                palette, _status_role(card.status), background="selected" if selected else None, bold=True,
            ))
            text.append("\n" + detail, _style(palette, "muted"))
        text.append("\n\n↑/↓ 选择 · Enter 启动或查看 · Esc 返回", _style(palette, "subtle"))
        return text

    def action_move(self, delta: int) -> None:
        if not self.cards:
            return
        self.selected = (self.selected + delta) % len(self.cards)
        text = self.render_text()
        self.update(text)
        self.call_after_refresh(self._show_selection, text[:self._selected_line])

    def _show_selection(self, preceding: Text) -> None:
        if isinstance(self.parent, VerticalScroll) and self.content_size.width:
            line = len(preceding.wrap(self.app.console, self.content_size.width)) - 1
            self.parent.scroll_to_region(
                Region(0, self.styles.padding.top + line, 1, 1), animate=False, x_axis=False,
            )

    def action_activate(self) -> None:
        card = self.selected_card
        if card is None:
            return
        if card.can_start:
            self.post_message(self.StartRequested(card.evaluation_id))
        else:
            self.post_message(self.DetailRequested(card.evaluation_id))

    def action_close_panel(self) -> None:
        self.post_message(self.CloseRequested())


class EvaluationDetailScreen(ModalScreen[str | None]):
    BINDINGS = [
        Binding("escape", "close", show=False, priority=True),
        Binding("enter", "close", show=False, priority=True),
        Binding("ctrl+b", "close", show=False, priority=True),
    ]

    def __init__(self, card: view.EvaluationCard):
        super().__init__()
        self.card = card

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="eval-detail-dialog", can_focus=False):
            yield Static("配对评估详情", id="eval-detail-title")
            yield Static(self._full_text(), id="eval-detail-text", markup=False)
            yield Static("Esc / Enter 关闭", classes="hint")

    def _full_text(self) -> str:
        card = self.card
        lines = [f"评估 ID：{card.evaluation_id}", f"状态：{card.status} · 尝试 {card.attempts}"]
        if card.unavailable:
            lines.append(f"结果不可用：{card.reason or '评估产物缺失'}")
        elif card.reason:
            lines.append(f"原因：{card.reason}")
        lines.append(f"对照表达式：{card.control}")
        lines.append(f"变体表达式：{card.variant}")
        for horizon in ("1d", "5d"):
            item = card.horizons[horizon]
            lines.append(f"{horizon} 配对样本：{item['paired_rows']} 行 / {item['paired_sessions']} 个交易日")
            control = item["control"] or {}
            variant = item["variant"] or {}
            delta = item["delta"] or {}
            lines.append(
                f"  对照：RankIC {_metric(control.get('rank_ic'))} · RankICIR {_metric(control.get('rank_icir'))}"
            )
            lines.append(
                f"  变体：RankIC {_metric(variant.get('rank_ic'))} · RankICIR {_metric(variant.get('rank_icir'))}"
            )
            lines.append(
                f"  变体-对照：RankIC {_metric(delta.get('rank_ic'))} · RankICIR {_metric(delta.get('rank_icir'))}"
            )
            if item["reason"]:
                lines.append(f"  原因：{item['reason']}")
        return "\n".join(lines)

    def action_close(self) -> None:
        self.dismiss(None)


class EvaluationScreen(ModalScreen[str | None]):
    BINDINGS = [
        Binding("escape", "close", show=False, priority=True),
        Binding("ctrl+b", "close", show=False, priority=True),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(id="eval-overlay-dialog"):
            with VerticalScroll(id="eval-overlay-scroll", can_focus=False):
                yield EvaluationPanel(id="eval-overlay-panel", empty_text="暂无配对评估")
            yield Static("", id="eval-overlay-message")

    def on_mount(self) -> None:
        panel = self.query_one("#eval-overlay-panel", EvaluationPanel)
        self._refresh_panel()
        panel.focus()
        message = self.app.controller.last_error or ""
        self.query_one("#eval-overlay-message", Static).update(message)

    def _refresh_panel(self) -> None:
        panel = self.query_one("#eval-overlay-panel", EvaluationPanel)
        panel.set_cards(view.evaluation_cards(self.app.controller.show or {}))

    def _set_message(self, message: str) -> None:
        self.query_one("#eval-overlay-message", Static).update(message)

    def on_evaluation_panel_start_requested(self, event: EvaluationPanel.StartRequested) -> None:
        try:
            self.app.controller.start_evaluation(event.evaluation_id)
        except Exception as error:  # noqa: BLE001 - shown inside the overlay
            self._set_message(str(error))
            return
        self._set_message("评估运行中…")

    def on_evaluation_panel_detail_requested(self, event: EvaluationPanel.DetailRequested) -> None:
        cards = view.evaluation_cards(self.app.controller.show or {})
        card = next((item for item in cards if item.evaluation_id == event.evaluation_id), None)
        if card is not None:
            self.app.push_screen(EvaluationDetailScreen(card), callback=lambda _: self._refresh_panel())

    def on_evaluation_panel_close_requested(self, _event: EvaluationPanel.CloseRequested) -> None:
        self.action_close()

    def handle_controller_events(self, events: list[controller_module.ControllerEvent]) -> None:
        changed = False
        for item in events:
            if item.kind == "evaluation_finished":
                self._set_message("评估完成")
                changed = True
            elif item.kind == "evaluation_failed":
                self._set_message(item.error or "评估失败")
                changed = True
        if changed:
            self._refresh_panel()

    def action_close(self) -> None:
        self.dismiss(None)


class SessionScreen(Screen):
    BINDINGS = [
        Binding("escape", "cancel_if_running", show=False, priority=True),
        Binding("ctrl+c", "ctrl_c", show=False, priority=True),
        Binding("ctrl+d", "ctrl_d", show=False, priority=True),
        Binding("ctrl+b", "toggle_evals", show=False, priority=True),
        Binding("tab", "open_branches", show=False, priority=True),
        Binding("question_mark", "help", show=False, priority=True),
        Binding("ctrl+e", "load_earlier_turns", show=False, priority=True),
        Binding("ctrl+o", "toggle_details", show=False, priority=True),
        Binding("ctrl+r", "reload_session", show=False, priority=True),
    ]

    def __init__(self):
        super().__init__()
        self.live: view.LiveTurn | None = None
        self.message: str | None = None
        self._exit_armed = False
        self.sidebar_open = True
        self.tail_turns = 20
        self.visible_turns = 20
        self.expanded_tools = False
        self._was_too_small = False
        self._focus_before_small: str | None = None
        self._chat_width = 0

    def compose(self) -> ComposeResult:
        yield Static("终端窗口过小，请放大窗口（至少 32 列）", id="too-small", markup=False)
        yield Static(id="session-header", markup=False)
        with Horizontal(id="session-body"):
            with Vertical(id="chat-column"):
                with VerticalScroll(id="transcript-scroll", can_focus=False):
                    yield Static(id="session-banner", markup=False)
                    yield Static(id="transcript", markup=False)
                    yield Static(id="live-turn", markup=False)
                yield Static(id="message-line", markup=False)
                with Horizontal(id="composer"):
                    yield Static("›", id="composer-marker")
                    yield PromptInput(id="prompt-input", placeholder="输入研究问题，或键入 /help")
                yield Static(id="status-line", markup=False)
            yield Static("", id="column-divider")
            with Vertical(id="eval-rail"):
                with VerticalScroll(id="eval-sidebar-scroll", can_focus=False):
                    yield EvaluationPanel(id="eval-sidebar")
                yield Static("Ctrl+B 收起评估", id="eval-rail-hint")

    def on_mount(self) -> None:
        self.tail_turns = max(1, int(getattr(self.app, "tail_turns", 20)))
        self.visible_turns = self.tail_turns
        try:
            saved = prefs.load_prefs(self.app.prefs_path, self.app.env)
            self.sidebar_open = bool(saved.get("sidebar_open", True))
        except Exception:  # pragma: no cover - default remains enabled
            self.sidebar_open = True
        self._apply_layout()
        self._reload_session_view()
        self.query_one("#prompt-input", PromptInput).focus()

    def on_screen_resume(self) -> None:
        try:
            self._reload_session_view()
            self._apply_layout()
        except Exception:  # pragma: no cover - resume before mount
            pass

    def on_resize(self, event: events.Resize) -> None:
        try:
            scroll = self.query_one("#transcript-scroll", VerticalScroll)
            anchor = scroll.scroll_y
            at_end = anchor >= max(0, scroll.max_scroll_y - 1)
        except Exception:  # pragma: no cover
            anchor = 0
            at_end = False
        try:
            self._apply_layout(event.size.width)
            self._render_header()
            self._update_status()
        except Exception:  # pragma: no cover - widgets may not be mounted yet
            pass
        else:
            self.call_after_refresh(self._restore_scroll, anchor, at_end)
            self.call_after_refresh(self._size_composer)

    def _restore_focus_by_id(self, identifier: str) -> None:
        try:
            if self.app.focused is None:
                target = self.query_one(f"#{identifier}")
                target.focus()
        except Exception:  # pragma: no cover - focus restoration is best effort
            pass

    def _restore_scroll(self, anchor: float, at_end: bool) -> None:
        try:
            scroll = self.query_one("#transcript-scroll", VerticalScroll)
            if at_end:
                scroll.scroll_end(animate=False)
            else:
                scroll.scroll_to(y=min(max(0.0, anchor), scroll.max_scroll_y), animate=False)
        except Exception:  # pragma: no cover - best effort
            pass

    def _reload_session_view(self) -> None:
        self._render_header()
        self._render_transcript()
        self._render_live()
        self._render_evaluations()
        self._update_status()

    def _render_header(self) -> None:
        show = self.app.controller.show or {}
        scope = show.get("scope") or {}
        model = show.get("model") or {}
        branch = view.branch_label(show.get("branch") or {}) if show else "main"
        session_id = show.get("id", "")
        try:
            columns = self.app.size.width
        except Exception:  # pragma: no cover
            columns = 80
        info = layout.layout_info(columns)
        palette = self.app.ui_theme
        title = "α  AlphaX  /  "
        context = f"{scope.get('universe', '')}  ·  {scope.get('as_of', '')}"
        metadata = f"分支 {branch}"
        if info.show_secondary:
            metadata += f"  ·  {session_id[:12]}"
        content_width = max(1, columns - 4)
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(title, _style(palette, "accent", bold=True))
        text.append(layout.truncate_display(context, content_width - layout.display_width(title)),
                    _style(palette, "ink", bold=True))
        gap = content_width - layout.display_width(text.plain) - layout.display_width(metadata)
        separator = " " * gap if gap >= 3 else "\n"
        text.append(separator + layout.truncate_display(metadata, content_width), _style(palette, "subtle"))
        self.query_one("#session-header", Static).update(text)
        banner = self.query_one("#session-banner", Static)
        artwork_width = self._chat_width - 6
        banner.display = artwork_width >= branding.WORDMARK_COLUMNS and self.size.height >= 24
        if banner.display:
            artwork = branding.wordmark(palette, artwork_width)
            creation_context = "  ·  ".join(filter(None, (
                view.sanitize_terminal_text(model.get("name")),
                view.sanitize_terminal_text(scope.get("market")).upper(),
            )))
            if creation_context:
                artwork.append("\n" + layout.truncate_display(creation_context, artwork_width),
                               _style(palette, "muted"))
            banner.update(artwork)

    @staticmethod
    def _detail_text(value: str, limit: int = 1200) -> str:
        return value if len(value) <= limit else value[:limit] + "…（已折叠）"

    def _tool_block(self, tool: view.ToolCard) -> Text:
        palette = self.app.ui_theme
        header = Text(f"[工具] {tool.name}", style=_style(palette, "info", bold=True))
        header.append(f" · {tool.status}", _style(palette, _status_role(tool.status)))
        card = Text()
        card.append_text(header)
        if self.expanded_tools and tool.arguments:
            card.append("\n  参数：" + self._detail_text(tool.arguments), _style(palette, "muted"))
        if self.expanded_tools and tool.output:
            card.append("\n  输出：" + self._detail_text(tool.output), _style(palette, "ink"))
        # Leave room for the scroll bar and the two columns of card padding.
        width = max(1, self._chat_width - 7)
        block = Text(end="")
        for index, row in enumerate(card.wrap(self.app.console, width, overflow="fold")):
            if index:
                block.append("\n")
            line = Text(" ", style=_style(palette, "ink", background="tool"))
            line.append_text(row)
            line.pad_right(max(1, width + 2 - line.cell_len))
            block.append_text(line)
        return block

    def _format_turn(self, turn: view.TurnView | view.LiveTurn) -> Text:
        palette = self.app.ui_theme
        live = isinstance(turn, view.LiveTurn)
        label = "当前轮次" if live else f"轮次 {turn.turn_id}"
        cancelling = live and turn.status == "running" and self.app.controller.cancelling
        state = "正在取消…" if cancelling else turn.status
        text = Text()
        text.append(f"› 用户：{view.sanitize_terminal_text(turn.prompt)}\n", _style(palette, "user", bold=True))
        text.append(f"\n↳ {label}  ·  ", _style(palette, "subtle"))
        text.append(state, _style(palette, "warning" if cancelling else _status_role(state)))
        if turn.reason:
            text.append(f"\n原因：{turn.reason}", _style(palette, "warning"))
        for tool in turn.tools:
            text.append("\n\n")
            text.append_text(self._tool_block(tool))
        for compaction in turn.compactions:
            text.append(f"\n  [上下文压缩] 覆盖 {compaction.get('covered_turns')} 轮 · {compaction.get('mode')}\n",
                        _style(palette, "subtle"))
        answer = turn.text if live else turn.answer
        if live and len(answer) > 20000:
            answer = "…（较早流式文本已折叠）\n" + answer[-20000:]
        if not live and answer is None and turn.status != "completed":
            answer = "（无完整回复）"
        if answer:
            text.append("\n\n● 助手：", _style(palette, "accent", bold=True))
            text.append(answer, _style(palette, "ink"))
        return text

    def _render_transcript(self) -> None:
        turns = view.project_turns(self.app.controller.show or {})
        palette = self.app.ui_theme
        text = Text()
        if not turns:
            if self.live is None:
                text.append("还没有研究轮次", _style(palette, "accent", bold=True))
                text.append("\n输入问题后按 Enter 发送。", _style(palette, "subtle"))
        else:
            hidden = max(0, len(turns) - self.visible_turns)
            if hidden:
                text.append(f"… 已折叠 {hidden} 个更早轮次  ·  Ctrl+E 加载\n\n", _style(palette, "subtle"))
            for index, turn in enumerate(turns[hidden:]):
                if index:
                    text.append("\n\n")
                text.append_text(self._format_turn(turn))
        self.query_one("#transcript", Static).update(text)

    def _render_live(self) -> None:
        widget = self.query_one("#live-turn", Static)
        widget.display = self.live is not None
        widget.update(self._format_turn(self.live) if self.live is not None else "")

    def _render_evaluations(self) -> None:
        try:
            panel = self.query_one("#eval-sidebar", EvaluationPanel)
        except Exception:  # pragma: no cover
            return
        panel.set_cards(view.evaluation_cards(self.app.controller.show or {}))

    def _update_status(self) -> None:
        controller = self.app.controller
        message = self.message or controller.last_error
        message_line = self.query_one("#message-line", Static)
        message_line.display = bool(message)
        message_line.update(view.sanitize_terminal_text(message))
        palette = self.app.ui_theme
        state = "正在取消" if controller.cancelling else "运行中" if controller.running else "空闲"
        role = "warning" if controller.cancelling else "accent" if controller.running else "subtle"
        text = Text(no_wrap=True, overflow="ellipsis")
        text.append(f"● {state}", _style(palette, role, bold=True))
        width = max(1, self._chat_width - 4)
        shortcuts = "Tab 分支   Ctrl+B 评估   ? 帮助" if width >= 58 else "? 帮助"
        used = layout.display_width(text.plain)
        free = max(0, width - used - layout.display_width(shortcuts) - 2)
        model = view.sanitize_terminal_text(((controller.show or {}).get("model") or {}).get("name"))
        detail = f"  {model}" if model else ""
        if self.live and controller.running:
            detail += f"  ·  模型 {self.live.model_calls}  工具 {self.live.tool_calls}"
        text.append(layout.truncate_display(detail, free), _style(palette, "muted"))
        gap = width - layout.display_width(text.plain) - layout.display_width(shortcuts)
        if gap > 0:
            text.append(" " * gap + shortcuts, _style(palette, "subtle"))
        self.query_one("#status-line", Static).update(text)

    def _apply_layout(self, columns: int | None = None) -> None:
        if columns is None:
            columns = self.app.size.width
        info = layout.layout_info(columns, panel_open=self.sidebar_open)
        too_small = self.query_one("#too-small", Static)
        header = self.query_one("#session-header", Static)
        body = self.query_one("#session-body", Horizontal)
        status = self.query_one("#status-line", Static)
        if info.too_small and not self._was_too_small:
            focused = self.app.focused
            identifier = getattr(focused, "id", None) if focused is not None else None
            self._focus_before_small = identifier if identifier in ("prompt-input", "eval-sidebar") else None
        restored_focus = self._was_too_small and not info.too_small and self._focus_before_small
        self._was_too_small = info.too_small
        too_small.display = info.too_small
        header.display = not info.too_small
        body.display = not info.too_small
        status.display = not info.too_small
        if info.too_small:
            return
        if restored_focus:
            identifier = self._focus_before_small
            self._focus_before_small = None
            self.call_after_refresh(self._restore_focus_by_id, identifier)
        chat = self.query_one("#chat-column", Vertical)
        divider = self.query_one("#column-divider", Static)
        panel = self.query_one("#eval-sidebar", EvaluationPanel)
        rail = self.query_one("#eval-rail", Vertical)
        previous_width = self._chat_width
        self._chat_width = info.split.chat if info.split else columns
        if info.split is not None:
            chat.styles.width = info.split.chat
            rail.styles.width = info.split.panel
            panel.display = True
            rail.display = True
            divider.display = True
        else:
            chat.styles.width = "100%"
            panel.display = False
            rail.display = False
            divider.display = False
        if previous_width and previous_width != self._chat_width:
            self._render_header()
            self._render_transcript()
            self._render_live()
            self.call_after_refresh(self._size_composer)

    def _scroll_to_end(self) -> None:
        try:
            scroll = self.query_one("#transcript-scroll", VerticalScroll)
            scroll.scroll_end(animate=False)
        except Exception:  # pragma: no cover
            pass

    def _handle_slash_command(self, text: str) -> bool:
        command = view.parse_slash_command(text)
        if command is None:
            return False
        controller = self.app.controller
        prompt = self.query_one("#prompt-input", PromptInput)
        if command == "/sessions":
            if controller.running:
                self.message = "正在运行；按 Esc 或 Ctrl+C 取消后再返回会话首页"
                self._update_status()
                return True
            prompt.load_text("")
            self.app.show_home()
            return True
        if command == "/new":
            if controller.running:
                self.message = "正在运行；按 Esc 或 Ctrl+C 取消后再新建会话"
                self._update_status()
                return True
            prompt.load_text("")
            self.app.push_screen(NewSessionScreen(), callback=self._new_session_done)
            return True
        if command == "/branch":
            prompt.load_text("")
            self.action_open_branches()
            return True
        if command == "/evals":
            prompt.load_text("")
            self._open_evals()
            return True
        if command == "/theme":
            prompt.load_text("")
            self.action_theme()
            return True
        if command == "/help":
            prompt.load_text("")
            self.action_help()
            return True
        if command == "/quit":
            if controller.running:
                self.message = "正在运行；按 Esc 或 Ctrl+C 取消后再退出"
                self._update_status()
                return True
            prompt.load_text("")
            self.app.exit()
            return True
        return False

    def _new_session_done(self, session_id: str | None) -> None:
        if session_id:
            self.app.open_session(session_id)

    def _branch_done(self, branch_id: str | None) -> None:
        try:
            self._reload_session_view()
            self._apply_layout()
            self.query_one("#prompt-input", PromptInput).focus()
        except Exception as error:  # noqa: BLE001 - keep overlay closed but report failure
            self.message = str(error)
            self._update_status()

    def on_prompt_input_submitted(self, event: PromptInput.Submitted) -> None:
        controller = self.app.controller
        if controller.running:
            self.message = "正在运行；按 Esc 或 Ctrl+C 取消当前轮次"
            self._update_status()
            return
        text = event.value.strip()
        if not text:
            return
        if self._handle_slash_command(text):
            return
        prompt = event.value
        try:
            controller.send(prompt)
        except Exception as error:  # noqa: BLE001 - shown inline to the researcher
            self.message = str(error)
            self._update_status()
            return
        self.live = view.LiveTurn(prompt=prompt)
        self.message = None
        self._exit_armed = False
        self.query_one("#prompt-input", PromptInput).load_text("")
        if not (controller.show or {}).get("turns"):
            self._render_transcript()
        self._render_live()
        self._update_status()
        self._scroll_to_end()

    def handle_controller_events(self, events: list[controller_module.ControllerEvent]) -> None:
        stream_updated = False
        finished = False
        evaluation_changed = False
        keep_failed_live = False
        for item in events:
            if item.kind == "agent_event" and item.event is not None:
                if self.live is None:
                    self.live = view.LiveTurn(prompt=self.app.controller.active_prompt or "")
                self.live = view.apply_live_event(self.live, item.event)
                stream_updated = True
            elif item.kind == "turn_finished":
                if self.live is not None and item.result is not None:
                    self.live = view.LiveTurn(
                        prompt=self.live.prompt,
                        source_text=self.live.source_text,
                        status=str(item.result.get("status", self.live.status)),
                        reason=item.result.get("reason"),
                        tools=self.live.tools,
                        compactions=self.live.compactions,
                        model_calls=item.result.get("model_calls", self.live.model_calls),
                        tool_calls=item.result.get("tool_calls", self.live.tool_calls),
                    )
                finished = True
            elif item.kind == "turn_failed":
                if self.live is None:
                    self.live = view.LiveTurn(prompt=self.app.controller.active_prompt or "")
                self.live = view.LiveTurn(
                    prompt=self.live.prompt,
                    source_text=self.live.source_text,
                    status="failed",
                    reason=item.error,
                    tools=self.live.tools,
                    compactions=self.live.compactions,
                    model_calls=self.live.model_calls,
                    tool_calls=self.live.tool_calls,
                )
                keep_failed_live = True
                finished = True
            elif item.kind == "evaluation_finished":
                self.message = "评估完成"
                evaluation_changed = True
            elif item.kind == "evaluation_failed":
                self.message = item.error or "评估失败"
                evaluation_changed = True
        if evaluation_changed:
            self._render_evaluations()
            self._update_status()
        if finished:
            turns = view.project_turns(self.app.controller.show or {})
            live_prompt = self.live.prompt if self.live else None
            committed = any(turn.prompt == live_prompt and turn.status == self.live.status
                            for turn in turns[-1:]) if self.live else False
            if keep_failed_live and not committed:
                self._render_transcript()
                self._render_live()
            else:
                self.live = None
                self._render_transcript()
                self._render_live()
            self._render_evaluations()
            self._update_status()
            self._scroll_to_end()
        elif stream_updated:
            self._render_live()
            self._update_status()
            self._scroll_to_end()

    def action_load_earlier_turns(self) -> None:
        turns = view.project_turns(self.app.controller.show or {})
        if self.visible_turns >= len(turns):
            self.message = "已显示全部轮次"
            self._update_status()
            return
        self.visible_turns = min(len(turns), self.visible_turns + self.tail_turns)
        self._render_transcript()
        self.message = f"已加载更早轮次（显示 {self.visible_turns}/{len(turns)}）"
        self._update_status()

    def action_toggle_details(self) -> None:
        self.expanded_tools = not self.expanded_tools
        self._render_transcript()
        self._render_live()
        self.message = "已展开工具详情" if self.expanded_tools else "已折叠工具详情"
        self._update_status()

    def action_reload_session(self) -> None:
        controller = self.app.controller
        if controller.running:
            self.message = "正在运行；按 Esc 或 Ctrl+C 取消后再刷新"
            self._update_status()
            return
        try:
            controller.refresh()
        except Exception as error:  # noqa: BLE001 - actionable inline feedback
            self.message = str(error)
            self._update_status()
            return
        self.message = None
        self._reload_session_view()
        self._apply_layout()
        if controller.external_busy:
            self.message = controller.last_error
        self._update_status()

    def action_cancel_if_running(self) -> None:
        controller = self.app.controller
        if controller.running:
            controller.cancel()
            self.message = "正在取消…"
            self._update_status()
            self._render_live()
            return
        focused = self.focused
        if isinstance(focused, EvaluationPanel):
            self.query_one("#prompt-input", PromptInput).focus()
            return
        self.query_one("#prompt-input", PromptInput).focus()

    def action_ctrl_c(self) -> None:
        controller = self.app.controller
        if controller.running:
            controller.cancel()
            self.message = "正在取消…"
            self._update_status()
            self._render_live()
            return
        prompt = self.query_one("#prompt-input", PromptInput)
        if prompt.text.strip():
            prompt.load_text("")
            self._exit_armed = False
            self.message = "已清空草稿"
            self._update_status()
            return
        if self._exit_armed:
            self.app.exit()
            return
        self._exit_armed = True
        self.message = "再按一次 Ctrl+C 退出"
        self._update_status()

    def action_ctrl_d(self) -> None:
        controller = self.app.controller
        if controller.running:
            controller.cancel()
            self._update_status()
            return
        prompt = self.query_one("#prompt-input", PromptInput)
        if prompt.text.strip():
            return
        if self._exit_armed:
            self.app.exit()
            return
        self._exit_armed = True
        self.message = "再按一次 Ctrl+D 退出"
        self._update_status()

    def action_toggle_evals(self) -> None:
        columns = self.app.size.width
        if layout.can_split(columns):
            self.sidebar_open = not self.sidebar_open
            self._apply_layout(columns)
            try:
                prefs.update_pref("sidebar_open", self.sidebar_open, self.app.prefs_path, self.app.env)
            except Exception:  # pragma: no cover - preference failure never blocks the UI
                pass
            if self.sidebar_open:
                self.query_one("#eval-sidebar", EvaluationPanel).focus()
            else:
                self.query_one("#prompt-input", PromptInput).focus()
            self._update_status()
        else:
            self.app.push_screen(EvaluationScreen())

    def _open_evals(self) -> None:
        columns = self.app.size.width
        if layout.can_split(columns):
            self.sidebar_open = True
            self._apply_layout(columns)
            panel = self.query_one("#eval-sidebar", EvaluationPanel)
            panel.focus()
            self._update_status()
        else:
            self.app.push_screen(EvaluationScreen())

    def action_open_branches(self) -> None:
        self.app.push_screen(BranchScreen(), callback=self._branch_done)

    def action_help(self) -> None:
        self.app.push_screen(HelpScreen())

    def on_prompt_input_help_requested(self, _event: PromptInput.HelpRequested) -> None:
        self.action_help()

    def action_theme(self) -> None:
        self.app.push_screen(ThemeScreen())

    def on_evaluation_panel_start_requested(self, event: EvaluationPanel.StartRequested) -> None:
        try:
            self.app.controller.start_evaluation(event.evaluation_id)
        except Exception as error:  # noqa: BLE001 - shown inline
            self.message = str(error)
            self._update_status()
            return
        self.message = "评估运行中…"
        self._update_status()

    def on_evaluation_panel_detail_requested(self, event: EvaluationPanel.DetailRequested) -> None:
        cards = view.evaluation_cards(self.app.controller.show or {})
        card = next((item for item in cards if item.evaluation_id == event.evaluation_id), None)
        if card is not None:
            self.app.push_screen(EvaluationDetailScreen(card), callback=lambda _: self._render_evaluations())

    def on_evaluation_panel_close_requested(self, _event: EvaluationPanel.CloseRequested) -> None:
        self.query_one("#prompt-input", PromptInput).focus()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area.id == "prompt-input":
            if event.text_area.text.strip():
                self._exit_armed = False
            self._size_composer()

    def _size_composer(self) -> None:
        prompt = self.query_one("#prompt-input", PromptInput)
        composer = self.query_one("#composer", Horizontal)
        max_lines = 4 if self.size.height >= 24 else 2
        composer.styles.height = 2 + max(1, min(max_lines, prompt.wrapped_document.height))


class AlphaXTuiApp(App):
    CSS = """
    Screen { background: $alpha-paper; color: $alpha-ink; }
    VerticalScroll, TextArea {
        scrollbar-color: $alpha-line; scrollbar-color-hover: $alpha-accent;
        scrollbar-background: $alpha-paper; scrollbar-size-vertical: 1;
        scrollbar-color-active: $alpha-accent;
        scrollbar-background-hover: $alpha-paper; scrollbar-background-active: $alpha-paper;
    }
    #home-header { height: auto; padding: 1 2; }
    #session-filter { width: 1fr; max-width: 64; margin: 0 2; }
    #home-scroll { height: 1fr; }
    #session-list { padding: 1 2; }
    #home-status { height: auto; padding: 1 2 0 2; border-top: solid $alpha-line; }
    #session-header { height: auto; padding: 0 2; border-bottom: solid $alpha-line; }
    #status-line { height: 1; padding: 0 2; margin-bottom: 1; }
    #too-small { display: none; padding: 2; color: $alpha-warning; }
    #session-body { height: 1fr; }
    #chat-column { width: 100%; height: 100%; }
    #column-divider { width: 1; height: 100%; color: $alpha-line; border-left: solid $alpha-line; }
    #eval-rail { width: 36; height: 100%; background: $alpha-surface; }
    #eval-sidebar-scroll { height: 1fr; }
    #eval-sidebar { padding: 1 2; }
    #eval-rail-hint {
        height: 3; padding: 0 1; border-top: solid $alpha-line; color: $alpha-subtle;
    }
    #eval-rail:focus-within #eval-rail-hint { color: $alpha-accent; border-top: solid $alpha-accent; }
    #transcript-scroll { height: 1fr; }
    #session-banner { padding: 1 2 0 2; }
    #transcript { padding: 1 2 0 2; }
    #live-turn { padding: 1 2; }
    #message-line { height: auto; padding: 0 2; color: $alpha-warning; }
    #composer {
        height: 3; margin: 0 2; border: round $alpha-line; background: $alpha-prompt;
    }
    #composer:focus-within { border: round $alpha-accent; }
    #composer-marker { width: 2; content-align: right top; color: $alpha-accent; text-style: bold; }
    #prompt-input { border: none; background: $alpha-prompt; color: $alpha-ink; }
    #prompt-input .text-area--cursor-line { background: transparent; }
    #prompt-input .text-area--cursor { background: $alpha-accent; color: $alpha-on_accent; text-style: none; }
    #prompt-input .text-area--placeholder { color: $alpha-subtle; }
    #prompt-input .text-area--selection { background: $alpha-selected; color: $alpha-ink; }
    Input {
        height: 3; border: round $alpha-line; background: $alpha-prompt; color: $alpha-ink;
    }
    Input:focus { border: round $alpha-accent; }
    Input .input--placeholder { color: $alpha-subtle; }
    Input .input--cursor { background: $alpha-accent; color: $alpha-on_accent; text-style: none; }
    Input .input--selection { background: $alpha-selected; color: $alpha-ink; }
    .hint { height: auto; color: $alpha-subtle; }
    ModalScreen { align: center middle; background: $alpha-paper 72%; }
    #new-dialog, #branch-dialog, #theme-dialog, #help-dialog, #eval-detail-dialog {
        width: 78; max-width: 96%; height: auto; max-height: 92%;
        border: round $alpha-line; background: $alpha-surface; padding: 1 2;
    }
    #theme-dialog { width: 57; }
    #new-title, #branch-title, #theme-title, #eval-detail-title {
        text-style: bold; color: $alpha-accent; margin-bottom: 1;
    }
    .field-label { color: $alpha-muted; margin-top: 1; }
    #new-error, #branch-error { color: $alpha-error; height: auto; }
    #new-actions, #branch-actions { height: auto; margin-top: 1; }
    Button { margin-right: 1; background: $alpha-tool; color: $alpha-ink; border: none; }
    Button.-primary { background: $alpha-selected; color: $alpha-ink; border: none; }
    Button:focus, Button.-primary:focus { background: $alpha-accent; color: $alpha-on_accent; }
    ModalScreen .hint { margin-top: 1; }
    #branch-list, #theme-list, #help-text, #eval-detail-text { color: $alpha-ink; }
    #help-hint { dock: bottom; padding: 0 2; }
    #eval-overlay-dialog {
        width: 78; max-width: 96%; height: 92%;
        border: round $alpha-line; background: $alpha-surface; padding: 1 2;
    }
    #eval-overlay-scroll { height: 1fr; }
    #eval-overlay-message { height: auto; color: $alpha-warning; }
    """

    def __init__(
        self,
        controller: controller_module.TuiController,
        *,
        store: Path,
        ui_theme: theme.Theme,
        theme_choice: str | None = None,
        prefs_path: Path | None = None,
        env: dict[str, str] | None = None,
        tail_turns: int = 20,
    ):
        self.ui_theme = ui_theme
        super().__init__()
        self.controller = controller
        self.store_display = str(store)
        self.theme_choice = getattr(ui_theme, "name", None) if theme_choice is None else theme_choice
        self.prefs_path = prefs_path
        self.env = env
        self.tail_turns = max(1, int(tail_turns))
        self.title = "AlphaX 研究会话"

    def get_css_variables(self) -> dict[str, str]:
        variables = super().get_css_variables()
        for role, color in self.ui_theme.colors.items():
            variables[f"alpha-{role}"] = color
        return variables

    def on_mount(self) -> None:
        self.set_interval(0.05, self._poll_controller)
        if self.controller.current_session_id:
            self.push_screen(SessionScreen())
        else:
            self.push_screen(HomeScreen())

    def _poll_controller(self) -> None:
        events = self.controller.poll_events()
        if not events:
            return
        for screen in reversed(self.screen_stack):
            handler = getattr(screen, "handle_controller_events", None)
            if handler is not None:
                handler(events)
                break

    def open_session(self, session_id: str) -> None:
        try:
            self.controller.open_session(session_id)
        except Exception as error:  # noqa: BLE001 - surfaced on the current screen
            screen = self.screen
            if hasattr(screen, "message"):
                screen.message = str(error)
                update = getattr(screen, "_update_status", None)
                if update:
                    update()
            return
        self.switch_screen(SessionScreen())

    def show_home(self) -> None:
        self.switch_screen(HomeScreen())

    def on_unmount(self) -> None:
        try:
            self.controller.close(2.0)
        except Exception:  # noqa: BLE001 - never block terminal cleanup
            pass


def _resolve_theme(theme_arg: str | None, env: dict[str, str]) -> tuple[theme.Theme, dict]:
    preferences = prefs.load_prefs(env=env)
    pref = preferences.get("theme") or "alpha-night"
    preference = theme_arg or env.get("ALPHAX_TUI_THEME") or pref
    if preference != "auto" and preference not in theme.THEMES:
        raise ValueError(f"Unknown TUI theme: {preference}")
    background = theme.detect_background() if preference == "auto" else None
    resolved = theme.resolve_theme(preference, env=env, background=background)
    return resolved, preferences


def run_tui(*, store, session_id=None, branch_id=None, theme_name=None) -> int:
    env = dict(os.environ)
    if not theme.interactive_supported(env):
        if theme.no_color_active(env):
            print(
                "Interactive TUI is unavailable when NO_COLOR is set. "
                "Unset NO_COLOR (or use the non-interactive CLI commands).",
                file=sys.stderr,
            )
        else:
            print("Interactive TUI requires an ANSI-capable terminal (TERM=dumb is not supported).", file=sys.stderr)
        return 2
    if branch_id and not session_id:
        print("Use --branch together with --session.", file=sys.stderr)
        return 2
    try:
        ui_theme, preferences = _resolve_theme(theme_name, env)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    try:
        controller = controller_module.TuiController(Path(store))
    except Exception as error:  # noqa: BLE001 - CLI error without leaving half-open state
        print(f"Unable to open research session store: {error}", file=sys.stderr)
        return 2
    if session_id:
        try:
            controller.open_session(session_id, branch_id)
        except Exception as error:  # noqa: BLE001 - CLI error before entering terminal mode
            print(str(error), file=sys.stderr)
            controller.close(0.1)
            return 2
    app = AlphaXTuiApp(
        controller,
        store=Path(store),
        ui_theme=ui_theme,
        theme_choice=theme_name or env.get("ALPHAX_TUI_THEME") or preferences.get("theme"),
        prefs_path=prefs.prefs_path(env),
        env=env,
    )
    previous_handler = None
    if threading.current_thread() is threading.main_thread():
        def _terminate(signum, _frame):
            app.exit(return_code=128 + signum)

        try:
            previous_handler = signal.signal(signal.SIGTERM, _terminate)
        except (ValueError, OSError, AttributeError):
            previous_handler = None
    try:
        result = app.run()
    except KeyboardInterrupt:
        return 130
    finally:
        if previous_handler is not None:
            try:
                signal.signal(signal.SIGTERM, previous_handler)
            except (ValueError, OSError):
                pass
        controller.close(2.0)
    if app.return_code is not None:
        return app.return_code
    return result if isinstance(result, int) else 0
