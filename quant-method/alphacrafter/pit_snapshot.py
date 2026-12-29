"""Materialize immutable daily research inputs from timestamped JSONL revisions."""
import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from alphax.miner_memory import digest, encode
from temporal import read_calendar
from trader_lite import file_fingerprint


FILES = {"panel": "panel.csv", "calendar": "calendar.csv", "membership": "membership.csv",
         "revisions": "revisions.jsonl", "lineage": "lineage.jsonl"}
TIMES = ("event_time", "available_time", "effective_time")


def _utc(value):
    stamp = pd.Timestamp(value)
    if pd.isna(stamp) or stamp.tzinfo is None:
        raise ValueError("Explicit timezone required for all timestamps")
    return stamp.tz_convert("UTC")


def _records(path):
    versions = {}
    for line in path.read_text().splitlines():
        row = json.loads(line)
        for key in ("source", "security_id", "field", "event_id"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError(f"Missing {key}")
        if type(row.get("revision")) is not int or row["revision"] < 1:
            raise ValueError("Positive integer revision required")
        if not isinstance(row.get("withdrawn", False), bool):
            raise ValueError("withdrawn must be boolean")
        if not row.get("withdrawn") and "value" not in row:
            raise ValueError("Active fact requires a value")
        if row["field"] == "member" and not row.get("withdrawn") and type(row["value"]) is not bool:
            raise ValueError("Membership requires a boolean")
        if row["field"] not in {"member", "bar", "action"} and not row["field"].isidentifier():
            raise ValueError("Invalid fact name")
        if not all(key in row for key in TIMES):
            raise ValueError("Missing event, availability or effective timestamp")
        row.setdefault("original_times", {key: row[key] for key in TIMES})
        for key in TIMES:
            row[key] = _utc(row[key]).isoformat()
        if row.get("until"):
            row["until"] = _utc(row["until"]).isoformat()
            if _utc(row["until"]) <= _utc(row["effective_time"]):
                raise ValueError("Empty validity interval")
        key = tuple(row[name] for name in ("source", "security_id", "field", "event_id", "revision"))
        if versions.setdefault(key, row) != row:
            raise ValueError("Conflicting revision")
    latest = {}
    for key, row in sorted(versions.items()):
        previous = latest.get(key[:-1])
        if previous and _utc(previous["available_time"]) > _utc(row["available_time"]):
            raise ValueError("Nonmonotone revision history")
        row["previous"] = digest(previous) if previous else None
        latest[key[:-1]] = row
    return sorted(versions.values(), key=lambda r: (_utc(r["available_time"]), r["revision"], encode(r)))


def _visible(history, cutoff):
    selected = {}
    for row in history.values():
        if row.get("withdrawn") or _utc(row["effective_time"]) > cutoff:
            continue
        if row.get("until") and cutoff >= _utc(row["until"]):
            continue
        field = row["field"]
        if _utc(row["event_time"]) > cutoff:
            continue
        key = (row["security_id"], field)
        order = _utc(row["event_time"] if field not in ("member", "action") else row["effective_time"])
        if key in selected and selected[key][0] == order:
            raise ValueError("Ambiguous active source or event")
        if key not in selected or selected[key][0] < order:
            selected[key] = order, row
    return {key: row for key, (_, row) in selected.items()}


def _number(value, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or (positive and value <= 0):
        raise ValueError("Invalid price, amount or numeric fact")
    return value


def _execution(sessions, sid, signal, horizon, exit_field="close"):
    last = signal + horizon + int(exit_field == "open")
    if last >= len(sessions):
        return None, "outside_calendar"
    shares, cash, entry = 1., 0., None
    for index in range(signal + 1, last + 1):
        bar, action = sessions[index].get(sid, (None, {}))
        if index > signal + 1:
            cash += shares * _number(action.get("cash", 0))
            shares *= _number(action.get("split", 1), True)
        if not bar:
            return None, "missing_quote"
        status = bar["status"]
        if status == "delisted":
            if entry is None or bar.get("settlement") is None:
                return None, "unresolved_delisting"
            return (cash + shares * _number(bar["settlement"])) / entry - 1, "settled"
        if status != "traded":
            if index in (signal + 1, last):
                return None, "unfilled_" + status
            continue
        if entry is None:
            entry = _number(bar["open"], True)
    return (cash + shares * _number(bar[exit_field], True)) / entry - 1, "filled"


def build_snapshot(events, schedule, output):
    original_schedule = file_fingerprint(schedule)
    if output.exists():
        raise ValueError("Choose a new snapshot directory")
    records = _records(events)
    if not records:
        raise ValueError("Empty revision history")
    calendar = read_calendar(schedule)
    times = pd.read_csv(schedule)
    opens = [_utc(value) for value in times["open_time"]]
    closes = [_utc(value) for value in times["decision_time"]]
    if any(stamp.date() != day.date() for stamp, day in zip(closes, calendar)):
        raise ValueError("US decision timestamp must match the scheduled trading date")
    if any(start >= end or (i and start <= closes[i-1]) for i, (start, end) in enumerate(zip(opens, closes))):
        raise ValueError("Session clocks must be strictly ordered")
    history, sessions, rows, provenance = {}, [], [], []
    cursor = 0
    for index, cutoff in enumerate(closes):
        while cursor < len(records) and _utc(records[cursor]["available_time"]) <= cutoff:
            row = records[cursor]
            key = tuple(row[name] for name in ("source", "security_id", "field", "event_id"))
            history[key] = row
            cursor += 1
        # Earlier bars have already been frozen into their own decision sessions.
        history = {key: fact for key, fact in history.items()
                   if fact["field"] != "bar" or _utc(fact["event_time"]) >= opens[index]}
        facts = _visible(history, cutoff)
        by_security = {}
        for (sid, field), fact in facts.items():
            by_security.setdefault(sid, {})[field] = fact
        quotes = {}
        for (sid, field), fact in facts.items():
            if field != "bar" or _utc(fact["event_time"]) < opens[index]:
                continue
            bar = fact["value"]
            if not isinstance(bar, dict) or bar.get("status") not in ("traded", "suspended", "missing", "delisted"):
                raise ValueError("Unknown trading status")
            action = facts.get((sid, "action"))
            adjustment = {}
            if action and (not index or _utc(action["effective_time"]) > closes[index-1]):
                adjustment = action["value"]
                if not isinstance(adjustment, dict):
                    raise ValueError("Invalid corporate action")
            if bar["status"] != "traded" and any(key in bar for key in ("open", "close")):
                raise ValueError("Untraded bars cannot carry execution prices")
            if bar["status"] == "traded":
                _number(bar["open"], True)
                _number(bar["close"], True)
            quotes[sid] = bar, adjustment
        sessions.append(quotes)
        members = sorted(sid for (sid, field), fact in facts.items() if field == "member" and fact["value"] is True)
        if not members and any(fact["field"] == "member" for fact in history.values()):
            raise ValueError(f"No visible members at {cutoff}")
        for sid in members:
            bar, adjustment = quotes.get(sid, (None, {}))
            values = {"date": calendar[index].date().isoformat(), "ticker": "sid:" + sid}
            relevant = by_security[sid]
            if bar and bar["status"] == "traded":
                values["pit_close"] = _number(bar["close"], True)
                if "volume" in bar:
                    values["pit_dollar_volume"] = values["pit_close"] * _number(bar["volume"], True)
                previous = sessions[index-1].get(sid, (None, {}))[0] if index else None
                if previous and previous["status"] == "traded":
                    wealth = values["pit_close"] * _number(adjustment.get("split", 1), True)
                    values["pit_return"] = (wealth + _number(adjustment.get("cash", 0))) / previous["close"] - 1
                for field, fact in relevant.items():
                    if field not in ("member", "bar", "action"):
                        values["fact_" + field] = _number(fact["value"])
            provenance.append({"date": values["date"], "security_id": sid, "decision_time": cutoff.isoformat(),
                               "status": bar["status"] if bar else "missing",
                               "versions": {field: digest(fact) for field, fact in relevant.items()}})
            rows.append(values)
    if not rows:
        raise ValueError("No visible members")
    for values, trace in zip(rows, provenance):
        index = calendar.get_loc(pd.Timestamp(values["date"]))
        for horizon, target in ((1, "target_open_close"), (5, "target_open_close_5d")):
            result, status = _execution(sessions, trace["security_id"], index, horizon)
            last = index + horizon
            values[target] = result
            values[f"label_end_{horizon}d"] = calendar[last].date().isoformat() if last < len(calendar) else None
            trace[target] = {"status": status, "label_end_time": closes[last].isoformat() if last < len(calendar) else None}
        # A five-session open-to-open holding exits on the sixth successor.
        result, status = _execution(sessions, trace["security_id"], index, 5, "open")
        trace["open_open_return_5d"] = result
        trace["target_open_open_5d"] = {
            "status": status, "label_end_time": opens[index+6].isoformat() if index+6 < len(opens) else None,
            "available_time": closes[index+6].isoformat() if index+6 < len(closes) else None,
        }
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "snapshot"
        stage.mkdir()
        panel = pd.DataFrame(rows)
        panel.to_csv(stage / FILES["panel"], index=False)
        panel[["date", "ticker"]].to_csv(stage / FILES["membership"], index=False)
        times.to_csv(stage / FILES["calendar"], index=False)
        for key, records_out in (("revisions", records), ("lineage", provenance)):
            with (stage / FILES[key]).open("w") as stream:
                for record in records_out:
                    stream.write(encode(record) + "\n")
        manifest = {"version": 1, "decision_cutoff": closes[-1].isoformat(),
                    "generator": file_fingerprint(Path(__file__))["sha256"],
                    "sha256": {key: file_fingerprint(stage / name)["sha256"] for key, name in FILES.items()}}
        (stage / "snapshot.json").write_text(encode(manifest))
        if file_fingerprint(schedule) != original_schedule:
            raise ValueError("Schedule changed during snapshot construction")
        stage.rename(output)
    return manifest


def snapshot_inputs(panel, calendar=None):
    panel = Path(panel).resolve()
    path = panel.with_name("snapshot.json")
    if panel.name == FILES["panel"] and not path.exists() and (panel.parent / "revisions.jsonl").exists():
        raise ValueError("Missing PIT snapshot manifest")
    if panel.name != FILES["panel"] or not path.exists():
        return {}
    inputs = {"panel": file_fingerprint(panel)}
    if calendar:
        inputs["calendar"] = file_fingerprint(Path(calendar))
    pin_snapshot(inputs, path)
    return inputs


def pin_snapshot(inputs, path):
    original = file_fingerprint(path)
    manifest = json.loads(path.read_text())
    if manifest.get("version") != 1:
        raise ValueError("Unsupported PIT snapshot")
    for key, name in FILES.items():
        record = file_fingerprint(path.parent / name)
        if manifest["sha256"].get(key) != record["sha256"] or inputs.get(key, record) != record:
            raise ValueError(f"Snapshot mismatch: {key}")
        inputs[key] = record
    if file_fingerprint(path) != original:
        raise ValueError("Snapshot changed during verification")
    inputs["snapshot"] = original


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("events", "schedule", "output"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    print(encode(build_snapshot(args.events, args.schedule, args.output)))
