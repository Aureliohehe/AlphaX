"""Statistical checks for preregistered families of paired factor comparisons."""

from __future__ import annotations

from math import erfc, sqrt

import numpy as np


def paired_hac(deltas, lags: int, minimum_effect: float) -> dict:
    """One-sided HAC test of mean delta above a fixed threshold.

    Values follow the trading calendar. Missing pairs contribute neither a
    value nor a residual, so gaps do not shorten the distance between dates.
    """
    series = np.asarray(deltas, dtype=float)
    valid = np.isfinite(series)
    count = int(valid.sum())
    result = {"method": "newey_west_bartlett", "lags": lags, "observations": count,
              "null_delta": minimum_effect, "mean": None, "standard_error": None, "p_value": None}
    if not count:
        return result
    mean = float(series[valid].mean())
    result["mean"] = mean
    if count < max(8, 2 * (lags + 1)):
        return result
    residuals = np.where(valid, series - mean, 0.0)
    variance = float(residuals @ residuals)
    for lag in range(1, lags + 1):
        variance += 2 * (1 - lag / (lags + 1)) * float(residuals[lag:] @ residuals[:-lag])
    if variance <= np.finfo(float).eps:
        return result
    error = sqrt(variance) / count
    return result | {"standard_error": error, "p_value": erfc((mean - minimum_effect) / (sqrt(2) * error)) / 2}


def holm(p_values):
    """Holm-adjusted p-values, including missing tests as non-rejections."""
    ordered = sorted(enumerate(p_values), key=lambda item: 1.0 if item[1] is None else item[1])
    adjusted = [1.0] * len(ordered)
    previous = 0.0
    for rank, (index, value) in enumerate(ordered):
        previous = max(previous, min(1.0, (len(ordered) - rank) * (1.0 if value is None else value)))
        adjusted[index] = previous
    return adjusted
