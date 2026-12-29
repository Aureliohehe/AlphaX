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
from alphax.checkpoint import publish_json
from alphax.factor_search import register_search, show_search
from factor_pool_optimizer import FactorPoolOptimizer
from research_pair import evaluate_pair, prepare_scope
from research_protocol import ResearchProtocol
from holdout_runner import seal_holdout
from local_factor_search import run_search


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
    approve = commands.add_parser("approve-plan", help="Approve the active research plan revision")
    approve.add_argument("experiment_id")
    approve.add_argument("revision", type=int)
    freeze = commands.add_parser("freeze-validation", help="Preregister independent validation of an approved revision")
    freeze.add_argument("experiment_id")
    freeze.add_argument("revision", type=int)
    freeze.add_argument("--config", type=Path, required=True)
    family = commands.add_parser("freeze-validation-family", help="Preregister every confirmation test for a window")
    family.add_argument("--config", type=Path, required=True, help="JSON with policy and members")
    family_status = commands.add_parser("show-validation-family", help="Inspect every confirmation test and its ledger")
    family_status.add_argument("family_id")
    knowledge = commands.add_parser("lookup-knowledge", help="Look up prior evidence available to a research session")
    knowledge.add_argument("session_id")
    knowledge.add_argument("--keyword", action="append", default=[])
    knowledge.add_argument("--experiment")
    knowledge.add_argument("--revision", type=int)
    review = commands.add_parser("review-knowledge-link", help="Approve or reject an Agent-proposed relationship")
    review.add_argument("link_id")
    review.add_argument("decision", choices=("approve", "reject"))
    freeze_pool = commands.add_parser("freeze-factor-pool", help="Preregister a factor pool and all candidate additions")
    freeze_pool.add_argument("session_id")
    freeze_pool.add_argument("--config", type=Path, required=True)
    for command, help_text in (
        ("confirm-factor-pool", "Run the registered matched-sample comparisons"),
        ("show-factor-pool", "Read the registered pool protocol and report"),
    ):
        pool = commands.add_parser(command, help=help_text)
        pool.add_argument("pool_run_id")
    feedback = commands.add_parser("model-feedback", help="Export one model/candidate diagnostic for Miner")
    feedback.add_argument("pool_run_id")
    feedback.add_argument("--model", required=True)
    feedback.add_argument("--candidate", required=True)
    local_search = commands.add_parser("register-factor-search", help="Register hypotheses for a local factor search")
    local_search.add_argument("session_id")
    local_search.add_argument("--config", type=Path, required=True)
    for command, help_text in (
        ("run-factor-search", "Run or resume the registered local search"),
        ("show-factor-search", "Inspect the full search ledger and shortlist"),
    ):
        search = commands.add_parser(command, help=help_text)
        search.add_argument("search_id")
    seal = commands.add_parser("seal-holdout", help="Reserve a window for the final evaluator")
    seal.add_argument("session_id")
    seal.add_argument("--panel", type=Path, required=True, help="Panel available to the final evaluator")
    seal.add_argument("--start", required=True)
    seal.add_argument("--end", required=True)
    seal.add_argument("--seen-through", required=True, help="Last date previously observed or used in research")
    for command, help_text in (
        ("validate-candidate", "Execute the frozen independent validation"),
        ("show-validation", "Inspect the frozen protocol and validation evidence"),
        ("promote-candidate", "Record promotion after passing independent validation"),
        ("export-candidate", "Export a promoted candidate for the batch pipeline"),
    ):
        validation = commands.add_parser(command, help=help_text)
        validation.add_argument("validation_id")
        if command == "export-candidate":
            validation.add_argument("--output", type=Path, required=True)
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
        elif args.command == "show":
            output = sessions.show(args.session_id, branch_id=args.branch)
        elif args.command == "approve-plan":
            output = sessions.approve_plan(args.experiment_id, args.revision)
        elif args.command == "lookup-knowledge":
            query = {"keywords": args.keyword}
            if args.experiment is not None or args.revision is not None:
                query["experiment"] = {"experiment_id": args.experiment, "revision": args.revision}
            output = sessions.lookup_research_knowledge(args.session_id, query)
        elif args.command == "review-knowledge-link":
            output = sessions.review_knowledge_link(args.link_id, args.decision)
        elif args.command == "freeze-factor-pool":
            config = json.loads(args.config.read_text(encoding="utf-8"))
            output = FactorPoolOptimizer(sessions).freeze(args.session_id, config)
        elif args.command == "confirm-factor-pool":
            output = FactorPoolOptimizer(sessions).run(args.pool_run_id)
        elif args.command == "show-factor-pool":
            output = FactorPoolOptimizer(sessions).show(args.pool_run_id)
        elif args.command == "model-feedback":
            output = FactorPoolOptimizer(sessions).miner_feedback(args.pool_run_id, args.model, args.candidate)
        elif args.command == "register-factor-search":
            config = json.loads(args.config.read_text(encoding="utf-8"))
            output = register_search(sessions, args.session_id, config)
        elif args.command == "run-factor-search":
            output = run_search(sessions, args.search_id)
        elif args.command == "show-factor-search":
            output = show_search(sessions, args.search_id, full=True)
        elif args.command == "seal-holdout":
            output = seal_holdout(sessions, args.session_id, args.panel, args.start, args.end, args.seen_through)
        else:
            protocol = ResearchProtocol(sessions)
            if args.command == "freeze-validation":
                config = json.loads(args.config.read_text(encoding="utf-8"))
                output = protocol.freeze(args.experiment_id, args.revision, config)
            elif args.command == "freeze-validation-family":
                config = json.loads(args.config.read_text(encoding="utf-8"))
                if not isinstance(config, dict) or not {"members", "policy"} <= set(config) or set(config) - {
                    "members", "policy", "development_attempts",
                }:
                    raise ValueError("Validation family config requires members and policy, with optional development_attempts")
                output = protocol.freeze_family(config["members"], config["policy"],
                                                development_attempts=config.get("development_attempts", []))
            elif args.command == "validate-candidate":
                output = protocol.validate(args.validation_id)
            elif args.command == "show-validation-family":
                output = protocol.show_family(args.family_id)
            elif args.command == "promote-candidate":
                output = protocol.promote(args.validation_id)
            elif args.command == "export-candidate":
                publish_json(args.output, protocol.candidate_bundle(args.validation_id))
                output = {"path": str(args.output), "validation_id": args.validation_id}
            else:
                output = protocol.show(args.validation_id)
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
