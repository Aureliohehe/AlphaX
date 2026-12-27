"""Scoped research knowledge derived from immutable revisions and evidence."""

from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

from .factor_dsl import render_expression
from .holdout_firewall import assert_development_evidence, assert_development_window, check_shared_window
from .miner_memory import digest, utc_now


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS research_knowledge_links(
        id TEXT PRIMARY KEY,
        from_experiment TEXT NOT NULL, from_revision INTEGER NOT NULL,
        to_experiment TEXT NOT NULL, to_revision INTEGER NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('same_hypothesis', 'related_hypothesis')),
        proposed_at TEXT NOT NULL, proposed_by TEXT NOT NULL, reviewed_at TEXT,
        state TEXT NOT NULL CHECK(state IN ('pending', 'confirmed', 'rejected')),
        FOREIGN KEY(from_experiment, from_revision) REFERENCES experiment_plan_revisions(experiment_id, revision),
        FOREIGN KEY(to_experiment, to_revision) REFERENCES experiment_plan_revisions(experiment_id, revision)
    )""",
    """CREATE TABLE IF NOT EXISTS research_knowledge_publications(
        validation_id TEXT PRIMARY KEY REFERENCES candidate_validations(id),
        available_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS research_knowledge_attempts(
        session_id TEXT NOT NULL, evaluation_id TEXT NOT NULL, attempt INTEGER NOT NULL,
        started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
        PRIMARY KEY(session_id, evaluation_id, attempt),
        FOREIGN KEY(session_id, evaluation_id) REFERENCES evaluations(session_id, id)
    )""",
)


def backfill_knowledge(db):
    """Index legacy evidence at observation time, never at a guessed historical publication date."""
    now = utc_now()
    db.execute(
        """INSERT OR IGNORE INTO research_knowledge_publications
           SELECT id,? FROM candidate_validations WHERE report_sha256 IS NOT NULL""", (now,),
    )
    db.execute(
        """INSERT OR IGNORE INTO research_knowledge_attempts
           SELECT session_id,id,attempts,?,CASE WHEN status='running' THEN NULL ELSE ? END,status
           FROM evaluations WHERE attempts > 0""", (now, now),
    )


def record_attempt(db, session_id, evaluation_id, status):
    now = utc_now()
    if status == "running":
        db.execute(
            """UPDATE research_knowledge_attempts SET finished_at=?,status='interrupted'
               WHERE session_id=? AND evaluation_id=? AND finished_at IS NULL""",
            (now, session_id, evaluation_id),
        )
        db.execute(
            """INSERT INTO research_knowledge_attempts
               SELECT session_id,id,attempts,?,NULL,'running' FROM evaluations WHERE session_id=? AND id=?""",
            (now, session_id, evaluation_id),
        )
    elif status in {"failed", "interrupted", "completed", "cancelled"}:
        db.execute(
            """UPDATE research_knowledge_attempts SET finished_at=?, status=?
               WHERE session_id=? AND evaluation_id=? AND finished_at IS NULL""",
            (now, status, session_id, evaluation_id),
        )


def read_validation_report(root: Path, row) -> dict:
    if row["report_sha256"] is None:
        raise ValueError("Validation family is missing a completed member report")
    path = root / "candidate-validations" / row["id"] / "report.json"
    try:
        evidence = path.read_bytes()
    except OSError as error:
        raise ValueError("Independent validation report is missing or unreadable") from error
    if sha256(evidence).hexdigest() != row["report_sha256"]:
        raise ValueError("Independent validation report fingerprint changed")
    report = json.loads(evidence)
    if not isinstance(report, dict) or report.get("validation_id") != row["id"] or report.get("verdict") != row["verdict"]:
        raise ValueError("Independent validation report disagrees with the registered decision")
    assert_development_evidence(report, path)
    return report


_REVISIONS = """
    SELECT r.*,e.source_session_id,e.parent_experiment_id
    FROM experiment_plan_revisions r JOIN experiments e ON e.id=r.experiment_id
"""


def _ref(value):
    if (not isinstance(value, dict) or set(value) != {"experiment_id", "revision"}
            or not isinstance(value["experiment_id"], str) or not value["experiment_id"].strip()
            or type(value["revision"]) is not int or value["revision"] < 1):
        raise ValueError("Use experiment_id and a positive revision for each hypothesis")
    return value["experiment_id"], value["revision"]


def _identity(scope):
    return scope["market"], scope["universe"]


def _check_window(db, scope, window):
    panel = scope.get("inputs", {}).get("panel", {})
    identity = {"market": scope["market"], "universe": scope["universe"], "panel_sha256": panel.get("sha256", "")}
    assert_development_window(db, *window, **identity)
    check_shared_window(*window, **identity)


def propose_link(db, scope, proposal, session_id=None):
    if not isinstance(proposal, dict) or set(proposal) != {"source", "target", "kind"}:
        raise ValueError("A relationship needs source, target and kind")
    kind = proposal["kind"]
    if kind not in ("same_hypothesis", "related_hypothesis"):
        raise ValueError("Choose same_hypothesis or related_hypothesis")
    source, target = sorted((_ref(proposal["source"]), _ref(proposal["target"])))
    if source == target:
        raise ValueError("Link two different research revisions")
    for ref in (source, target):
        row = db.execute(_REVISIONS + " WHERE r.experiment_id=? AND r.revision=?", ref).fetchone()
        if row is None:
            raise ValueError("Research revision is unavailable in this scope")
        snapshot = json.loads(row["scope_snapshot_json"])
        if (_identity(snapshot) != _identity(scope) or snapshot["as_of"] > scope["as_of"]
                or (row["source_session_id"] != session_id and row["created_at"][:10] > scope["as_of"])):
            raise ValueError("Research revision is unavailable in this scope")
        _check_window(db, snapshot, (snapshot["train_start"], snapshot["as_of"]))
    identifier = digest([kind, source, target])
    db.execute(
        """INSERT OR IGNORE INTO research_knowledge_links
           VALUES(?,?,?,?,?,?,?,?,NULL,'pending')""",
        (identifier, *source, *target, kind, utc_now(), session_id or "operator"),
    )
    return dict(db.execute("SELECT * FROM research_knowledge_links WHERE id=?", (identifier,)).fetchone())


def review_link(db, link_id, decision):
    states = {"approve": "confirmed", "reject": "rejected"}
    if decision not in states:
        raise ValueError("Choose approve or reject")
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT * FROM research_knowledge_links WHERE id=?", (link_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown research knowledge relationship")
    if row["state"] == states[decision]:
        return dict(row)
    if row["state"] != "pending":
        raise ValueError("Research knowledge relationship has already been reviewed")
    db.execute("UPDATE research_knowledge_links SET state=?, reviewed_at=? WHERE id=?",
               (states[decision], utc_now(), link_id))
    return dict(db.execute("SELECT * FROM research_knowledge_links WHERE id=?", (link_id,)).fetchone())


def _key(row):
    return row["experiment_id"], row["revision"]


def _display(key):
    return {"experiment_id": key[0], "revision": key[1]}


def _visible_revisions(db, scope):
    result = {}
    for row in db.execute(_REVISIONS + """
        WHERE json_extract(r.scope_snapshot_json,'$.market')=?
          AND json_extract(r.scope_snapshot_json,'$.universe')=?
          AND json_extract(r.scope_snapshot_json,'$.as_of') <= ? AND substr(r.created_at,1,10) <= ?
        ORDER BY r.created_at DESC,r.experiment_id,r.revision DESC
    """, (*_identity(scope), scope["as_of"], scope["as_of"])):
        snapshot = json.loads(row["scope_snapshot_json"])
        try:
            _check_window(db, snapshot, (snapshot["train_start"], snapshot["as_of"]))
        except ValueError:
            continue
        result[_key(row)] = (row, json.loads(row["protocol_json"]), snapshot)
    return result


def _relationships(db, nodes, cutoff):
    same, related = defaultdict(set), defaultdict(set)
    for row in db.execute("""
        SELECT * FROM research_knowledge_links WHERE state='confirmed' AND substr(reviewed_at,1,10) <= ?
    """, (cutoff,)):
        first = row["from_experiment"], row["from_revision"]
        second = row["to_experiment"], row["to_revision"]
        if first in nodes and second in nodes:
            edges = same if row["kind"] == "same_hypothesis" else related
            edges[first].add(second)
            edges[second].add(first)
    return same, related


def _confirmation(db, root, row, node):
    plan, protocol, scope = node
    manifest = json.loads(row["protocol_json"])
    if (digest(manifest) != row["id"] or manifest.get("plan_fingerprint") != plan["plan_fingerprint"]
            or manifest.get("config_fingerprint") != plan["config_fingerprint"]
            or manifest.get("scope") != scope):
        return None
    window = [row["window_start"], row["window_end"]]
    try:
        _check_window(db, scope, window)
        report = read_validation_report(root, row)
    except (OSError, ValueError):
        return None
    policy = manifest["policy"]
    stats = report.get("statistical_validation", {})
    family_id = row["family_id"]
    delta = report.get("metrics", {}).get("variant_minus_control", {}).get("rank_ic")
    if family_id is None or stats.get("family_id") != family_id:
        relation = "exploratory"
    elif row["verdict"] == "passed":
        relation = "supports"
    elif row["verdict"] == "rejected" and delta is not None and delta < policy["min_delta_rank_ic"]:
        relation = "below_threshold"
    else:
        relation = "inconclusive"
    return {
        **_display(_key(row)), "validation_id": row["id"], "family_id": family_id,
        "relation": relation, "verdict": row["verdict"], "window": window, "available_at": row["available_at"],
        "horizon": policy["horizon"], "delta_rank_ic": delta, "minimum_effect": policy["min_delta_rank_ic"],
        "adjusted_p_value": stats.get("adjusted_p_value"), "report_sha256": row["report_sha256"],
        "decision_reasons": report.get("reasons", [])[:3],
        "falsification_criteria": protocol["falsification_criteria"][:300],
        "conditions": {"market": scope["market"], "universe": scope["universe"],
                       "target": report.get("metrics", {}).get("target")},
        "change": {role: render_expression(protocol[role]) for role in ("control", "variant")},
    }


def _family_is_intact(db, root, family_id, cutoff):
    row = db.execute("SELECT protocol_json FROM validation_families WHERE id=?", (family_id,)).fetchone()
    if row is None:
        return False
    family = json.loads(row["protocol_json"])
    members = db.execute("""
        SELECT v.*,p.available_at FROM validation_family_members m JOIN candidate_validations v ON v.id=m.validation_id
        LEFT JOIN research_knowledge_publications p ON p.validation_id=v.id WHERE m.family_id=?
    """, (family_id,)).fetchall()
    if (digest(family) != family_id or {member["id"] for member in members} != set(family["members"])
            or any(not member["available_at"] or member["available_at"][:10] > cutoff for member in members)):
        return False
    for member in members:
        try:
            stats = read_validation_report(root, member).get("statistical_validation", {})
        except (OSError, ValueError):
            return False
        if stats.get("family_id") != family_id or stats.get("family_size") != len(members):
            return False
    return True


def _replication(evidence):
    groups = defaultdict(list)
    for row in evidence:
        if row["relation"] == "supports":
            comparison = digest([row["change"], row["conditions"], row["horizon"], row["minimum_effect"]])
            groups[comparison].append(row)
    replicated = []
    for rows in groups.values():
        end = ""
        families = set()
        independent = []
        for row in sorted(rows, key=lambda item: tuple(reversed(item["window"]))):
            if row["family_id"] not in families and row["window"][0] > end:
                independent.append(row["validation_id"])
                families.add(row["family_id"])
                end = row["window"][1]
        if len(independent) >= 2:
            replicated.append({"relation": "reproduced_on_distinct_windows", "evidence_ids": independent[:6],
                               "independent_windows": len(independent)})
    return replicated[:4]


def _diagnostic(root, row, scope, protocol):
    path = root / "sessions" / row["session_id"] / "evaluations" / row["evaluation_id"] / "result.json"
    try:
        evidence = path.read_bytes()
        if sha256(evidence).hexdigest() != row["artifact_sha256"]:
            return None
        result = json.loads(evidence)
        assert_development_evidence(result, path)
    except (OSError, ValueError):
        return None
    if (not isinstance(result, dict) or result.get("evaluation_id") != row["evaluation_id"]
            or result.get("scope") != "training_only_diagnostic"
            or result.get("train_window") != scope["windows"]["train"]
            or result.get("pair") != {role: protocol[role] for role in ("control", "variant")}):
        return None
    return {"evaluation_id": row["evaluation_id"], "relation": "exploratory",
            "window": result["train_window"], "available_at": row["artifact_at"],
            "rank_ic_delta": {horizon: row["variant_minus_control"]["rank_ic"]
                              for horizon, row in result["horizons"].items()}}


def _budget(db, root, group, cutoff, nodes):
    attempts, diagnostics, development = {}, {}, {}
    for exp, revision in group:
        for row in db.execute("""
            SELECT k.*,a.created_at AS artifact_at,a.sha256 AS artifact_sha256,s.scope AS evaluation_scope
            FROM experiment_evidence e
            JOIN research_knowledge_attempts k ON k.session_id=e.session_id AND k.evaluation_id=e.evaluation_id
            JOIN sessions s ON s.id=k.session_id
            LEFT JOIN experiment_artifacts a ON a.experiment_id=e.experiment_id AND a.artifact_id=e.evaluation_id || '-result'
            WHERE e.experiment_id=? AND e.plan_revision=? AND substr(e.created_at,1,10) <= ?
              AND substr(k.started_at,1,10) <= ?
        """, (exp, revision, cutoff, cutoff)):
            scope = json.loads(row["evaluation_scope"])
            _, protocol, snapshot = nodes[exp, revision]
            if _identity(scope) != _identity(snapshot) or scope["windows"]["train"][1] > cutoff:
                continue
            try:
                _check_window(db, scope, scope["windows"]["train"])
            except ValueError:
                continue
            key = row["session_id"], row["evaluation_id"], row["attempt"]
            attempts[key] = row["status"] if row["finished_at"] and row["finished_at"][:10] <= cutoff else "running"
            if (row["evaluation_id"] not in diagnostics and row["artifact_at"]
                    and row["artifact_at"][:10] <= cutoff):
                evidence = _diagnostic(root, row, scope, protocol)
                if evidence is not None:
                    diagnostics[row["evaluation_id"]] = evidence | _display((exp, revision))
        for row in db.execute("""
            SELECT f.id,f.protocol_json FROM candidate_validations v
            JOIN validation_family_members m ON m.validation_id=v.id JOIN validation_families f ON f.id=m.family_id
            WHERE v.experiment_id=? AND v.revision=? AND substr(v.frozen_at,1,10) <= ?
        """, (exp, revision, cutoff)):
            development[row["id"]] = len(json.loads(row["protocol_json"]).get("development_attempts", []))
    trials = defaultdict(int)
    for session, evaluation, attempt in attempts:
        trials[session, evaluation] = max(trials[session, evaluation], attempt)
    budget = {"diagnostic_runs_started": sum(trials.values()),
            "known_failed_or_interrupted_runs": sum(state in {"failed", "interrupted", "cancelled"} for state in attempts.values()),
            "family_development_attempts_declared": sum(development.values())}
    return budget, sorted(diagnostics.values(), key=lambda item: item["available_at"], reverse=True)[:4]


def lookup(db, root, scope, query):
    if not isinstance(query, dict) or set(query) - {"keywords", "experiment"}:
        raise ValueError("Use query.keywords or query.experiment")
    terms = query.get("keywords", [])
    if (not isinstance(terms, list) or len(terms) > 6
            or any(not isinstance(term, str) or not term.strip() or len(term) > 80 for term in terms)):
        raise ValueError("Provide up to six short search keywords")
    if not terms and "experiment" not in query:
        raise ValueError("Provide a keyword or an experiment revision")
    exact = _ref(query["experiment"]) if "experiment" in query else None
    nodes = _visible_revisions(db, scope)
    same, related = _relationships(db, nodes, scope["as_of"])
    normalized = {term.strip().casefold() for term in terms}
    hits = []
    for key, (row, protocol, _) in nodes.items():
        text = " ".join((row["hypothesis"], protocol["control_text"], protocol["variant_text"])).casefold()
        score = len([term for term in normalized if term in text])
        if key == exact or (exact is None and score):
            hits.append((score, key))
    groups, seen, verified_families = [], set(), {}
    for _, key in sorted(hits, key=lambda hit: -hit[0]):
        if key in seen:
            continue
        component, pending = {key}, [key]
        while pending:
            adjacent = same[pending.pop()] - component
            pending.extend(adjacent)
            component.update(adjacent)
        seen.update(component)
        evidence = []
        for member in sorted(component):
            for row in db.execute("""
                SELECT v.*,m.family_id,p.available_at FROM candidate_validations v
                JOIN research_knowledge_publications p ON p.validation_id=v.id
                LEFT JOIN validation_family_members m ON m.validation_id=v.id
                WHERE v.experiment_id=? AND v.revision=? AND v.window_end<=? AND substr(p.available_at,1,10)<=?
            """, (*member, scope["as_of"], scope["as_of"])):
                fact = _confirmation(db, root, row, nodes[member])
                if fact is None:
                    continue
                family_id = row["family_id"]
                if family_id is not None:
                    if family_id not in verified_families:
                        verified_families[family_id] = _family_is_intact(db, root, family_id, scope["as_of"])
                    if not verified_families[family_id]:
                        continue
                evidence.append(fact)
        evidence.sort(key=lambda row: (row["window"][1], row["validation_id"]), reverse=True)
        counts = {kind: sum(entry["relation"] == kind for entry in evidence)
                  for kind in ("supports", "below_threshold", "inconclusive", "exploratory")}
        relations = set().union(*(related[member] for member in component)) - component
        budget, diagnostics = _budget(db, root, sorted(component), scope["as_of"], nodes)
        parents = {nodes[member][0]["parent_experiment_id"] for member in component}
        lineage = [member for member in nodes if member not in component and member[0] in parents]
        groups.append({
            "hypothesis": nodes[key][0]["hypothesis"][:500],
            "revisions": [_display(member) for member in sorted(component)[:8]],
            "related_hypotheses": [_display(member) for member in sorted(relations)[:4]],
            "derived_from": [_display(member) for member in lineage[:4]],
            "evidence_counts": counts, "evidence": evidence[:5],
            "replication": _replication(evidence),
            "budget": budget, "training_diagnostics": diagnostics,
        })
        if len(groups) >= 4:
            break
    return {"as_of": scope["as_of"], "hypotheses": groups}
