#!/usr/bin/env python3
"""Build formal-research inputs from normalized, security-keyed daily exports."""
from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

from build_features import add_features, fingerprint
from data_contract import LABEL_END_COLUMNS, calendar_audit, parse_session_series, read_calendar


KEYS = ["date", "security_id"]
PRICES = ["open", "high", "low", "close", "adj_close", "volume"]
ARTIFACTS = {"panel": "features.csv.gz", "calendar": "calendar.csv", "historical_membership": "membership.csv"}


def read_daily(path: Path, columns: list[str], calendar: pd.DatetimeIndex) -> pd.DataFrame:
    frame = pd.read_csv(path, usecols=columns, dtype="string", keep_default_na=False)
    frame["date"] = parse_session_series(frame["date"], f"{path.name} dates")
    ids = frame["security_id"]
    if ids.eq("").any() or ids.ne(ids.str.strip()).any():
        raise ValueError(f"Invalid security_id in {path.name}")
    if frame.duplicated(KEYS).any():
        raise ValueError(f"Duplicate date/security_id in {path.name}")
    if not frame["date"].isin(calendar).all():
        raise ValueError(f"Non-session dates in {path.name}")
    return frame


def read_quotes(path: Path, calendar: pd.DatetimeIndex) -> pd.DataFrame:
    frame = read_daily(path, [*KEYS, "quote_status", *PRICES], calendar)
    trade = frame["quote_status"].eq("traded")
    if not frame["quote_status"].isin(["traded", "no_trade"]).all():
        raise ValueError("quote_status must be traded or no_trade")
    if frame.loc[~trade, PRICES].ne("").any(axis=None):
        raise ValueError("no_trade rows require blank prices and volume")
    values = frame[PRICES].apply(pd.to_numeric, errors="raise").astype(float)
    traded = values.loc[trade]
    if not np.isfinite(traded.to_numpy()).all() or traded.le(0).any(axis=None):
        raise ValueError("Traded rows require finite positive prices and volume")
    if (traded[["open", "close", "low"]].max(axis=1).gt(traded["high"]).any()
            or traded[["open", "close"]].min(axis=1).lt(traded["low"]).any()):
        raise ValueError("Traded OHLC values violate daily high/low bounds")
    return pd.concat([frame[[*KEYS, "quote_status"]], values], axis=1)


def write_panel(path: Path, quotes: pd.DataFrame, membership: pd.DataFrame, calendar: pd.DatetimeIndex) -> dict:
    member_dates = membership.groupby("security_id")["date"].agg(list)
    missing_labels = dict.fromkeys(("target_open_close", "target_open_close_5d"), 0)
    # Fixed gzip metadata makes the panel hash independent of the output path and time.
    with path.open("wb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as compressed:
        for index, (security_id, rows) in enumerate(quotes.groupby("security_id", sort=True)):
            days = member_dates[security_id]
            last = calendar[calendar.get_loc(days[-1]) + max(LABEL_END_COLUMNS)]
            sessions = calendar[(calendar >= rows["date"].min()) & (calendar <= last)]
            frame = rows.set_index("date")[PRICES].reindex(sessions).rename_axis("date").reset_index()
            frame["ticker"] = f"sid:{security_id}"
            panel = add_features(frame, calendar=calendar, respect_missing_prices=True)
            # A non-trading signal date stays in the member universe with unavailable inputs and returns.
            values = panel.columns.difference(["date", "ticker", *LABEL_END_COLUMNS.values()])
            panel.loc[frame["close"].isna(), values] = np.nan
            panel = panel.loc[panel["date"].isin(days)]
            for label in missing_labels:
                missing_labels[label] += int(panel[label].isna().sum())
            compressed.write(panel.to_csv(index=False, header=index == 0).encode("utf-8"))
    return missing_labels


def build_bundle(quotes_path: Path, membership_path: Path, calendar_path: Path,
                 start: str, end: str, output: Path) -> dict:
    output = output.resolve()
    if output.exists():
        raise ValueError(f"Output directory already exists: {output}")
    sources = {role: fingerprint(path) for role, path in (
        ("quotes", quotes_path), ("membership", membership_path), ("calendar", calendar_path),
    )}
    calendar = read_calendar(calendar_path)
    membership = read_daily(membership_path, KEYS, calendar)
    coverage = calendar_audit(membership["date"], calendar, start, end)
    if not coverage["matches_reference"] or not coverage["expected_sessions"]:
        raise ValueError(f"Incomplete daily membership: missing sessions {coverage['missing_sessions'][:5]}")
    next_session = calendar.searchsorted(pd.Timestamp(end), side="right")
    horizon = max(LABEL_END_COLUMNS)
    if len(calendar) - next_session < horizon:
        raise ValueError(f"Reference calendar requires {horizon} sessions after the requested end")
    padding_end = calendar[next_session + horizon - 1]
    membership = membership.loc[membership["date"].between(start, end)].sort_values(KEYS)
    quotes = read_quotes(quotes_path, calendar)
    quotes = quotes.loc[quotes["security_id"].isin(membership["security_id"]) & (quotes["date"] <= padding_end)]
    joined = membership.merge(quotes[[*KEYS, "quote_status"]], on=KEYS, how="left", validate="one_to_one")
    missing = joined.loc[joined["quote_status"].isna(), KEYS]
    if not missing.empty:
        raise ValueError(f"Missing quote status for {len(missing)} member sessions: "
                         f"{list(missing.head(3).itertuples(index=False, name=None))}")

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".research-bundle-") as directory:
        stage = Path(directory)
        missing_labels = write_panel(stage / ARTIFACTS["panel"], quotes, membership, calendar)
        membership.assign(ticker="sid:" + membership["security_id"])[["date", "ticker"]].to_csv(
            stage / ARTIFACTS["historical_membership"], index=False)
        pd.DataFrame({"date": calendar}).to_csv(stage / ARTIFACTS["calendar"], index=False)
        for record in sources.values():
            if fingerprint(Path(record["path"])) != record:
                raise ValueError(f"Source changed during bundle construction: {record['path']}")
        artifacts = {role: {key: value for key, value in fingerprint(stage / name).items() if key != "path"}
                     for role, name in ARTIFACTS.items()}
        review = {
            "schema_version": 1, "sha256": {role: record["sha256"] for role, record in artifacts.items()},
            "evidence": dict.fromkeys(("historical_membership", "quotes_and_delistings",
                                       "corporate_actions", "calendar", "review"), ""),
        }
        manifest = {
            "schema_version": 1, "status": "built_pending_independent_review",
            "start": coverage["start"], "end": coverage["end"], "label_padding_through": str(padding_end.date()),
            "sessions": coverage["expected_sessions"], "memberships": len(membership),
            "securities": membership["security_id"].nunique(),
            "no_trade_member_rows": int(joined["quote_status"].eq("no_trade").sum()),
            "missing_execution_targets": missing_labels, "sources": sources, "artifacts": artifacts,
            "generator": {name: fingerprint(Path(__file__).with_name(name)) for name in (
                "build_research_bundle.py", "build_features.py", "data_contract.py",
            )},
            "versions": {"numpy": np.__version__, "pandas": pd.__version__},
        }
        (stage / "review.template.json").write_text(json.dumps(review, indent=2) + "\n", encoding="utf-8")
        (stage / "intake_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        output.mkdir(exist_ok=False)
        for name in (*ARTIFACTS.values(), "review.template.json", "intake_manifest.json"):
            (stage / name).rename(output / name)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quotes", type=Path, required=True)
    parser.add_argument("--membership", type=Path, required=True)
    parser.add_argument("--calendar", type=Path, required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = build_bundle(args.quotes, args.membership, args.calendar, args.start, args.end, args.output_dir)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Cannot build research bundle: {exc}\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
