#!/usr/bin/env python3
"""Run the ECP live trade timing study and write a standalone HTML report."""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from research_inputs import load_journal, load_vix
from timing_analysis import analyze, load_market
from timing_report import render


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", type=Path, required=True)
    parser.add_argument("--vix", type=Path, required=True)
    parser.add_argument("--prices-dir", type=Path, default=Path("data/prices"))
    parser.add_argument("--ticker", default="ALL", help="ALL or a single ticker")
    parser.add_argument("--simulations", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--window-days", type=int, default=2, help="Entry window for combined timing")
    parser.add_argument("--post-start", default="2026-08-01", help="Recent-period entry cutoff (YYYY-MM-DD)")
    parser.add_argument("--slippage-bps", type=float, default=5.0)
    parser.add_argument("--commission-per-order", type=float, default=2.0)
    parser.add_argument("--block-days", type=int, default=10)
    parser.add_argument("--bootstrap-runs", type=int, default=1000)
    parser.add_argument("--out", type=Path, default=Path("results_timing"))
    args = parser.parse_args()
    if (min(args.simulations, args.block_days, args.bootstrap_runs) < 1
            or not (args.seed >= 0 and args.window_days >= 0
                    and 0 <= args.slippage_bps < float("inf")
                    and 0 <= args.commission_per_order < float("inf"))):
        parser.error("Use positive run and block counts and finite nonnegative costs, seed and window")
    try:
        from datetime import date
        args.post_start = date.fromisoformat(args.post_start).isoformat()
        pd.Timestamp(args.post_start).as_unit("ns")
    except (ValueError, OverflowError):
        parser.error("--post-start needs a supported date in YYYY-MM-DD format")
    args.ticker = args.ticker.strip().upper()
    return args


def write_csv(output, filename, rows, columns):
    path = output / filename
    temporary = path.with_suffix(".csv.tmp")
    pd.DataFrame(rows, columns=columns).to_csv(temporary, index=False)
    temporary.replace(path)


def write_text(path, content):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def main():
    args = parse_args()
    journal, quality = load_journal(args.journal)
    if args.ticker != "ALL":
        journal = journal[journal.ticker.eq(args.ticker)]
        if journal.empty:
            raise SystemExit(f"No closed journal trades for {args.ticker}")
    markets, price_metadata, market_errors, duplicates = load_market(args.prices_dir, set(journal.ticker))
    scopes, exclusions = analyze(journal, load_vix(args.vix), markets, args)
    settings = {
        **{key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()},
        "covered_tickers": len(markets),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    base = ["scope", "test", "trades", "mpo_pnl", "random_median_pnl", "advantage",
            "mc_rank", "mc_tail_count", "mc_p", "simulations"]
    records = (
        ("overview", "timing_overview.csv", base + [
            "approximate", "interval_low", "interval_high", "mpo_drawdown", "random_median_drawdown"
        ]),
        ("tickers", "timing_by_ticker.csv", base + [
            "ticker", "approximate", "mpo_drawdown", "random_median_drawdown"
        ]),
        ("vix", "timing_by_vix.csv", base + ["regime"]),
        ("runs", "timing_random_runs.csv", ["scope", "test", "run", "pnl", "drawdown"]),
        ("exclusions", "timing_exclusions.csv", ["scope", "test", "row", "ticker", "reason"]),
    )
    for key, file, columns in records:
        rows = []
        for scope, result in scopes.items():
            for item in result[key]:
                row = {"scope": scope, **item}
                if key == "overview":
                    row["interval_low"], row["interval_high"] = row.get("interval") or (None, None)
                rows.append(row)
        if key == "exclusions":
            rows.extend({"scope": "base", **row} for row in exclusions)
        write_csv(args.out, file, rows, columns)
    summary = {
        "settings": settings,
        "journal_quality": quality,
        "input_sha256": {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (args.journal, args.vix)
        },
        "prices": price_metadata,
        "price_errors": market_errors,
        "duplicate_price_files": duplicates,
        "base_exclusions": len(exclusions),
        "scopes": {
            scope: {key: value for key, value in result.items() if key not in ("runs", "exclusions")}
            for scope, result in scopes.items()
        },
    }
    write_text(args.out / "timing_summary.json", json.dumps(summary, indent=2, allow_nan=False))
    report = args.out / "research_report.html"
    write_text(report, render(scopes, settings, len(exclusions), market_errors))
    print(json.dumps({
        "report": str(report),
        "live_journal_trades": len(journal),
        "price_tickers_loaded": len(markets),
        "matched_trades_by_test": {
            scope: {row["test"]: row["trades"] for row in data["overview"]} for scope, data in scopes.items()
        },
    }, indent=2))


if __name__ == "__main__":
    main()
