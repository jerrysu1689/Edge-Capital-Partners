# Reusable ECP vs Random-Entry Monte Carlo

## Install

```bash
pip install numpy pandas
```

## Example: AAPL

Put `monte_carlo.py`, your OHLCV CSV, and your ECP TradingView trade export in one folder. Then run:

```bash
python monte_carlo.py \
  --ticker AAPL \
  --data "AAPL_1h_adj_2016-11-10_2026-11-30 2.csv" \
  --strategy-trades "ECP_1Skew_SL_TP_v4_NASDAQ_AAPL_2026-11-30 (1).csv" \
  --source-timeframe 60 --timeframe 60 \
  --start 2021-12-01 --end 2026-09-28 \
  --simulations 1000 --target-trades auto \
  --hold-bars 52 --sl 20 --tp 20 \
  --initial-capital 1000000 \
  --commission 2 --slippage-ticks 2 --tick-size 0.01 \
  --out outputs_AAPL
```

Use the full file paths if the CSVs are stored elsewhere.

## Configurable inputs

- `--ticker`: label of the instrument, for result metadata.
- `--data`: historical OHLCV CSV. Must include `open,high,low,close`, and either timezone-aware `timestamp`/`datetime` column or naive Eastern local `datetime_et` column.
- `--strategy-trades`: original TradingView strategy trade export. Parsed as a **fixed** benchmark; the original strategy is not simulated.
- `--source-timeframe`: minutes per candle in source CSV. `--timeframe`: desired simulation candle minutes (equal or integer multiple).
- `--start`, `--end`: test dates. Default `auto` uses first strategy entry and last closed exit dates, respectively. **Set explicit dates to align with the actual TradingView Strategy Tester period.**
- `--simulations`: number of random runs, default 1,000.
- `--target-trades`: default `auto`, reads count of closed ECP trades; or set a custom integer.
- `--hold-bars`: default `auto`, uses median duration in ECP trade export (AAPL sample rounds to 51); set `52` to reproduce previously used random-trader proxy.
- `--sl`, `--tp`: stop and profit target in PERCENT. These are not inferred from trade exports.
- `--entry-prob`: optional fixed entry probability 0..1, otherwise program calibrates it to the target trade count. Probability is held constant across subsequent random seeds.
- `--initial-capital`, `--commission` (dollars/order), `--slippage-ticks`, `--tick-size`: execution assumptions.
- `--seed`: starting seed; `--calibration-samples`: number of calibration runs per probability level.
- `--out`: output directory.

## Output

- `random_runs.csv`: each random seed's PnL, trade count, returns, win rate, drawdown.
- `summary.json`: ECP reference metrics, random quantiles, configurable assumptions, and descriptive percentile.
- `comparison.json`: ECP vs random distribution summary.

## Interpretation and caveats

The comparison is a **hold-time-matched random baseline**, not an exact randomized version of ECP; ECP closes on proprietary indicator signals. Stop / take profit fills use OHLC approximation and are not verified to match TradingView's Bar Magnifier. The source data may be split/dividend adjusted; reconcile this with the strategy export, session, fees and equity sizing before treating the percentile as substantive evidence of strategy skill. This script currently models long-only, one-position-at-a-time trading, with stops/targets specified in percentages (not points). For short-selling or futures point-based stops, a separate engine would be required.
