#!/usr/bin/env python3
"""Create, continue and inspect an AlphaX research session."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3

from alphax.research_session import ResearchSessions
from research_pair import evaluate_pair, prepare_scope


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, required=True, help="Directory for SQLite and experiment artifacts")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="Pin a new research scope")
    create.add_argument("--scope", type=Path, required=True, help="Scope JSON file; data paths are relative to it")
    create.add_argument("--model", default="deepseek-flash")
    create.add_argument("--base-url", default="", help="Custom Chat Completions base URL")
    send = commands.add_parser("send", help="Send a message to an existing session")
    send.add_argument("session_id")
    send.add_argument("--request-id", required=True)
    send.add_argument("--message", required=True)
    evaluate = commands.add_parser("evaluate", help="Execute or read a registered pair diagnostic")
    evaluate.add_argument("session_id")
    evaluate.add_argument("evaluation_id")
    show = commands.add_parser("show", help="Read the session, messages, tool events and experiments")
    show.add_argument("session_id")
    args = parser.parse_args()
    try:
        sessions = ResearchSessions(args.store)
        if args.command == "create":
            scope = prepare_scope(json.loads(args.scope.read_text(encoding="utf-8")), args.scope.resolve().parent)
            output = {"session_id": sessions.create(scope, {"name": args.model, "base_url": args.base_url})}
        elif args.command == "send":
            output = sessions.send(args.session_id, args.request_id, args.message)
        elif args.command == "evaluate":
            output = sessions.evaluate(args.session_id, args.evaluation_id, evaluate_pair)
        else:
            output = sessions.show(args.session_id)
    except (ValueError, OSError, sqlite3.Error) as error:
        parser.exit(2, f"{error}\n")
    except KeyboardInterrupt:
        parser.exit(130, "Evaluation interrupted\n")
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    return 1 if output.get("status") in {"failed", "interrupted", "cancelled", "timed_out", "budget_exhausted"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
