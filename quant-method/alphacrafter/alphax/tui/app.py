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


class PromptInput(TextArea):
    class Submitted(Message):
        def __init__(self, value: str):
            super().__init__()
            self.value = value

    async def _on_key(self, event: events.Key) -> None:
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
        await super()._on_key(event)


class HomeScreen(Screen):
    BINDINGS = [
        Binding("up", "move_selection(-1)", show=False, priority=True),
        Binding("down", "move_selection(1)", show=False, priority=True),
    ]

    def __init__(self):
        super().__init__()
        self.rows: list[dict] = []
        self.selected = 0
        self.message = ""

    def compose(self) -> ComposeResult:
        yield Static(id="home-header", markup=False)
        yield FilterInput(placeholder="筛选会话（输入即筛选；Enter 打开，n 新建，q 退出）", id="session-filter")
        yield VerticalScroll(Static(id="session-list", markup=False), id="home-scroll")
        yield Static(id="home-status", markup=False)

    def on_mount(self) -> None:
        self.query_one("#home-header", Static).update(
            f"α AlphaX 研究会话\n存储：{self.app.store_display}"
        )
        self.reload_rows()
        self.query_one("#session-filter", FilterInput).focus()
        self._update_status()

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
            detail + "\nEnter 打开 · n 新建 · 输入筛选 · q 退出"
        )

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "session-filter":
            self.selected = 0
            self.reload_rows()

    def on_filter_input_new_session(self, _event: FilterInput.NewSession) -> None:
        self.app.push_screen(NewSessionScreen(), callback=self._new_session_done)

    def on_filter_input_quit_request(self, _event: FilterInput.QuitRequest) -> None:
        self.app.exit()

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
        with VerticalScroll(id="new-dialog"):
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


class SessionScreen(Screen):
    BINDINGS = [
        Binding("escape", "cancel_if_running", show=False, priority=True),
        Binding("ctrl+c", "ctrl_c", show=False, priority=True),
        Binding("ctrl+d", "ctrl_d", show=False, priority=True),
    ]

    def __init__(self):
        super().__init__()
        self.live: view.LiveTurn | None = None
        self.message: str | None = None
        self._exit_armed = False

    def compose(self) -> ComposeResult:
        yield Static(id="session-header", markup=False)
        with VerticalScroll(id="transcript-scroll"):
            yield Static(id="transcript", markup=False)
            yield Static(id="live-turn", markup=False)
        yield Static(id="message-line", markup=False)
        yield PromptInput(id="prompt-input", placeholder="输入研究问题；Enter 发送，Shift+Enter / Ctrl+J 换行")
        yield Static("? 帮助 · Enter 发送 · Ctrl+C 取消/清空 · Esc 取消运行", classes="hint")
        yield Static(id="status-line", markup=False)

    def on_mount(self) -> None:
        self._render_header()
        self._render_transcript()
        self._render_live()
        self._update_status()
        self.query_one("#prompt-input", PromptInput).focus()

    def _render_header(self) -> None:
        show = self.app.controller.show or {}
        scope = show.get("scope") or {}
        model = show.get("model") or {}
        branch = view.branch_label(show.get("branch") or {}) if show else "main"
        session_id = show.get("id", "")
        self.query_one("#session-header", Static).update(
            f"α AlphaX · {scope.get('universe', '')} · as_of {scope.get('as_of', '')}\n"
            f"分支 {branch} · 模型 {model.get('name', '')} · 会话 {session_id[:12]}"
        )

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
            text = "\n\n".join(self._format_turn(turn) for turn in turns)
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
        if live.text:
            lines.append(f"助手：{live.text}")
        for tool in live.tools:
            lines.append(f"  [工具] {tool.name} · {tool.status}")
        for compaction in live.compactions:
            lines.append(
                f"  [上下文压缩] 覆盖 {compaction.get('covered_turns')} 轮 · {compaction.get('mode')}"
            )
        widget.update("\n".join(lines))

    def _update_status(self) -> None:
        controller = self.app.controller
        columns = None
        try:
            columns = self.app.size.width
        except Exception:  # pragma: no cover - size is always present in running app
            pass
        message = self.message or controller.last_error
        self.query_one("#message-line", Static).update(message or "")
        self.query_one("#status-line", Static).update(view.status_line(
            controller.show,
            running=controller.running,
            cancelling=controller.cancelling,
            live=self.live,
            message=None,
            columns=columns,
        ))

    def _scroll_to_end(self) -> None:
        try:
            scroll = self.query_one("#transcript-scroll", VerticalScroll)
            scroll.scroll_end(animate=False)
        except Exception:  # pragma: no cover - best effort
            pass

    def on_prompt_input_submitted(self, event: PromptInput.Submitted) -> None:
        controller = self.app.controller
        if controller.running:
            self.message = "正在运行；按 Esc 或 Ctrl+C 取消当前轮次"
            self._update_status()
            return
        prompt = event.value.strip()
        if not prompt:
            return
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
            elif item.kind in ("evaluation_finished", "evaluation_failed"):
                if item.kind == "evaluation_failed":
                    self.message = item.error
                continue
        if finished:
            turns = view.project_turns(self.app.controller.show or {})
            live_prompt = self.live.prompt if self.live else None
            committed = any(turn.prompt == live_prompt and turn.status == self.live.status
                            for turn in turns[-1:]) if self.live else False
            if keep_failed_live and not committed:
                # Lock-busy or validation failure before a turn row existed.
                self._render_transcript()
            else:
                self.live = None
                self._render_transcript()
                self._render_live()
            self._update_status()
            self._scroll_to_end()
        elif stream_updated:
            self._render_live()
            self._update_status()
            self._scroll_to_end()

    def action_cancel_if_running(self) -> None:
        controller = self.app.controller
        if controller.running:
            controller.cancel()
            self.message = "正在取消…"
            self._update_status()
            self._render_live()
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
    #new-dialog {
        width: 78; max-width: 96%; height: auto; max-height: 92%;
        border: solid $alpha-accent; background: $alpha-surface; padding: 1 2;
    }
    #new-title { text-style: bold; color: $alpha-accent; }
    .field-label { color: $alpha-muted; margin-top: 1; }
    #new-error { color: $alpha-error; height: auto; margin-top: 1; }
    #new-actions { height: auto; margin-top: 1; }
    #new-actions Button { margin-right: 1; }
    """

    def __init__(
        self,
        controller: controller_module.TuiController,
        *,
        store: Path,
        ui_theme: theme.Theme,
        prefs_path: Path | None = None,
        env: dict[str, str] | None = None,
    ):
        self.ui_theme = ui_theme
        super().__init__()
        self.controller = controller
        self.store_display = str(store)
        self.prefs_path = prefs_path
        self.env = env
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
        handler = getattr(self.screen, "handle_controller_events", None)
        if handler is not None:
            handler(events)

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
        self.push_screen(SessionScreen())

    def on_unmount(self) -> None:
        try:
            self.controller.close(2.0)
        except Exception:  # noqa: BLE001 - never block terminal cleanup
            pass


def _resolve_theme(theme_arg: str | None, env: dict[str, str]) -> tuple[theme.Theme, dict]:
    preferences = prefs.load_prefs(env=env)
    preference = theme_arg or env.get("ALPHAX_TUI_THEME") or preferences.get("theme") or "alpha-night"
    if preference != "auto" and preference not in theme.THEMES:
        raise ValueError(f"Unknown TUI theme: {preference}")
    background = theme.detect_background() if preference == "auto" else None
    return theme.resolve_theme(preference, env=env, background=background), preferences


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
        ui_theme, _preferences = _resolve_theme(theme_name, env)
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
