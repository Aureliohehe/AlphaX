"""Frozen decision and maturity denominators, independent of observed labels."""
import pandas as pd

from alphax.miner_memory import digest


def population(frame, calendar, start, end, horizon):
    dates = frame.date
    decisions = dates.between(start, end)
    scheduled = dates.map(pd.Series(calendar, index=calendar).shift(-horizon))
    return decisions, decisions & scheduled.le(pd.Timestamp(end))


def _ratio(numerator, denominator):
    return float(numerator / denominator) if denominator else None


def _ic(score, target, dates, mask):
    sample = pd.DataFrame({"score": score, "target": target, "date": dates}).loc[mask]
    ranks = sample.groupby("date")[["score", "target"]].rank()
    centered = ranks - ranks.groupby(sample.date).transform("mean")
    products = centered.score * centered.target
    norms = centered.pow(2).groupby(sample.date).sum().prod(axis=1).pow(.5)
    valid = sample.groupby("date").size().ge(3) & norms.gt(0)
    daily = products.groupby(sample.date).sum()[valid] / norms[valid]
    return float(daily.mean()) if len(daily) else None


def audit(frame, masks, target, scores, paired):
    decisions, expected = masks
    labeled = expected & target.notna()
    valid = {key: score.notna() for key, score in scores.items()}
    common = labeled & valid["control"] & valid["variant"]
    lost = labeled & valid["control"] & ~valid["variant"]
    counts = pd.DataFrame({"decisions": decisions, "expected": expected, "labeled": labeled,
                           "common": common, "paired": paired, "control_only": lost,
                           "missing_panel": decisions & frame.get("_missing_panel", False)})
    for role, present in valid.items():
        counts[role] = present & decisions
        counts[role + "_labeled"] = present & labeled
    counts["unmatured"] = decisions & ~expected
    counts["missing_target"] = expected & ~labeled
    counts["noncomparable"] = common & ~paired
    daily = counts.loc[decisions].groupby(frame.date).sum()
    totals = daily.sum()
    ratios = {}
    for key in ("control", "variant", "control_labeled", "variant_labeled", "labeled", "common", "paired"):
        denominator = "decisions" if key in valid else "expected"
        rates = daily[key] / daily[denominator].where(daily[denominator] > 0)
        ratios[key] = {"rows": _ratio(totals[key], totals[denominator]),
                       "daily": float(rates.mean()) if rates.notna().any() else None}
    by_liquidity = {}
    if "_liquidity" in frame:
        # Fixed within-session terciles; ties share the same percentile.
        percentiles = frame["_liquidity"].groupby(frame.date).rank(pct=True)
        groups = pd.cut(percentiles, [0, 1/3, 2/3, 1], labels=["low", "mid", "high"])
        groups = groups.cat.add_categories("unknown").fillna("unknown")
        by_liquidity = counts.loc[decisions].groupby(groups, observed=True).sum().to_dict("index")
    members = frame.loc[decisions, ["date", "ticker"]].groupby("date")["ticker"]
    membership_hash = {day.date().isoformat(): digest(sorted(values)) for day, values in members}
    return {"membership_sha256": membership_hash, "by_liquidity": by_liquidity, "source": "membership" if "_missing_panel" in frame else "observed_panel",
            "counts": totals.astype(int).to_dict(), "coverage": ratios,
            "by_year": daily.groupby(daily.index.year.astype(str)).sum().to_dict("index"),
            "control_rank_ic": {key: _ic(scores["control"], target, frame.date, mask)
                                for key, mask in (("native", labeled & valid["control"]),
                                                  ("paired", paired), ("lost", lost))}}


def coverage_failure(policy, report):
    ratios = report["coverage"]
    for kind in ("rows", "daily"):
        for key in ("control", "variant", "control_labeled", "variant_labeled", "paired"):
            value = ratios[key][kind]
            if value is None or value < policy["min_coverage"]:
                return "Full population coverage below frozen minimum: " + key
        if ratios["control"][kind] - ratios["variant"][kind] > policy.get("max_coverage_loss", 1):
            return "Variant coverage loss exceeds frozen maximum"
    return None
