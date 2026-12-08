"""Regression tests for first-close marks, executable timing and scope aggregation."""

from types import SimpleNamespace
import unittest

import numpy as np
import pandas as pd

from timing_analysis import (
    DailyPaths, FIVE_MINUTES, Market, analyze, attach_vix, bootstrap_advantage,
    drawdown, mark_trade, prepare_trade, random_bars, tail_stats,
)
from timing_report import render


def fixture():
    dates = pd.bdate_range("2026-07-27", periods=25)
    bar_day = np.repeat(np.arange(len(dates)), 4)
    opens = np.tile([100., 101., 102., 103.], len(dates))
    stamps = (
        dates[bar_day].to_numpy(dtype="datetime64[ns]").view(np.int64)
        + int(pd.Timedelta(hours=13, minutes=30).value)
        + np.tile(np.arange(4), len(dates)) * FIVE_MINUTES
    )
    market = Market(dates, np.arange(0, len(opens), 4), np.arange(3, len(opens), 4),
                    bar_day, stamps, opens, opens + .1, opens - .2, opens + .2)
    return dates, market


class TimingTests(unittest.TestCase):
    def test_daily_marks_include_entry_close_and_both_costs(self):
        pnl = np.zeros((2, 3))
        mark_trade(pnl, np.array([110., 130., 95.]), np.arange(3),
                   np.array([0, 0]), np.array([2, 0]), [100., 100.], [95., 105.],
                   1, 0.001, 2)
        np.testing.assert_allclose(pnl, [[7.9, 20., -37.095], [.795, 0., 0.]])
        np.testing.assert_allclose(drawdown(pnl), [37.095, 0.])
        self.assertEqual(drawdown(np.array([-5., 10.])), 5.)

    def test_reference_eligibility_and_same_day_order(self):
        dates, market = fixture()
        row = SimpleNamespace(row=21, ticker="ABC", entry=dates[3], exit=dates[3],
                              entry_price=100.1, exit_price=103.1, shares=1,
                              vix_regime="VIX < 20, falling")
        trade, reason = prepare_trade(row, market, dates, {})
        self.assertIsNone(reason)
        self.assertTrue(trade.entry_approximate)
        self.assertTrue(trade.exit_approximate)
        self.assertEqual(list(trade.entry_bars), [13, 14])
        self.assertEqual(list(trade.exit_bars), [13, 14, 15])
        for method in ("entry", "exit", "combined"):
            entry, exit = random_bars(method, trade, market, dates[3:], 2,
                                       np.random.default_rng(12), 1000, np.arange(len(dates)))
            if method == "entry":
                self.assertTrue(np.isin(entry, trade.entry_bars).all())
                self.assertIsNone(exit)
            elif method == "exit":
                self.assertIsNone(entry)
                self.assertTrue(np.isin(exit, trade.exit_bars).all())
            else:
                self.assertTrue(np.all(market.bar_time[exit] + FIVE_MINUTES > market.bar_time[entry]))
                self.assertTrue(np.all(market.bar_day[entry] >= 3))
                np.testing.assert_array_equal(market.bar_day[entry], market.bar_day[exit])

    def test_explicit_time_limits_and_missing_session(self):
        dates, market = fixture()
        row = SimpleNamespace(row=21, ticker="ABC", entry=dates[3], exit=dates[4],
                              entry_price=100.1, exit_price=103.1, shares=1,
                              vix_regime="Missing")
        known = market.bar_time[13] + FIVE_MINUTES // 2
        trade, _ = prepare_trade(row, market, dates, {"entry_at": known})
        self.assertFalse(trade.entry_approximate)
        np.testing.assert_array_equal(trade.entry_bars, [14, 15])
        extra = dates[3] + pd.Timedelta(hours=12)
        trade, reason = prepare_trade(row, market, dates.union([extra]), {})
        self.assertIsNone(trade)
        self.assertEqual(reason, "missing candle session during hold")

    def test_prior_close_and_paired_interval(self):
        dates, _ = fixture()
        vix = pd.DataFrame({"close": [19., 24.], "change_5d": [-.1, .1]}, index=dates[:2])
        tags = attach_vix(pd.DataFrame({"entry": [dates[1], dates[2]]}), vix)
        self.assertEqual(tags.vix_regime.tolist(), ["VIX < 20, falling", "VIX 20+, flat or rising"])
        paths = DailyPaths(np.ones(30) * 4, np.ones((40, 30)) * 3)
        np.testing.assert_allclose(bootstrap_advantage(paths, 10, 100, np.random.default_rng(3)), [30, 30])
        self.assertEqual(tail_stats(10., np.array([9.999, 10.004]))["mc_tail_count"], 2)

    def test_two_ticker_population_is_counted_once(self):
        dates, market = fixture()
        journal = pd.DataFrame(
            [
                {"row": 21+i, "ticker": ticker, "entry": dates[day], "exit": dates[day+1],
                 "entry_price": 100.1, "exit_price": 103.1, "shares": 10.}
                for i, (ticker, day) in enumerate([("AAA", 1), ("BBB", 8)])
            ]
        )
        vix = pd.DataFrame({"close": 19., "change_5d": -.1}, index=dates)
        args = SimpleNamespace(post_start="2026-08-01", window_days=2, simulations=40,
                               seed=11, slippage_bps=5, commission_per_order=2,
                               block_days=2, bootstrap_runs=40)
        scopes, exclusions = analyze(journal, vix, {"AAA": market, "BBB": market}, {}, args)
        self.assertFalse(exclusions)
        for data, count in ((scopes["all"], 2), (scopes["post"], 1)):
            self.assertEqual([row["trades"] for row in data["overview"]], [count] * 3)
            self.assertEqual(len(data["runs"]), 120)
            self.assertEqual(len(data["tickers"]), count * 3)
            for row in data["overview"]:
                ticker_sum = sum(item["mpo_pnl"] for item in data["tickers"] if item["test"] == row["test"])
                self.assertAlmostEqual(row["mpo_pnl"], ticker_sum)
        html = render(scopes, vars(args) | {"covered_tickers": 2}, 0, {})
        self.assertEqual(html.count("All eligible tickers"), 1)
        self.assertEqual(html.count('<section id="tickers">'), 1)


if __name__ == "__main__":
    unittest.main()
