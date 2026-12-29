"""Register deterministic, training-only local factor searches."""

from __future__ import annotations

from collections import Counter
import json

from .confirmation_windows import pending_confirmation
from .factor_dsl import (
    EXPRESSION_OPS, MAX_EXPRESSION_DEPTH, MAX_ROLLING_WINDOW, MIN_ROLLING_WINDOW,
    canonical_expression, expression_features,
)
from .holdout_firewall import check_scope_window, require_authoritative_store
from .miner_memory import digest, encode, utc_now
from .research_experiments import build_scope_snapshot, code_version_snapshot

MAX_NODES = 15
EXPANSION_ROUNDS = 3


def children(node):
    if "input" in node:
        return [node["input"]]
    return node.get("inputs", [])


def nodes(node, depth=0):
    yield node, depth
    for child in children(node):
        yield from nodes(child, depth + 1)


def complexity(expression):
    tree = list(nodes(expression))
    return {
        "nodes": len(tree),
        "operators": sum(node["op"] != "feature" for node, _ in tree),
        "depth": max(depth for _, depth in tree),
        "max_window": max((node.get("window", 0) for node, _ in tree), default=0),
    }


def expression_identity(expression):
    """Commutative search identity without changing registered AST fingerprints."""
    node = dict(expression)
    if "input" in node:
        node["input"] = expression_identity(node["input"])
    if "inputs" in node:
        inputs = [expression_identity(child) for child in node["inputs"]]
        node["inputs"] = sorted(inputs, key=encode) if node["op"] in {"sum", "product"} else inputs
    return node


def search_expression(raw, direction):
    expression = canonical_expression(raw, direction["fields"])
    operators = {node["op"] for node, _ in nodes(expression)} - {"feature"}
    windows = {node["window"] for node, _ in nodes(expression) if "window" in node}
    if operators - set(direction["operators"]) or windows - set(direction["windows"]):
        raise ValueError("Expression is outside the direction's operator or window list")
    if complexity(expression)["nodes"] > MAX_NODES:
        raise ValueError("Expression exceeds the local search node limit")
    missing = set(direction.get("required_fields", [])) - set(expression_features(expression))
    if missing:
        raise ValueError("Missing hypothesis fields: " + ", ".join(sorted(missing)))
    return expression


def _direction_config(raw, available):
    fields = {"id", "hypothesis", "seeds", "fields", "operators", "windows"}
    if not isinstance(raw, dict) or not fields <= raw.keys() or raw.keys() - fields - {"required_fields", "expected_sign"}:
        raise ValueError("Each direction needs id, hypothesis, seeds, fields, operators and windows")
    for name in ("id", "hypothesis"):
        if not isinstance(raw[name], str) or not raw[name].strip():
            raise ValueError(f"Direction {name} must be non-empty text")
    allowed = {}
    for name, values in (("fields", available), ("operators", EXPRESSION_OPS)):
        specified = raw[name]
        if (not isinstance(specified, list)
                or any(not isinstance(item, str) or item not in values for item in specified)):
            raise ValueError(f"Direction {name} must use the registered fields or DSL operators")
        allowed[name] = sorted(set(specified))
    windows = raw["windows"]
    if (not isinstance(windows, list) or any(type(item) is not int or
            not MIN_ROLLING_WINDOW <= item <= MAX_ROLLING_WINDOW for item in windows)):
        raise ValueError("Direction windows must be valid DSL lookbacks")
    if not isinstance(raw["seeds"], list) or not raw["seeds"] or not allowed["fields"]:
        raise ValueError("Each direction needs at least one seed and one approved field")
    normalized = {**raw, **allowed, "id": raw["id"].strip(), "hypothesis": raw["hypothesis"].strip(),
                  "windows": sorted(set(windows))}
    if "required_fields" in raw:
        required = raw["required_fields"]
        if not isinstance(required, list) or any(field not in allowed["fields"] for field in required):
            raise ValueError("required_fields must be a list of approved fields")
        normalized["required_fields"] = sorted(set(required))
    if "expected_sign" in raw and (type(raw["expected_sign"]) is not int or raw["expected_sign"] not in (-1, 1)):
        raise ValueError("expected_sign must be 1 or -1 for raw one-day Rank IC")
    normalized["seeds"] = [search_expression(seed, normalized) for seed in raw["seeds"]]
    return normalized


def _config(raw, available):
    if not isinstance(raw, dict) or not {"directions"} <= raw.keys() or raw.keys() - {
        "directions", "reference_factors", "budget", "folds", "shortlist_size", "scheduler", "cost_rate",
    }:
        raise ValueError("Search config needs directions and optional reference_factors, budget, folds, shortlist_size")
    if not isinstance(raw["directions"], list) or not raw["directions"]:
        raise ValueError("Register at least one search direction")
    directions = [_direction_config(item, available) for item in raw["directions"]]
    if len({item["id"] for item in directions}) != len(directions):
        raise ValueError("Search direction IDs must be unique")
    options = {name: raw.get(name, default) for name, default in
               (("budget", 48), ("folds", 3), ("shortlist_size", 6))}
    for name, minimum in (("budget", len(directions)), ("folds", 2), ("shortlist_size", 1)):
        if type(options[name]) is not int or options[name] < minimum:
            raise ValueError(f"{name} must be an integer of at least {minimum}")
    scheduler = raw.get("scheduler", "feedback")
    if scheduler not in ("feedback", "round_robin", "ucb"):
        raise ValueError("scheduler must be feedback, round_robin or ucb")
    options["scheduler"] = scheduler
    if scheduler == "ucb" or "cost_rate" in raw:
        rate = raw.get("cost_rate", .0001)
        if type(rate) not in (int, float) or not 0 <= rate <= .05:
            raise ValueError("Search cost_rate must be in [0, .05]")
        options["cost_rate"] = rate
    references = {}
    reference_factors = raw.get("reference_factors", [])
    if not isinstance(reference_factors, list):
        raise ValueError("reference_factors must be a list")
    for item in reference_factors:
        if (not isinstance(item, dict) or set(item) != {"id", "expression"} or not isinstance(item["id"], str)
                or not item["id"].strip() or item["id"].strip() in references):
            raise ValueError("Reference factors need unique IDs and expression ASTs")
        references[item["id"].strip()] = canonical_expression(item["expression"], available)
    return options | {"directions": directions, "reference_factors": references,
                      "expansion_rounds": EXPANSION_ROUNDS, "max_nodes": MAX_NODES,
                      "max_depth": MAX_EXPRESSION_DEPTH}


def search_window(db, scope):
    check_scope_window(db, scope)
    start, end = scope["windows"]["train"]
    identity = {"market": scope["market"], "universe": scope["universe"],
                "panel_sha256": scope["inputs"]["panel"]["sha256"]}
    if pending_confirmation(db, identity, start, end):
        raise ValueError("Search training overlaps a pending confirmation window")
    return start, end, identity


def register_search(sessions, session_id, config):
    require_authoritative_store(sessions.root)
    scope = build_scope_snapshot(sessions.session(session_id)["scope"])
    code = code_version_snapshot(exclude_paths=(sessions.root,))
    if not code:
        raise ValueError("A pinned code version is required")
    manifest = {"version": 1, "session_id": session_id, "scope": scope, "code_version": code,
                "config": _config(config, scope["features"])}
    identifier = digest(manifest)
    with sessions._db() as db:
        db.execute("BEGIN IMMEDIATE")
        start, end, identity = search_window(db, scope)
        db.execute("""
            INSERT OR IGNORE INTO factor_search_runs(id,session_id,market,universe,panel_sha256,window_start,
                window_end,manifest_json,registered_at) VALUES(?,?,?,?,?,?,?,?,?)
        """, (identifier, session_id, identity["market"], identity["universe"], identity["panel_sha256"],
              start, end, encode(manifest), utc_now()))
    return show_search(sessions, identifier, session_id=session_id)


def read_search(db, identifier, session_id=None):
    row = db.execute("SELECT * FROM factor_search_runs WHERE id=?", (identifier,)).fetchone()
    if row is None or (session_id is not None and row["session_id"] != session_id):
        raise ValueError("Unknown factor search for this scope")
    manifest = json.loads(row["manifest_json"])
    if digest(manifest) != identifier:
        raise ValueError("Frozen factor search protocol changed")
    return row, manifest


def attempts(db, identifier):
    return [json.loads(row["payload_json"]) for row in db.execute(
        "SELECT payload_json FROM factor_search_attempts WHERE run_id=? ORDER BY slot", (identifier,),
    )]


def show_search(sessions, identifier, *, session_id=None, full=False):
    with sessions._db() as db:
        row, manifest = read_search(db, identifier, session_id)
        check_scope_window(db, manifest["scope"])
        report = json.loads(row["report_json"]) if row["report_json"] else None
        if report is not None and digest(report) != row["report_sha256"]:
            raise ValueError("Factor search report changed")
        ledger = attempts(db, identifier) if full or report is None else None
        if full and report is not None and digest(ledger) != report["attempts_sha256"]:
            raise ValueError("Factor search attempts changed")
        result = {"search_id": identifier, "status": row["status"], "attempted": len(ledger) if ledger is not None
                  else report["attempted"], "budget": manifest["config"]["budget"]}
        if report:
            result.update({"shortlist": report["shortlist"] if full else report["shortlist"][:6],
                           "directions": report["directions"]})
        else:
            progress = {item["id"]: Counter() for item in manifest["config"]["directions"]}
            for entry in ledger:
                progress[entry["direction_id"]]["attempts"] += 1
                progress[entry["direction_id"]][entry.get("reason", entry["outcome"])] += 1
            result.update({"shortlist": [], "directions": dict(progress)})
        if full:
            result.update({"protocol": manifest, "report": report, "attempts": ledger,
                           "report_sha256": row["report_sha256"]})
        return result
