"""Textual styles with dsh-TUI's Mist Blue roles from src/theme.ts."""

TRUECOLOR = {
    "canvas": "#151A23",
    "surface": "#1C2330",
    "elevated": "#252E3A",
    "text": "#E8E6E0",
    "secondary": "#AAB6C6",
    "muted": "#8D95A6",
    "rule": "#55606F",
    "accent": "#7DA1DE",
    "focus": "#ABC2EC",
    "selection": "#3B4A66",
    "selected-text": "#EDF4FF",
    "user": "#D77757",
    "code": "#C9D1D9",
    "running": "#9BBDE5",
    "success": "#82B89D",
    "warning": "#D8B270",
    "error": "#DA8A93",
    "add-bg": "#27392C",
    "del-bg": "#3E2A2C",
    "tool-exec": "#56B6C2",
    "tool-edit": "#E5C07B",
    "tool-read": "#82B8C7",
    "bar-system": "#22305F",
    "bar-prompt": "#2B3D78",
    "bar-assistant": "#344A92",
    "bar-thinking": "#4D6BFE",
    "bar-tools": "#5A7CFF",
    "bar-free": "#343945",
}

ANSI = dict.fromkeys(TRUECOLOR, "ansi_default") | {
    "muted": "ansi_white",
    "rule": "ansi_bright_black",
    "accent": "ansi_bright_cyan",
    "focus": "ansi_bright_cyan",
    "running": "ansi_bright_blue",
    "success": "ansi_green",
    "warning": "ansi_yellow",
    "error": "ansi_red",
    "tool-exec": "ansi_cyan",
    "tool-edit": "ansi_yellow",
    "tool-read": "ansi_white",
    "bar-system": "ansi_blue",
    "bar-prompt": "ansi_blue",
    "bar-assistant": "ansi_bright_blue",
    "bar-thinking": "ansi_cyan",
    "bar-tools": "ansi_bright_cyan",
    "bar-free": "ansi_default",
}

CSS = """
Screen {
    background: $craft-canvas; color: $craft-text;
}
#top, #bottom {
    width: 100%; height: 2; padding: 0 2; background: $craft-canvas;
}
#top { border-bottom: solid $craft-rule; }
#bottom { border-top: solid $craft-rule; }
#bottom-status { width: 1fr; height: 1; }
#exit-button {
    width: 10; min-width: 10; height: 1; margin-left: 1; padding: 0;
    border: none; background: $craft-surface; color: $craft-accent; text-style: bold;
}
#exit-button:hover, #exit-button:focus { background: $craft-selection; color: $craft-focus; }
Screen:ansi #exit-button:focus { text-style: reverse bold; }
#body { height: 1fr; }
#conversation { width: 1fr; height: 100%; }
#seam { width: 1; height: 100%; color: $craft-rule; }
#seam:hover, #seam.panel-focus { color: $craft-accent; }
VerticalScroll {
    scrollbar-size-vertical: 1; scrollbar-background: $craft-canvas;
    scrollbar-background-hover: $craft-canvas; scrollbar-background-active: $craft-canvas;
    scrollbar-color: $craft-rule; scrollbar-color-hover: $craft-accent;
}
#timeline { height: 1fr; padding: 0 2; }
#timeline-heading { height: 1; padding: 0 2; }
EventRow { height: auto; }
EventRow.major { margin-top: 1; }
.event-head { height: auto; padding: 0 0 0 2; }
EventRow.user .event-head { padding-left: 0; }
EventRow.tool-row .event-head { margin-left: 2; padding-left: 1; }
EventRow.expanded-tool { margin-top: 1; }
EventRow.expanded-tool .event-head { background: $craft-surface; }
EventRow.selected .event-head { background: $craft-selection; }
Screen:ansi EventRow.selected .event-head { text-style: reverse; }
.event-output {
    height: auto; margin: 0 0 0 2; padding: 0 1;
    background: $craft-surface; color: $craft-code;
}
.event-markdown {
    height: auto; margin: 0 0 0 2; padding: 0; background: $craft-canvas;
    color: $craft-text;
}
.event-markdown MarkdownParagraph { margin: 0; }
.event-markdown MarkdownFence { background: $craft-surface; }
.event-markdown MarkdownBlock > .code_inline { color: $craft-accent; background: $craft-surface; }
#panel { width: 35; height: 100%; background: $craft-canvas; }
#panel-tabs { height: 1; padding: 0 1; }
#rail-rule { height: 1; border-top: solid $craft-rule; }
#rail { height: 1fr; padding: 0 1; background: $craft-canvas; }
#rail-content { height: auto; }
#panel-hint { height: 2; border-top: solid $craft-rule; padding: 0 1; color: $craft-muted; }
#panel:focus-within #rail-rule, #panel:focus-within #panel-hint { border-top: solid $craft-accent; }
#composer { height: 3; margin: 0 2; background: $craft-canvas; }
.prompt-edge { height: 1; color: $craft-rule; }
#composer:focus-within .prompt-edge { color: $craft-accent; }
#prompt-row { height: 1fr; }
#composer-marker { width: 2; content-align: right top; color: $craft-accent; text-style: bold; }
#draft {
    border: none; background: $craft-canvas; color: $craft-text;
    scrollbar-size-vertical: 1; scrollbar-background: $craft-canvas; scrollbar-color: $craft-rule;
}
#context-strip { height: 1; margin: 0 2; }
#draft .text-area--cursor-line { background: transparent; }
#draft .text-area--placeholder { color: $craft-muted; }
#draft .text-area--cursor { background: $craft-focus; color: $craft-canvas; text-style: none; }
#draft .text-area--selection { background: $craft-selection; color: $craft-selected-text; }
Screen:ansi #draft .text-area--cursor { text-style: reverse; }
Screen:ansi #draft .text-area--selection { text-style: reverse; }
#suggestions {
    height: auto; max-height: 6; margin: 0 2; padding: 0 1;
    background: $craft-elevated; border-left: solid $craft-accent;
}
#notice { height: auto; max-height: 2; padding: 0 2; color: $craft-warning; }
ModalScreen { align: center middle; background: $craft-canvas 72%; }
#dialog {
    height: auto; max-height: 86%; width: 80; max-width: 94%;
    border: round $craft-rule; padding: 1 2; background: $craft-elevated;
}
#dialog.detail-dialog { height: 86%; }
#detail-body { height: 1fr; }
#dialog.detail-dialog.short, #dialog.short #detail-body { height: auto; }
#dialog.approval-dialog { width: 56; }
#dialog.approval-dialog.compact { padding: 1; }
#dialog-heading { margin-bottom: 1; color: $craft-accent; text-style: bold; }
#dialog-hint { margin-top: 1; color: $craft-muted; }
#decisions { height: auto; margin-top: 1; }
#decisions.stacked { layout: vertical; }
#decisions.stacked Button { margin-bottom: 1; }
#decisions Button {
    width: auto; min-width: 1; height: 1; padding: 0 1; margin-right: 1;
    border: none; background: $craft-surface; color: $craft-text;
}
#decisions.compact Button { padding: 0; margin-right: 0; }
#decisions Button:focus { background: $craft-selection; color: $craft-focus; text-style: bold; }
Screen:ansi #decisions Button:focus { text-style: reverse bold; }
"""
