# MPO versus random trades

This report answers one question: **Did MPO’s recorded trades make more than random trades in the same tickers, with similar entry dates and the same holding lengths?**

## Run on Jerry’s Mac

Unzip the package. In Terminal, go to its folder and install the requirements.

```bash
cd ECP_MPO_Live_Research_V1
python -m pip install -r requirements.txt
mkdir -p data/prices
```

Put the live journal and VIX file in the project folder. Put every available five-minute IBKR ticker CSV in `data/prices/`. Keep each optional manifest beside its matching CSV.

Run all tickers that have matching candles.

```bash
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices \
  --ticker ALL \
  --simulations 2000 \
  --out results_timing

open results_timing/research_report.html
```

Use `--ticker AAOI` to run one ticker. The default comparison uses a ±2 trading-session entry window, a same-length holding period, the original share counts, 5 bps slippage and $2 commission per order. Override the window or costs with `--window-days`, `--slippage-bps` and `--commission-per-order`.

The five-minute file timestamps are bar starts. UTC is assumed unless the timestamp column is named `datetime_et`. Price coverage determines which journal trades can be matched. The recent period starts August 1, 2026 by default. It is a holdout only if the tested rules and ticker set were fixed before then.

## What the report means

- **MPO net P&L** applies the same modeled costs to recorded journal entry and exit prices.
- **Random median** is the median net dollar result across simulations. Each simulation redraws entry and exit bars for all matched trades.
- **Dollar gap** is MPO P&L minus the random median.
- **MC rank** is the percentage of simulated portfolios with lower P&L. It is a rank against this random-trade rule, not the probability MPO has skill.
- **95% gap interval** resamples ten-session blocks of paired daily P&L paths 1,000 times. If it crosses zero, the dollar advantage is uncertain under this model.
- **Maximum drawdown** is the largest peak-to-trough dollar drop in daily cumulative P&L.
- **VIX** groups trades by the last close before entry, with level split at 20 and five-session direction.

The headline gives the dollar gap, matched-trade count, MC rank and interval. The ticker table shows P&L and drawdown per ticker. VIX results show where the gap varies by prior market conditions. Small groups are descriptive.

## Simulation rule

For every closed journal trade, choose a random regular-session five-minute entry open within the selected ±N trading-session window. Exit at a random five-minute close after the same number of trading sessions as the recorded trade. Same-day exits occur after the chosen entry bar. Use the same shares and cost assumptions for recorded and simulated trades. Add overlapping positions into one portfolio.

The journal trade dates and prices are the MPO reference. We do not rerun MPO or need its exact signal timestamp for this combined comparison. The test compares the complete entry/exit process together, so it does not say which side contributes more. Results depend on the date window, candle coverage, journal price basis, costs and ticker selection.

## Output files

- `research_report.html` — readable full-period and recent-period summary, ticker drawdowns, and VIX table.
- `timing_overview.csv` — main P&L comparison, MC rank, interval and drawdown.
- `timing_by_ticker.csv` — per-ticker P&L, MC rank and drawdowns.
- `timing_by_vix.csv` — P&L comparison by prior-close VIX regime.
- `timing_random_runs.csv` — combined portfolio result for each simulation.
- `timing_exclusions.csv` — journal trades excluded from the match and the reason.
- `timing_summary.json` — settings, price coverage, input hashes and summary metrics.

Run code checks with `python -m unittest test_timing`.
