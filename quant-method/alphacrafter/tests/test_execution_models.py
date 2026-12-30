import json
from pathlib import Path
import tempfile
import unittest

import pandas as pd

from cn_portfolio import CNConfig, export_cn, simulate_cn
from execution_models import Fill, compare_files
from trader_lite import TraderConfig, export_intraday, simulate


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.days = pd.bdate_range("2024-01-02", periods=14)
        self.frame = pd.DataFrame({"ticker": ["A", "B"], "prediction": [1., -1.],
                                   "date": self.days[0], "execution_date": self.days[1],
                                   "target_open_close": [.05, -.05]})
        self.config = TraderConfig(.8, 0., 1, 1)

    def run_us(self, name, rate=.001, config=None):
        directory = self.root / name
        directory.mkdir()
        orders = []
        daily, _ = simulate(self.frame, config, "2024-01-01", "2024-01-31", rate, orders=orders)
        export_intraday(directory, daily, orders, config, rate)
        return directory / "execution_policy.json", orders, daily

    def test_label_legs_and_daily_reconciliation(self):
        path, orders, daily = self.run_us("base", config=self.config)
        self.assertEqual([o["order_phase"] for o in orders], ["open", "close"] * 2)
        self.assertTrue(all(o["quantity"] is None and o["price"] is None for o in orders))
        self.assertAlmostEqual(sum(o["cost"] for o in orders), daily.transaction_cost.iloc[0])
        self.assertAlmostEqual(daily.net_exposure.iloc[0], 0.)
        with self.assertRaisesRegex(ValueError, "Order costs"):
            export_intraday(path.parent, daily, [], self.config, .001)
        with self.assertRaisesRegex(ValueError, "precede"):
            export_intraday(path.parent, daily.assign(execution_date=self.days[0]), orders, self.config, .001)

    def test_comparison_requires_matching_policy_and_calendar(self):
        base, _, _ = self.run_us("base")
        other, _, _ = self.run_us("other")
        self.assertEqual(compare_files(base, other)["mean_daily_delta"]["net_return"], 0.)
        changed, _, _ = self.run_us("changed", .002)
        result = compare_files(base, changed)
        self.assertFalse(result["comparable"])
        self.assertNotIn("mean_daily_delta", result)
        self.frame["execution_date"] = self.days[2]
        late, _, _ = self.run_us("late")
        self.assertIn("execution_date", compare_files(base, late)["different_assumptions"])
        other.write_text(json.dumps(dict(json.loads(other.read_text()), engine="changed")))
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            compare_files(base, other)

    def test_injected_execution_sees_no_future_returns(self):
        class Reject:
            def fill(self, order, market_state):
                assert set(market_state) == {"phase", "session"}
                return Fill(order, 0., reason="halt")
        orders = []
        daily, _ = simulate(self.frame, self.config, "2024-01-01", "2024-01-31", .001,
                            execution=Reject(), orders=orders)
        self.assertEqual(daily.turnover.iloc[0], 0.)
        self.assertEqual([o["status"] for o in orders], ["unfilled"] * 2)

    def test_cn_partial_delayed_fill_and_gap_rejection(self):
        quotes = pd.DataFrame([dict(date=d, ticker=t, open=100., close=100.)
                               for d in self.days for t in ("A", "SH000300")])
        config = CNConfig(1, rebalance_interval=3, max_daily_turnover=.15,
                          fill_target_daily=True, rebalance_existing=False)
        quotes.loc[(quotes.date == self.days[2]) & (quotes.ticker == "A"), "open"] = 110.
        orders = []
        report, _, _, _ = simulate_cn(self.frame, quotes, self.days, config,
                                      self.days[1], self.days[-1], orders=orders)
        export_cn(self.root, report, config, orders, "cn_")
        self.assertEqual(orders[0]["status"], "partial")
        self.assertAlmostEqual(orders[0]["quantity"], .003)
        self.assertEqual(orders[1]["status"], "unfilled")
        self.assertEqual(orders[1]["reason"], "opening_gap")
        self.assertIsNone(orders[1]["fill_date"])
        self.assertEqual(orders[2]["signal_date"], orders[0]["signal_date"])
        self.assertNotEqual(orders[2]["order_date"], orders[0]["order_date"])
        self.assertTrue((self.root / "cn_execution_daily.csv").exists())
