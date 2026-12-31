"""Semantic regression tests for vectorized rolling DSL operators."""
from __future__ import annotations

import time
import unittest

import numpy as np
import pandas as pd

from alphax.factor_dsl import evaluate_expression


def reference_rolling(frame: pd.DataFrame, op: str, window: int) -> pd.Series:
    result = pd.Series(np.nan, index=frame.index, dtype=float)
    for _, group in frame.groupby("ticker", sort=False):
        ordered = group.sort_values("date")
        values = ordered["value"].to_numpy(dtype=float)
        x = np.arange(window, dtype=float)
        centered_x = x - x.mean()
        denominator = float(np.dot(centered_x, centered_x))
        for position in range(window - 1, len(values)):
            values_window = values[position - window + 1:position + 1]
            if np.isnan(values_window).any():
                continue
            if op == "ts_rank":
                last = values_window[-1]
                rank = np.sum(values_window < last) + (np.sum(values_window == last) + 1) / 2.0
                value = rank / window
            else:
                mean = values_window.mean()
                centered = values_window - mean
                slope = float(np.dot(centered, centered_x) / denominator)
                if op == "ts_slope":
                    value = slope
                elif op == "ts_resi":
                    intercept = mean - slope * x.mean()
                    value = values_window[-1] - (intercept + slope * x[-1])
                elif op == "ts_rsquare":
                    intercept = mean - slope * x.mean()
                    total = float(np.sum((values_window - mean) ** 2))
                    fitted = intercept + slope * x
                    sse = float(np.sum((values_window - fitted) ** 2))
                    value = 1.0 - sse / total if total else 0.0
                else:
                    raise AssertionError(op)
            result.loc[ordered.index[position]] = value
    return result


class RollingSemanticTests(unittest.TestCase):
    def setUp(self):
        dates = pd.bdate_range("2023-02-01", periods=12)
        rows = []
        # Deliberately unsorted rows and a non-monotonic index.
        for ticker, offset in (("B", 0), ("A", 1), ("C", 2)):
            for index, date in enumerate(dates):
                if ticker == "A" and index in (2, 6):
                    value = np.nan
                elif ticker == "B" and index in (4, 5, 6):
                    value = 1.0  # constant/ties window
                elif ticker == "C" and index == 0:
                    value = np.nan
                else:
                    value = np.sin((index + offset) * 0.7) + (index // 4) * 0.25
                if ticker == "B" and index in (8, 9):
                    value = 2.0  # tie at end of window
                rows.append({
                    "date": date, "ticker": ticker, "value": value,
                    "_index": 100 + len(rows) * 7,
                })
        self.frame = pd.DataFrame(rows)
        self.frame.index = self.frame.pop("_index").to_numpy()
        # Shuffle row order while keeping the original labels.
        self.frame = self.frame.sample(frac=1.0, random_state=17)

    def test_vectorized_rolling_operators_match_reference_semantics(self):
        for op in ("ts_rank", "ts_slope", "ts_resi", "ts_rsquare"):
            for window in (2, 5, 12, 13):
                with self.subTest(op=op, window=window):
                    actual = evaluate_expression(
                        {"op": op, "feature": "value", "window": window}, self.frame,
                    )
                    expected = reference_rolling(self.frame, op, window)
                    self.assertEqual(actual.index.tolist(), self.frame.index.tolist())
                    self.assertTrue((actual.isna() == expected.isna()).all())
                    np.testing.assert_allclose(
                        actual.to_numpy(dtype=float), expected.to_numpy(dtype=float),
                        rtol=1e-10, atol=1e-12, equal_nan=True,
                    )

    def test_distinct_tickers_do_not_share_windows(self):
        frame = pd.DataFrame({
            "date": list(pd.bdate_range("2023-01-02", periods=5)) * 2,
            "ticker": ["A"] * 5 + ["B"] * 5,
            "value": [1.0, 2.0, 3.0, 4.0, 5.0, 100.0, 100.0, 100.0, 100.0, 100.0],
        })
        rank = evaluate_expression({"op": "ts_rank", "feature": "value", "window": 3}, frame)
        self.assertTrue(rank.iloc[:2].isna().all())
        self.assertTrue(rank.iloc[5:7].isna().all())
        np.testing.assert_allclose(rank.iloc[2:5], [1.0, 1.0, 1.0])
        np.testing.assert_allclose(rank.iloc[7:10], [2 / 3, 2 / 3, 2 / 3])
        slope = evaluate_expression({"op": "ts_slope", "feature": "value", "window": 3}, frame)
        np.testing.assert_allclose(slope.iloc[2:5], [1.0, 1.0, 1.0])
        np.testing.assert_allclose(slope.iloc[7:10], [0.0, 0.0, 0.0])
        self.assertTrue(slope.iloc[:2].isna().all())
        self.assertTrue(slope.iloc[5:7].isna().all())

    def test_constant_window_rsquare_is_zero_and_rank_handles_ties_and_inf(self):
        frame = pd.DataFrame({
            "date": list(pd.bdate_range("2023-01-02", periods=5)) * 2,
            "ticker": ["A"] * 5 + ["B"] * 5,
            "value": [7.0] * 5 + [1.0, 1.0, 3.0, 2.0, np.inf],
        })
        rsquare = evaluate_expression({"op": "ts_rsquare", "feature": "value", "window": 3}, frame)
        np.testing.assert_allclose(rsquare.iloc[2:5], [0.0, 0.0, 0.0])
        rank = evaluate_expression({"op": "ts_rank", "feature": "value", "window": 3}, frame)
        # Ties average: [1,1,3] rank of 3 is 3/3; [1,3,2] rank of 2 is 2/3;
        # [3,2,inf] inf is largest.
        np.testing.assert_allclose(rank.iloc[6:10], [np.nan, 1.0, 2 / 3, 1.0])

    def test_existing_expression_api_and_missing_window_errors_unchanged(self):
        frame = pd.DataFrame({
            "date": list(pd.bdate_range("2023-01-02", periods=6)) * 2,
            "ticker": ["A"] * 6 + ["B"] * 6,
            "value": np.arange(12, dtype=float),
        })
        expression = {"op": "rank", "input": {"op": "negate", "input": {"op": "ts_slope", "feature": "value", "window": 3}}}
        result = evaluate_expression(expression, frame)
        self.assertEqual(len(result), len(frame))
        self.assertTrue(result.iloc[:2].isna().all())
        with self.assertRaisesRegex(ValueError, "window"):
            evaluate_expression({"op": "ts_rank", "feature": "value", "window": 1}, frame)

    def test_rolling_rank_uses_vectorized_path_on_moderate_panel(self):
        dates = pd.bdate_range("2023-01-02", periods=120)
        rng = np.random.default_rng(7)
        frame = pd.DataFrame({
            "date": np.repeat(dates, 20),
            "ticker": np.tile([f"S{i:02d}" for i in range(20)], len(dates)),
            "value": rng.normal(size=120 * 20),
        })
        started = time.perf_counter()
        result = evaluate_expression({"op": "ts_rank", "feature": "value", "window": 20}, frame)
        elapsed = time.perf_counter() - started
        self.assertEqual(len(result), len(frame))
        # The prior per-window pandas implementation took roughly 100 ms here;
        # the vectorized path takes a few milliseconds with a wide safety margin.
        self.assertLess(elapsed, 0.05)


if __name__ == "__main__":
    unittest.main()
