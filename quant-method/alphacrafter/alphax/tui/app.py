"""Textual application for browsing and continuing research sessions."""

from __future__ import annotations

import os
from pathlib import Path
import signal
import sys
import threading

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Input, Static, TextArea

from . import controller as controller_module
from . import layout, prefs, theme, view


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
    ("alpha-night", "alpha-night · 夜间"),
    ("alpha-day", "alpha-day · 日间"),
    ("ansi", "ansi · 16 色回退"),
    ("auto", "auto · 自动探测背景（失败回落夜间）"),
)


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
        yield FilterInput(placeholder="筛选会话（输入即筛选；Enter 打开，n 新建，q 退出，? 帮助）", id="session-filter")
        yield VerticalScroll(Static(id="session-list", markup=False), id="home-scroll", can_focus=False)
        yield Static(id="home-status", markup=False)

    def on_mount(self) -> None:
        self.query_one("#home-header", Static).update(
            f"α AlphaX 研究会话\n存储：{self.app.store_display}"
        )
        self.reload_rows()
        self.query_one("#session-filter", FilterInput).focus()
        self._update_status()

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
        list_widget = self.query_one("#session-list", Static)
        if not self.rows:
            list_widget.update("暂无研究会话\n按 n 新建会话；输入文字筛选")
        else:
            lines = []
            for index, row in enumerate(self.rows):
                marker = "› " if index == self.selected else "  "
                lines.append(f"{marker}{row['label']}\n    {row['detail']}")
            list_widget.update("\n".join(lines))
        self._update_status()

    def _update_status(self) -> None:
        detail = f"{len(self.rows)} 个会话"
        if self.message:
            detail = f"{detail} · {self.message}"
        self.query_one("#home-status", Static).update(
            detail + "\nEnter 打开 · n 新建 · 输入筛选 · ? 帮助 · q 退出"
        )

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
        self.reload_rows()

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
        lines = []
        for index, (name, label) in enumerate(THEME_OPTIONS):
            marker = "› " if index == self.selected else "  "
            current = " · 当前" if name == getattr(self.app, "theme_choice", None) else ""
            lines.append(f"{marker}{label}{current}")
        self.query_one("#theme-list", Static).update("\n".join(lines))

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
        lines = []
        for index, branch in enumerate(self.branches):
            marker = "› " if index == self.selected else "  "
            label = view.branch_label(branch)
            current = " · 当前" if branch.get("id") == current_id else ""
            lines.append(f"{marker}{label} ({branch.get('id', '')[:8]}) · head {branch.get('head_turn_id')}{current}")
        self.query_one("#branch-list", Static).update("\n".join(lines))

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
    lines = [f"{marker}{card.evaluation_id[:12]} · {card.status} · 尝试 {card.attempts}"]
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
            f"   {horizon}：对照 IC {_metric(control.get('rank_ic'))} · "
            f"变体 IC {_metric(variant.get('rank_ic'))} · 差 {_metric(delta.get('rank_ic'))} · "
            f"配对 {item['paired_rows']}"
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

    def render_text(self) -> str:
        if not self.cards:
            return self.empty_text
        lines = [f"配对评估 ({len(self.cards)})"]
        for index, card in enumerate(self.cards):
            lines.append(format_evaluation_card(card, selected=index == self.selected))
        lines.append("↑/↓ 选择 · Enter 启动/重试或查看详情 · Esc 返回")
        return "\n".join(lines)

    def action_move(self, delta: int) -> None:
        if not self.cards:
            return
        self.selected = (self.selected + delta) % len(self.cards)
        self.update(self.render_text())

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
            yield Static("配对评估", id="eval-overlay-title")
            yield EvaluationPanel(id="eval-overlay-panel", empty_text="暂无配对评估")
            yield Static("", id="eval-overlay-message")
            yield Static("↑/↓ 选择 · Enter 启动/重试或查看详情 · Esc / Ctrl+B 关闭", classes="hint")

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

    def compose(self) -> ComposeResult:
        yield Static("终端窗口过小，请放大窗口（至少 32 列）", id="too-small", markup=False)
        yield Static(id="session-header", markup=False)
        with Horizontal(id="session-body"):
            with Vertical(id="chat-column"):
                with VerticalScroll(id="transcript-scroll", can_focus=False):
                    yield Static(id="transcript", markup=False)
                    yield Static(id="live-turn", markup=False)
                yield Static(id="message-line", markup=False)
                yield PromptInput(
                    id="prompt-input",
                    placeholder="输入研究问题；Enter 发送，Shift+Enter / Ctrl+J 换行；/help 查看命令",
                )
                yield Static("? 帮助 · Enter 发送 · Tab 分支 · Ctrl+B 评估 · Ctrl+C 取消/清空", classes="hint")
            yield Static("", id="column-divider")
            yield EvaluationPanel(id="eval-sidebar")
        yield Static(id="status-line", markup=False)

    def on_mount(self) -> None:
        self.tail_turns = max(1, int(getattr(self.app, "tail_turns", 20)))
        self.visible_turns = self.tail_turns
        try:
            saved = prefs.load_prefs(self.app.prefs_path, self.app.env)
            self.sidebar_open = bool(saved.get("sidebar_open", True))
        except Exception:  # pragma: no cover - default remains enabled
            self.sidebar_open = True
        self._reload_session_view()
        self._apply_layout()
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
        if info.show_secondary:
            text = (
                f"α AlphaX · {scope.get('universe', '')} · as_of {scope.get('as_of', '')}\n"
                f"分支 {branch} · 模型 {model.get('name', '')} · 会话 {session_id[:12]}"
            )
        else:
            text = f"{scope.get('universe', '')} · {scope.get('as_of', '')}\n分支 {branch}"
        content_width = max(1, columns - 4)
        text = "\n".join(layout.truncate_display(line, content_width) for line in text.splitlines())
        self.query_one("#session-header", Static).update(text)

    @staticmethod
    def _detail_text(value: str, limit: int = 1200) -> str:
        clipped = value if len(value) <= limit else value[:limit] + "…（已折叠）"
        return clipped.replace("\n", "\n      ")

    def _format_turn(self, turn: view.TurnView) -> str:
        lines = [f"# 轮次 {turn.turn_id} · {turn.status}"]
        if turn.reason:
            lines.append(f"  原因：{turn.reason}")
        lines.append(f"用户：{turn.prompt}")
        if turn.answer is not None:
            lines.append(f"助手：{turn.answer}")
        elif turn.status != "completed":
            lines.append("助手：（无完整回复）")
        for tool in turn.tools:
            lines.append(f"  [工具] {tool.name} · {tool.status}")
            if self.expanded_tools:
                if tool.arguments:
                    lines.append("    参数：" + self._detail_text(tool.arguments))
                if tool.output:
                    lines.append("    输出：" + self._detail_text(tool.output))
        for compaction in turn.compactions:
            lines.append(
                f"  [上下文压缩] 覆盖 {compaction.get('covered_turns')} 轮 · {compaction.get('mode')}"
            )
        return "\n".join(lines)

    def _render_transcript(self) -> None:
        turns = view.project_turns(self.app.controller.show or {})
        if not turns:
            text = "还没有研究轮次。输入问题后按 Enter 发送。"
        else:
            hidden = max(0, len(turns) - self.visible_turns)
            visible = turns[hidden:]
            parts = []
            if hidden:
                parts.append(f"… 已折叠 {hidden} 个更早轮次，按 Ctrl+E 加载更早轮次 …")
            parts.extend(self._format_turn(turn) for turn in visible)
            text = "\n\n".join(parts)
        self.query_one("#transcript", Static).update(text)

    def _render_live(self) -> None:
        widget = self.query_one("#live-turn", Static)
        live = self.live
        if live is None:
            widget.update("")
            return
        state = "正在取消…" if (live.status == "running" and self.app.controller.cancelling) else live.status
        lines = [f"# 当前轮次 · {state}"]
        if live.reason:
            lines.append(f"原因：{live.reason}")
        lines.append(f"用户：{live.prompt}")
        live_text = live.text
        if len(live_text) > 20000:
            live_text = "…（较早流式文本已折叠）\n" + live_text[-20000:]
        if live_text:
            lines.append(f"助手：{live_text}")
        for tool in live.tools:
            lines.append(f"  [工具] {tool.name} · {tool.status}")
            if self.expanded_tools:
                if tool.arguments:
                    lines.append("    参数：" + self._detail_text(tool.arguments))
                if tool.output:
                    lines.append("    输出：" + self._detail_text(tool.output))
        for compaction in live.compactions:
            lines.append(
                f"  [上下文压缩] 覆盖 {compaction.get('covered_turns')} 轮 · {compaction.get('mode')}"
            )
        widget.update("\n".join(lines))

    def _render_evaluations(self) -> None:
        try:
            panel = self.query_one("#eval-sidebar", EvaluationPanel)
        except Exception:  # pragma: no cover
            return
        panel.set_cards(view.evaluation_cards(self.app.controller.show or {}))

    def _update_status(self) -> None:
        controller = self.app.controller
        columns = None
        try:
            columns = self.app.size.width
        except Exception:  # pragma: no cover
            pass
        message = self.message or controller.last_error
        self.query_one("#message-line", Static).update(message or "")
        self.query_one("#status-line", Static).update(view.status_line(
            controller.show,
            running=controller.running,
            cancelling=controller.cancelling,
            live=self.live,
            message=None,
            sidebar_open=self.sidebar_open and layout.can_split(columns or 0),
            columns=columns,
        ))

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
        if info.split is not None:
            chat.styles.width = info.split.chat
            panel.styles.width = info.split.panel
            panel.display = True
            divider.display = True
        else:
            chat.styles.width = "100%"
            panel.display = False
            divider.display = False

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
        if event.text_area.id == "prompt-input" and event.text_area.text.strip():
            self._exit_armed = False


class AlphaXTuiApp(App):
    CSS = """
    Screen { background: $alpha-paper; color: $alpha-ink; }
    #home-header, #session-header {
        height: auto; padding: 1 2; background: $alpha-surface;
        color: $alpha-ink; border-bottom: solid $alpha-line;
    }
    #session-filter { margin: 0 2; }
    #home-scroll { height: 1fr; margin: 1 2; border: solid $alpha-line; background: $alpha-surface; }
    #session-list { padding: 1 2; color: $alpha-ink; }
    #home-status, #status-line {
        height: auto; padding: 0 2; background: $alpha-surface; color: $alpha-muted;
        border-top: solid $alpha-line;
    }
    #too-small { display: none; padding: 2; color: $alpha-warning; }
    #session-body { height: 1fr; }
    #chat-column { width: 100%; height: 100%; }
    #column-divider { width: 1; height: 100%; background: $alpha-line; }
    #eval-sidebar {
        width: 36; height: 100%; padding: 1 1; border-left: solid $alpha-accent;
        background: $alpha-surface; color: $alpha-ink;
    }
    #eval-sidebar:focus { border-left: thick $alpha-accent; }
    #transcript-scroll { height: 1fr; margin: 1 2; border: solid $alpha-line; background: $alpha-surface; }
    #transcript, #live-turn { padding: 1 2; color: $alpha-ink; }
    #live-turn { color: $alpha-accent; }
    #message-line { height: auto; padding: 0 2; color: $alpha-warning; }
    #prompt-input {
        height: 5; margin: 0 2; border: solid $alpha-line; background: $alpha-surface; color: $alpha-ink;
    }
    #prompt-input:focus { border: solid $alpha-accent; }
    .hint { height: auto; padding: 0 2; color: $alpha-muted; }
    NewSessionScreen { align: center middle; background: $alpha-paper; }
    #new-dialog, #branch-dialog, #theme-dialog, #help-dialog, #eval-detail-dialog {
        width: 78; max-width: 96%; height: auto; max-height: 92%;
        border: solid $alpha-accent; background: $alpha-surface; padding: 1 2;
    }
    #new-title, #branch-title, #theme-title, #eval-detail-title, #eval-overlay-title {
        text-style: bold; color: $alpha-accent;
    }
    .field-label { color: $alpha-muted; margin-top: 1; }
    #new-error, #branch-error { color: $alpha-error; height: auto; margin-top: 1; }
    #new-actions, #branch-actions { height: auto; margin-top: 1; }
    #new-actions Button, #branch-actions Button { margin-right: 1; }
    #branch-list, #theme-list, #help-text, #eval-detail-text { color: $alpha-ink; }
    #help-hint { dock: bottom; }
    EvaluationScreen { background: $alpha-paper; }
    #eval-overlay-dialog { width: 100%; height: 100%; padding: 1 2; }
    #eval-overlay-panel {
        height: 1fr; border: solid $alpha-line; background: $alpha-surface;
        color: $alpha-ink; padding: 1;
    }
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
