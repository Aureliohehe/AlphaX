#!/usr/bin/env python3
"""Create, continue and inspect an AlphaX research session."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

from alphax.research_session import ResearchSessions
from alphax.research_branches import MAIN_BRANCH
from research_pair import evaluate_pair, prepare_scope


def _run_ts_tui(args) -> int:
    repo_root = Path(__file__).resolve().parents[2]
    node = os.environ.get("ALPHAX_NODE") or shutil.which("node")
    if not node:
        print("AlphaX TUI requires Node.js ^22.19 || >=24. Install Node.js and retry.", file=sys.stderr)
        return 2
    cli = repo_root / "report" / "tui" / "dist" / "cli.js"
    if not cli.is_file():
        print(
            "AlphaX TUI is not built. Run: npm --prefix report/tui ci && npm --prefix report/tui run build",
            file=sys.stderr,
        )
        return 2
    command = [node, str(cli), "--store", str(args.store)]
    if args.prototype:
        command.append("--prototype")
    if args.session:
        command.extend(["--session", args.session])
    if args.branch:
        command.extend(["--branch", args.branch])
    if args.theme:
        command.extend(["--theme", args.theme])
    env = os.environ.copy()
    env["ALPHAX_PYTHON"] = sys.executable
    try:
        completed = subprocess.run(command, cwd=repo_root, env=env, check=False)
    except OSError as error:
        print(f"Unable to start AlphaX TUI: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return completed.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True, help="Directory for SQLite and experiment artifacts")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List research sessions in the store")
    create = commands.add_parser("create", help="Pin a new research scope")
    create.add_argument("--scope", type=Path, required=True, help="Scope JSON file; data paths are relative to it")
    create.add_argument("--model", default="deepseek-flash")
    create.add_argument("--base-url", default="", help="Custom Chat Completions base URL")
    send = commands.add_parser("send", help="Send a message to an existing session")
    send.add_argument("session_id")
    send.add_argument("--request-id", required=True)
    send.add_argument("--message", required=True)
    send.add_argument("--branch", default=MAIN_BRANCH)
    evaluate = commands.add_parser("evaluate", help="Execute or read a registered pair diagnostic")
    evaluate.add_argument("session_id")
    evaluate.add_argument("evaluation_id")
    show = commands.add_parser("show", help="Read the session, messages, tool events and experiments")
    show.add_argument("session_id")
    show.add_argument("--branch", default=MAIN_BRANCH)
    branches = commands.add_parser("branches", help="List branches in a session")
    branches.add_argument("session_id")
    fork = commands.add_parser("fork", help="Create a branch from a completed turn")
    fork.add_argument("session_id")
    fork.add_argument("--branch", default=MAIN_BRANCH, help="Source branch")
    fork.add_argument("--turn-id", type=int, required=True)
    fork.add_argument("--name")
    tui = commands.add_parser("tui", help="Open the interactive research session terminal interface")
    tui.add_argument("--prototype", action="store_true", help="Open the simulated Agent workspace")
    tui.add_argument("--session", help="Session ID to open after startup")
    tui.add_argument("--branch", help="Branch ID to open after startup")
    tui.add_argument("--theme", help="Theme name: alpha-night, alpha-day, ansi or auto")
    args = parser.parse_args()
    if args.command == "tui":
        return _run_ts_tui(args)
    try:
        sessions = ResearchSessions(args.store)
        if args.command == "list":
            output = [{
                "session_id": session["id"],
                "universe": session["scope"]["universe"],
                "as_of": session["scope"]["as_of"],
                "created_at": session["created_at"],
            } for session in sessions.list_sessions()]
        elif args.command == "create":
            scope = prepare_scope(json.loads(args.scope.read_text(encoding="utf-8")), args.scope.resolve().parent)
            output = {"session_id": sessions.create(scope, {"name": args.model, "base_url": args.base_url})}
        elif args.command == "send":
            output = sessions.send(args.session_id, args.request_id, args.message, branch_id=args.branch)
        elif args.command == "evaluate":
            output = sessions.evaluate(args.session_id, args.evaluation_id, evaluate_pair)
        elif args.command == "branches":
            output = {"branches": sessions.branches(args.session_id)}
        elif args.command == "fork":
            output = sessions.fork(args.session_id, args.branch, args.turn_id, args.name)
        else:
            output = sessions.show(args.session_id, branch_id=args.branch)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.exit(2, f"{error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Evaluation interrupted\n")
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    return 1 if isinstance(output, dict) and output.get("status") in {
        "failed", "interrupted", "cancelled", "timed_out", "budget_exhausted",
    } else 0


if __name__ == "__main__":
    raise SystemExit(main())
