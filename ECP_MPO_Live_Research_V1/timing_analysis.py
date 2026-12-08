"""Matched randomization for live journal trades with shared cost and close marks."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from research_inputs import NY, discover_price_files, read_ibkr_csv

METHODS = {"combined": "MPO vs random trades"}
REGIMES = (
    "VIX < 20, falling",
    "VIX < 20, flat or rising",
    "VIX 20+, falling",
    "VIX 20+, flat or rising",
    "Missing",
)
EXECUTION_COLUMNS = ("entry_eligible_at", "entry_at", "exit_at")
FIVE_MINUTES = 5 * 60 * 10**9


@dataclass
class Market:
    dates: pd.DatetimeIndex
    first: np.ndarray
    last: np.ndarray
    bar_day: np.ndarray
    bar_time: np.ndarray
    open: np.ndarray
    close: np.ndarray
    low: np.ndarray
    high: np.ndarray

    @property
    def day_close(self):
        return self.close[self.last]


@dataclass
class Trade:
    row: int
    ticker: str
    entry: int
    exit: int
    entry_price: float
    exit_price: float
    shares: float
    vix_regime: str
    entry_bars: np.ndarray
    exit_bars: np.ndarray
    entry_approximate: bool
    exit_approximate: bool


@dataclass
class DailyPaths:
    observed: np.ndarray
    random: np.ndarray

    @classmethod
    def empty(cls, sessions, runs):
        return cls(np.zeros(sessions), np.zeros((runs, sessions)))

    def include(self, market, calendar_indices, trade, entry_bars, exit_bars, fees):
        mark_trade(
            self.observed[None, :], market.day_close, calendar_indices,
            np.array([trade.entry]), np.array([trade.exit]),
            trade.entry_price, trade.exit_price, trade.shares, *fees,
        )
        entry = market.bar_day[entry_bars] if entry_bars is not None else trade.entry
        exit = market.bar_day[exit_bars] if exit_bars is not None else trade.exit
        entry_price = market.open[entry_bars] if entry_bars is not None else trade.entry_price
        exit_price = market.close[exit_bars] if exit_bars is not None else trade.exit_price
        mark_trade(
            self.random, market.day_close, calendar_indices, entry, exit,
            entry_price, exit_price, trade.shares, *fees,
        )


def load_market(price_dir, tickers):
    files, duplicates = discover_price_files(price_dir)
    markets, metadata, errors = {}, {}, {}
    for ticker in sorted(tickers & files.keys()):
        path = files[ticker]
        try:
            bars, info = read_ibkr_csv(path, path.with_name(path.stem + "_manifest.json"))
            if info["manifest_status"] == "ROW COUNT MISMATCH":
                raise ValueError("manifest bar count mismatch")
            clock = bars.time.dt.hour * 60 + bars.time.dt.minute
            bars = bars[bars.time.dt.dayofweek.lt(5) & clock.ge(570) & clock.lt(960)]
            stamp = bars.time.to_numpy(dtype="datetime64[ns]").view(np.int64)
            dates, first, codes = np.unique(
                bars.day.to_numpy(dtype="datetime64[ns]"),
                return_index=True, return_inverse=True,
            )
            stride = np.diff(stamp)[np.diff(codes) == 0]
            if not len(stride) or np.median(stride) != FIVE_MINUTES:
                raise ValueError("expected five-minute regular-session OHLC bars")
            if np.any(stride % FIVE_MINUTES):
                raise ValueError("inconsistent five-minute timestamps")
            prices = bars[["open", "close", "low", "high"]].to_numpy()
            if (not np.isfinite(prices).all() or np.any(prices <= 0)
                    or np.any(prices[:, :2] < prices[:, 2, None] - 1e-7)
                    or np.any(prices[:, :2] > prices[:, 3, None] + 1e-7)):
                raise ValueError("invalid OHLC prices")
            markets[ticker] = Market(
                pd.DatetimeIndex(dates), first, np.r_[first[1:], len(bars)] - 1,
                codes, stamp, *prices.T,
            )
            metadata[ticker] = info
        except (ValueError, OSError) as exc:
            errors[ticker] = str(exc)
    return markets, metadata, errors, duplicates


def attach_vix(trades, vix):
    sessions = vix.index.values
    index = np.searchsorted(sessions, trades.entry.to_numpy(dtype="datetime64[ns]"), side="left") - 1
    state = np.full(len(trades), REGIMES[-1], dtype=object)
    covered = index >= 0
    close = vix.close.to_numpy()[index[covered]]
    trend = vix.change_5d.to_numpy()[index[covered]]
    labels = np.asarray(REGIMES, dtype=object)
    code = 2 * (close >= 20) + (trend >= 0)
    state[covered] = np.where(np.isfinite(close) & np.isfinite(trend), labels[code], labels[-1])
    return trades.assign(vix_regime=state)


def read_executions(path, trades):
    if path is None:
        return {}
    executions = pd.read_csv(path)
    if "row" not in executions or not set(EXECUTION_COLUMNS).intersection(executions):
        raise ValueError("Execution CSV needs row and at least one timestamp column")
    rows = pd.to_numeric(executions.row, errors="raise")
    if rows.isna().any() or rows.mod(1).ne(0).any() or rows.duplicated().any():
        raise ValueError("Execution CSV needs unique integer journal row numbers")
    journal = trades.set_index("row")
    result = {}
    for i, row in enumerate(rows.astype(int)):
        if row not in journal.index:
            raise ValueError(f"Execution row {row} does not match a closed journal trade")
        matched = journal.loc[row]
        times = {}
        for column in EXECUTION_COLUMNS:
            cell = executions[column].iloc[i] if column in executions else None
            if pd.isna(cell) or not str(cell).strip():
                continue
            timestamp = pd.Timestamp(cell)
            if pd.isna(timestamp) or timestamp.tzinfo is None:
                raise ValueError(f"Execution row {row}, {column}: include UTC or a timezone offset")
            local = timestamp.tz_convert(NY)
            day = local.tz_localize(None).normalize()
            if (column == "entry_eligible_at" and day > matched.entry
                    or column == "entry_at" and day != matched.entry
                    or column == "exit_at" and day != matched.exit):
                raise ValueError(f"Execution row {row}, {column}: date disagrees with journal")
            if column != "entry_eligible_at" and not (570 <= local.hour * 60 + local.minute <= 960):
                raise ValueError(f"Execution row {row}, {column}: fill is outside regular hours")
            times[column] = local.value
        if "entry_at" in times and times.get("entry_eligible_at", times["entry_at"]) > times["entry_at"]:
            raise ValueError(f"Execution row {row}: eligibility is after the entry fill")
        if "exit_at" in times and times["exit_at"] <= times.get(
            "entry_at", times.get("entry_eligible_at", -1)
        ):
            raise ValueError(f"Execution row {row}: exit must follow entry")
        result[row] = times
    return result


def session_bars(market, day):
    return np.arange(market.first[day], market.last[day] + 1)


def price_touches(market, bars, price):
    return bars[(market.low[bars] - 1e-7 <= price) & (market.high[bars] + 1e-7 >= price)]


def prepare_trade(row, market, calendar, times):
    entry, exit = market.dates.get_indexer([row.entry, row.exit])
    if entry < 0 or exit < 0:
        return None, "missing entry or exit session"
    if calendar.get_loc(row.exit) - calendar.get_loc(row.entry) != exit - entry:
        return None, "missing candle session during hold"
    en = session_bars(market, entry)
    ex = session_bars(market, exit)
    entry_open = market.bar_time[en]
    exit_open = market.bar_time[ex]
    exit_close = exit_open + FIVE_MINUTES
    en_touch = price_touches(market, en, row.entry_price)
    ex_touch = price_touches(market, ex, row.exit_price)
    if (not len(en_touch)
            and not market.low[en].min() - 1e-7 <= row.entry_price <= market.high[en].max() + 1e-7):
        return None, "journal entry price outside market session range"
    if (not len(ex_touch)
            and not market.low[ex].min() - 1e-7 <= row.exit_price <= market.high[ex].max() + 1e-7):
        return None, "journal exit price outside market session range"

    entry_time = times.get("entry_at")
    eligible_at = times.get("entry_eligible_at", entry_time)
    entry_approximate = eligible_at is None
    if eligible_at is None and len(en_touch):
        eligible_at = market.bar_time[en_touch[0]] + FIVE_MINUTES
    entry_candidates = en[entry_open >= eligible_at] if eligible_at is not None else en[:0]
    exit_candidates = ex
    exit_approximate = False
    if entry == exit:
        # Known exit fixes the upper bound. When inferred, use the start of the
        # first possible exit bar so an entry cannot knowingly follow that exit.
        plausible_entry_lower = entry_time
        plausible_entry_upper = entry_time
        if entry_time is None and len(en_touch):
            plausible_entry_lower = market.bar_time[en_touch[0]]
            plausible_entry_upper = plausible_entry_lower + FIVE_MINUTES
        actual_lower = plausible_entry_lower if plausible_entry_lower is not None else eligible_at
        if actual_lower is not None:
            ex_touch = ex_touch[market.bar_time[ex_touch] + FIVE_MINUTES > actual_lower]
        latest_entry = times.get("exit_at")
        if latest_entry is None and len(ex_touch):
            latest_entry = market.bar_time[ex_touch[0]]
        entry_candidates = (
            entry_candidates[market.bar_time[entry_candidates] < latest_entry]
            if latest_entry is not None else entry_candidates[:0]
        )
        exit_candidates = ex[exit_close > plausible_entry_upper] if plausible_entry_upper is not None else ex[:0]
        entry_approximate |= "exit_at" not in times
        exit_approximate = entry_time is None
    return Trade(
        row.row, row.ticker, entry, exit, row.entry_price, row.exit_price, row.shares,
        row.vix_regime, entry_candidates, exit_candidates, entry_approximate, exit_approximate,
    ), None


def random_bars(method, trade, market, days, window, rng, runs, date_index):
    hold = trade.exit - trade.entry
    lo = max(0, trade.entry - window, market.dates.searchsorted(days[0]))
    hi = min(trade.entry + window + 1, market.dates.searchsorted(days[-1], side="right") - hold)
    candidates = np.arange(lo, max(lo, hi))
    # Missing sessions must not shorten a trading-session hold.
    candidates = candidates[date_index[candidates + hold] - date_index[candidates] == hold]
    if not len(candidates):
        return None
    opens = np.concatenate([session_bars(market, session) for session in candidates])
    entry_bars = rng.choice(opens, runs)
    exit_session = market.bar_day[entry_bars] + hold
    first_exit = market.first[exit_session]
    if hold == 0:
        # A bar's close follows its open, including on the selected entry bar.
        first_exit = entry_bars
    exit_bars = rng.integers(first_exit, market.last[exit_session] + 1)
    return entry_bars, exit_bars


def mark_trade(pnl, closes, global_index, entry, exit, entry_price, exit_price, shares, slip, commission):
    """Mark from entry to first close, daily to next close, and finally to exit."""
    entry, exit, entry_price, exit_price = (
        np.broadcast_to(array, (len(pnl),)) for array in (entry, exit, entry_price, exit_price)
    )
    rows = np.arange(len(pnl))
    open_fee = commission + shares * entry_price * slip
    close_fee = commission + shares * exit_price * slip
    for offset in range(int((exit - entry).max()) + 1):
        active = entry + offset <= exit
        day = entry[active] + offset
        finishing = day == exit[active]
        opening = offset == 0
        earlier = entry_price[active] if opening else closes[day - 1]
        current = np.where(finishing, exit_price[active], closes[day])
        change = shares * (current - earlier)
        if opening:
            change -= open_fee[active]
        change -= np.where(finishing, close_fee[active], 0)
        pnl[rows[active], global_index[day]] += change


def drawdown(pnl):
    cumulative = pnl.cumsum(axis=-1)
    peaks = np.maximum.accumulate(np.maximum(cumulative, 0), axis=-1)
    return (peaks - cumulative).max(axis=-1)


def tail_stats(observed, random):
    median = np.median(random)
    # Currency comparisons are to the nearest cent, including ties.
    tails = int(np.count_nonzero(np.round(random, 2) >= round(float(observed), 2)))
    return {
        "mpo_pnl": float(observed),
        "random_median_pnl": float(median),
        "advantage": float(observed - median),
        "mc_rank": 100 * (len(random) - tails) / len(random),
        "mc_tail_count": tails,
        "mc_p": (tails + 1) / (len(random) + 1),
        "simulations": len(random),
    }


def bootstrap_advantage(paths, block_days, repeats, rng):
    """Re-score median-random advantage on paired moving blocks of daily P&L."""
    n = len(paths.observed)
    if n < 2 * block_days:
        return None
    blocks = (n + block_days - 1) // block_days
    starts = rng.integers(0, n, size=(repeats, blocks))
    indexes = ((starts[:, :, None] + np.arange(block_days)) % n).reshape(repeats, -1)[:, :n]
    counts = np.zeros((repeats, n))
    np.add.at(counts, (np.arange(repeats)[:, None], indexes), 1)
    resampled = counts @ paths.observed - np.median(counts @ paths.random.T, axis=1)
    return [float(bound) for bound in np.quantile(resampled, (0.025, 0.975))]


def run_scope(trades, markets, days, all_days, window, runs, seed, fees, block_days, bootstrap_runs):
    scope = {"overview": [], "tickers": [], "vix": [], "runs": [], "exclusions": []}
    if not len(days):
        return scope
    date_index = {ticker: all_days.get_indexer(market.dates) for ticker, market in markets.items()}
    scope_offset = all_days.get_loc(days[0])
    for index, method in enumerate(METHODS):
        rng = np.random.default_rng(np.random.SeedSequence([seed, index]))
        portfolio = DailyPaths.empty(len(days), runs)
        vix = {}
        count = approximations = 0
        for ticker, group in trades.items():
            market = markets[ticker]
            ticker_paths = DailyPaths.empty(len(days), runs)
            used = approximate = 0
            for trade in group:
                entry, exit = market.dates[[trade.entry, trade.exit]]
                if entry < days[0] or exit > days[-1]:
                    continue
                bars = random_bars(method, trade, market, days, window, rng, runs, date_index[ticker])
                if bars is None:
                    scope["exclusions"].append(
                        {"row": trade.row, "ticker": ticker, "test": method, "reason": "no eligible alternative bars"}
                    )
                    continue
                en, ex = bars
                indices = date_index[ticker] - scope_offset
                # Build a trade's daily paths once. Reuse its realized P&L for VIX.
                ticker_start = date_index[ticker][trade.entry] - scope_offset
                ticker_end = date_index[ticker][trade.exit] - scope_offset
                if en is not None:
                    ticker_start = min(ticker_start, int(indices[market.bar_day[en]].min()))
                if ex is not None:
                    ticker_end = max(ticker_end, int(indices[market.bar_day[ex]].max()))
                trade_paths = DailyPaths.empty(ticker_end - ticker_start + 1, runs)
                trade_paths.include(market, indices - ticker_start, trade, en, ex, fees)
                span = slice(ticker_start, ticker_end + 1)
                ticker_paths.observed[span] += trade_paths.observed
                ticker_paths.random[:, span] += trade_paths.random
                if trade.vix_regime not in vix:
                    vix[trade.vix_regime] = [0, 0.0, np.zeros(runs)]
                regime = vix[trade.vix_regime]
                regime[0] += 1
                regime[1] += trade_paths.observed.sum()
                regime[2] += trade_paths.random.sum(axis=1)
                used += 1
                approximate += 0
            if used == 0:
                continue
            scope["tickers"].append(path_summary(ticker_paths, method, used, approximate, ticker=ticker))
            portfolio.observed += ticker_paths.observed
            portfolio.random += ticker_paths.random
            count += used
            approximations += approximate

        if not count:
            continue
        summary = path_summary(portfolio, method, count, approximations)
        interval = bootstrap_advantage(
            portfolio, block_days, bootstrap_runs,
            np.random.default_rng(np.random.SeedSequence([seed, index, 1])),
        )
        summary["interval"] = interval
        scope["overview"].append(summary)
        for regime, (n, observed, random) in sorted(vix.items()):
            scope["vix"].append(
                {"test": method, "regime": regime, "trades": n, **tail_stats(observed, random)}
            )
        scope["runs"].extend(
            {"test": method, "run": run, "pnl": float(pnl), "drawdown": float(drop)}
            for run, (pnl, drop) in enumerate(zip(portfolio.random.sum(axis=1), drawdown(portfolio.random)), 1)
        )
    return scope


def path_summary(paths, method, trades, approximate, **group):
    return {
        "test": method,
        **group,
        "trades": trades,
        "approximate": approximate,
        **tail_stats(paths.observed.sum(), paths.random.sum(axis=1)),
        "mpo_drawdown": float(drawdown(paths.observed)),
        "random_median_drawdown": float(np.median(drawdown(paths.random))),
    }


def analyze(journal, vix, markets, args):
    tagged = attach_vix(journal, vix)
    calendar = pd.DatetimeIndex([])
    for market in markets.values():
        calendar = calendar.union(market.dates)
    calendar = calendar.sort_values()
    groups, exclusions = {}, []
    for row in tagged.itertuples(index=False):
        market = markets.get(row.ticker)
        if market is None:
            exclusions.append({"row": row.row, "ticker": row.ticker, "reason": "no usable five-minute market data"})
            continue
        trade, reason = prepare_trade(row, market, calendar, {})
        if trade is None:
            exclusions.append({"row": row.row, "ticker": row.ticker, "reason": reason})
        else:
            groups.setdefault(row.ticker, []).append(trade)

    study = calendar[(calendar >= journal.entry.min()) & (calendar <= journal.exit.max())]
    cut = pd.Timestamp(args.post_start)
    output = {}
    for index, (scope, selected) in enumerate((
        ("all", study),
        ("post", study[study >= cut]),
    )):
        selection = journal if scope == "all" else journal[journal.entry >= cut]
        output[scope] = {
            **run_scope(groups, markets, selected, calendar, args.window_days,
                        args.simulations, args.seed + 10_000 * index,
                        (args.slippage_bps / 10_000, args.commission_per_order),
                        args.block_days, args.bootstrap_runs),
            "journal_trades": len(selection),
            "journal_tickers": selection.ticker.nunique(),
            "first": selected[0].date().isoformat() if len(selected) else None,
            "last": selected[-1].date().isoformat() if len(selected) else None,
        }
    return output, exclusions
