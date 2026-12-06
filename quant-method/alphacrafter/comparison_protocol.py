"""Validate preregistered candidate-generation records for paired research."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from alphax.factor_dsl import candidate_from_dict
from temporal import session_date


ARMS = ("control", "agent")
OUTCOMES = {"selected", "discarded", "duplicate", "rejected", "unfilled"}


def read_json_file(path: Path) -> tuple[object, str]:
    content = path.read_bytes()
    return json.loads(content.decode("utf-8")), hashlib.sha256(content).hexdigest()


def validate_window(protocol: dict, plan: dict) -> None:
    if (protocol["holdout"] != plan["holdout"]
            or session_date(protocol["frozen_on"]) > session_date(plan["initial_as_of_effective"])):
        raise ValueError("Protocol holdout must match the plan and candidates must be frozen by the initial cutoff")


def archived_json(directory: Path, path: object, expected: object, label: str) -> tuple[object, str]:
    if not isinstance(path, str) or not path.strip() or Path(path).is_absolute():
        raise ValueError(f"{label} requires a relative file path")
    payload, digest = read_json_file(directory / path)
    if digest != expected:
        raise ValueError(f"{label} SHA-256 mismatch: {path}")
    return payload, digest


def validate_protocol(protocol: object) -> int:
    if (not isinstance(protocol, dict) or type(protocol.get("schema_version")) is not int
            or protocol["schema_version"] not in (1, 2)):
        raise ValueError("Protocol requires schema_version 1 or 2")
    hashes = protocol.get("candidate_sha256")
    if (not isinstance(hashes, dict) or set(hashes) != set(ARMS)
            or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes.values())
            or hashes["control"] == hashes["agent"]):
        raise ValueError("Protocol must identify two distinct frozen candidate files")
    budget = protocol.get("candidate_budget_per_arm")
    if type(budget) is not int or budget < 1:
        raise ValueError("Protocol candidate_budget_per_arm must be a positive integer")
    if not isinstance(protocol.get("frozen_on"), str) or not isinstance(protocol.get("holdout"), dict):
        raise ValueError("Protocol requires frozen_on and holdout dates")
    return protocol["schema_version"]


def validate_generation(protocol_path: Path, protocol: dict) -> dict:
    if validate_protocol(protocol) != 2:
        raise ValueError("Generation verification requires comparison protocol schema_version 2")
    hashes = protocol["candidate_sha256"]
    budget = protocol["candidate_budget_per_arm"]
    records = protocol.get("generation_records")
    if not isinstance(records, dict) or set(records) != set(ARMS):
        raise ValueError("Protocol must reference each arm's generation record")
    freeze = session_date(protocol["frozen_on"])
    verified = {}
    for arm in ARMS:
        ref = records[arm]
        if not isinstance(ref, dict):
            raise ValueError(f"{arm} generation reference requires path and sha256")
        archive, digest = archived_json(protocol_path.parent, ref.get("path"), ref.get("sha256"),
                                        f"{arm} generation record")
        if (not isinstance(archive, dict) or type(archive.get("schema_version")) is not int
                or archive["schema_version"] != 1 or archive.get("arm") != arm):
            raise ValueError(f"Invalid {arm} generation record")
        record_date = archive.get("frozen_on")
        if not isinstance(record_date, str) or session_date(record_date) > freeze:
            raise ValueError(f"{arm} generation record must be frozen by the protocol date")
        candidate_file, _ = archived_json((protocol_path.parent / ref["path"]).parent,
                                          archive.get("candidate_file"), hashes[arm], f"{arm} candidate file")
        if isinstance(candidate_file, dict):
            candidate_file = candidate_file.get("candidates")
        if (not isinstance(candidate_file, list) or not candidate_file
                or any(not isinstance(value, dict) for value in candidate_file)):
            raise ValueError(f"{arm} candidate file must contain candidate objects")
        candidate_ids = [candidate_from_dict(value).candidate_id for value in candidate_file]
        attempts = archive.get("attempts")
        if not isinstance(attempts, list) or not 1 <= len(attempts) <= budget:
            raise ValueError(f"{arm} recorded attempts must be within the candidate budget")
        selected = []
        for index, attempt in enumerate(attempts, 1):
            if (not isinstance(attempt, dict) or type(attempt.get("slot")) is not int
                    or attempt["slot"] != index or not isinstance(attempt.get("outcome"), str)
                    or attempt["outcome"] not in OUTCOMES):
                raise ValueError(f"Invalid {arm} generation attempt at slot {index}")
            if attempt["outcome"] == "selected":
                candidate_id = attempt.get("candidate_id")
                if not isinstance(candidate_id, str) or not candidate_id:
                    raise ValueError(f"{arm} selected slot {index} requires a candidate_id")
                selected.append(candidate_id)
        if sorted(selected) != sorted(candidate_ids) or len(set(candidate_ids)) != len(candidate_ids):
            raise ValueError(f"{arm} selected attempts do not match the frozen candidate file")
        verified[arm] = {"generation_record_sha256": digest, "attempted_slots": len(attempts),
                         "selected_candidates": len(candidate_ids)}
    if verified["control"]["attempted_slots"] != verified["agent"]["attempted_slots"]:
        raise ValueError("Both arms must have the same number of recorded candidate attempts")
    return verified
