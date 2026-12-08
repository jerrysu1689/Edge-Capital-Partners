# ECP MPO — Live Research Engine V1.4

**A research and validation tool, not a trading recommendation.** This repository analyzes ECP's **live long-only equity trades**, using Jerry's Excel journal, independently collected IBKR intraday market prices, and daily VIX. V1 does **not** connect to TradingView. A future V2 may add TradingView MCP as another input adapter.

## Quick start on macOS (Python 3.10+)

1. Keep the journal, VIX CSV, and every available 5-minute ticker CSV. Put price files in `data/prices/`; leave manifests beside matching CSVs.
2. In the project folder run:

```bash
python -m pip install -r requirements.txt
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices \
  --ticker all \
  --simulations 2000 \
  --seed 11 \
  --window-days 2 \
  --ladder \
  --out results
open results/research_report.html
```

For a quick one-ticker check, set `--ticker AAOI` and omit `--ladder`. The included example market-data folder contains **only AAOI**. To reproduce combined-ticker analysis, keep your local repository's other IBKR CSVs; the package does not invent or download them.

## Read the report in this order

**Overview → Monte Carlo → Validation → VIX → Performance → Methods.** Use the top filters to switch between all covered trade records, pre-August 2026 and entries from August 2026 onward, and to select tickers.

### Overview: Is MPO reliable compared with random or buy-and-hold?

The overview is a **research readiness scorecard**, not a single composite confidence score. It shows:

| Headline | Exactly what it means | How to interpret |
|---|---|---|
| Evidence status | Whether the available tests suffice for a validated edge claim | **Research incomplete** until fills, coverage, OOS and benchmark methodology reconcile |
| Random-entry percentile | Rank of modeled MPO dollar PnL against matched-date random-entry runs | A high rank is encouraging *under the chosen null model*, not probability of future success |
| Empirical tail p | `(runs with random PnL >= MPO PnL + 1)/(N + 1)` | A simulation-tail estimate conditional on choices and sample; not a probability the hypothesis is true |
| Out-of-sample percentile | Same comparison for journal trades entered on/after 2026-08-01 | More relevant for robustness; check number of eligible trades and ticker-selection history |
| MC trade coverage | Eligible price-matched trades divided by closed trades in selected view | A result for 18 price-covered tickers is **not** a full 222-ticker book result |
| MPO vs buy-and-hold | A total-return, equal-capital and equal-period passive stock/index comparison | **Not calculated** in this package. Do not substitute random-entry median for buy-and-hold |
| Risk-adjusted vs buy-and-hold | Same-period daily Sharpe, Sortino, drawdown and appropriate passive reference | **Not calculated** without reliable daily account equity, FX, dividends and exposure |
| Model–journal PnL difference | Modeled MPO trade PnL minus journal-recorded PnL on identical eligible trades | Large differences flag unresolved fill timing, accounting, currency or cost assumptions |

**Interpretation example:** If 2,000 random runs were tested and 96 matched or exceeded MPO, the observed MPO percentile is 95.2%, and the finite-simulation upper-tail p estimate is `(96+1)/(2000+1)` ≈ 0.0485. This is **not** 95.2% certainty that MPO works.

### Monte Carlo: exactly what V1.4 calculates

1. Read each closed, dated, long trade from the ECP journal, including ticker, entry day, exit day and shares.
2. Find its entry/exit sessions in the selected ticker's IBKR five-minute OHLCV history. Exclude any row without both sessions, recording the reason separately.
3. Measure holding duration as **the number of available ticker trading sessions** between the recorded dates.
4. For each random run, choose another entry session within ±`--window-days` sessions of the real entry. Exit that many sessions later. Retain share count.
5. **Current V1.4 proxy:** price both modeled MPO and randomized entries at first regular-session bar **open** and exit at the last regular-session bar **close** on the designated exit date. Apply the same configured per-side slippage and per-order commissions.
6. Sum PnL across the eligible trades for each run; repeat for all seeds. Compare the observed-reference *modeled* total against the random distribution. The combined portfolio run sums matching per-ticker randomized PnL for each run — it **does not** average individual ticker percentile ranks.
7. Repeat for pre-/post-August 2026 and optional ±2, ±5, ±10 and ±20 session windows (`--ladder`).

**Very important: the current MC is not yet Jerry/Claude's exact five-minute bar experiment.** Their original `ladder2.py` selects random *intraday 5-minute entry and exit bars*, while V1.4 uses first-open/last-close conventions. Their random-window tests report **no additional trading costs** on both sides, while V1.4 models costs on both sides. Their source population of 1,016/281 reference trades must be reconciled against V1.4's eligible set. Source runs also use trade-level mean return / dollars; the new v2 research brief requires daily-stream risk metrics. **A numerical percentile match alone does not validate replication.**

The next *methodological* delivery should introduce (a) `claude_baseline` mode mirroring original bar selection / seed / cost treatment; and (b) `rigorous_daily` mode with IBKR-timed fills and mark-to-market return streams. These future modes are **not implemented** in V1.4.

### Validation: reconcile before concluding

The B1–B16 status table is not a completion certificate. Compare `mc_reconciliation.csv` with Jerry's reference. Statuses such as `partial`, `blocked`, and `not_comparable` exist because ticker population, dates and execution conventions do not yet match. Inspect `market_data_coverage.csv` for missing price files and `monte_carlo_by_scope.csv` for model-to-journal gaps and eligible trades. Jerry's v2 main baseline sample is 1,016 matched trades across 18 tickers and 281 recent trades; these are **reference targets**, not numbers injected into our calculations.

### VIX analysis

For every dated journal entry, look up the **latest VIX close strictly before entry** (no future data); use it to classify level (<20 or ≥20) and recent direction (five-session change). Report regime trade count, observed mean return, recorded PnL and profit factor. The additional **VIX change during the holding period** is descriptive and *cannot* be used as a contemporaneous entry predictor. Observed VIX differences are not automatically causal or statistically significant. VIX3M and VVIX histories are still needed for the complete Paper 2 research brief.

### Performance

Journal performance is **closed-trade descriptive accounting**: PnL, mean trade return, win rate and profit factor. It is not an account equity curve. Sharpe, Sortino, market beta, annual alpha, information ratio, capital-weighted buy-and-hold, and max portfolio drawdown must be computed from a verified daily marked-to-market portfolio series with broker cash, costs, currency and position exposure. The report correctly marks these as unavailable today.

## Glossary: common statistical and trading terms

| Term | Definition / calculation | What it does **not** mean |
|---|---|---|
| Closed trade | A trade with an identified entry and exit date | A verified broker execution without IBKR reconciliation |
| Long-only | Buys first, sells later; prices generally must rise for gain | Short selling or futures short exposure |
| Entry window ±2 | Candidate random entry sessions within two actual ticker trading sessions of MPO's entry | Two calendar days; no weekend/holiday exclusion |
| Holding period | Difference between entry and exit *market-session indices* | Exactly the same elapsed clock time |
| Net PnL | Modeled: `shares × (sell_price − buy_price) − modeled commissions`; journal: source-recorded dollar PnL | Same as total account return or a guarantee that source costs are complete |
| Profit factor (PF) | Sum of winning trade PnL ÷ abs(sum of losing trade PnL) | Risk-adjusted outperformance or win probability |
| Win rate | Fraction of profitable trades | Evidence of positive expectancy when losses can be larger than wins |
| Expectancy | Average return or PnL per trade, with stated units | Annualized return or portfolio alpha |
| MC percentile | Share of simulated null outcomes with PnL below the reference | Probability that a trading edge is genuine |
| Empirical upper-tail p | `(1 + # simulations ≥ reference)/(1 + N)` | Adjusted p-value across all tickers/strategies; the current estimate is conditional |
| 95th random percentile | PnL threshold exceeded by about the top 5% of null outcomes | A 95% confidence interval for MPO's true expected return |
| Out of sample (OOS) | Trades after a declared cut date, currently Aug 1, 2026 | Completely unbiased unless ticker/parameter selection was also independent |
| Sharpe | `mean(daily return − daily risk-free) / sd(daily excess return) × √252` | A ratio calculable from just closed trade averages |
| Sortino | Mean daily excess return ÷ downside deviation × √252 | A win-rate proxy |
| Beta | Regression sensitivity of daily excess returns to a specified benchmark | Automatically evidence of alpha |
| Annual alpha | `252 ×` daily regression intercept of excess strategy returns vs benchmark excess returns | Total annual return or a trade-level mean |
| Max drawdown | Worst decline in a daily marked-to-market equity curve from prior peak | Worst single trade loss |
| Buy-and-hold | Passive stock/index invested over comparable dates and capital; use dividends/total return | A random-entry trading strategy |
| Exposure matched | Passive stock exposure at average fraction of strategy capital deployed, cash on remainder | Automatically equivalent if leverage, FX and overlapping trades are ignored |
| VIX | Cboe expected 30-day volatility of S&P 500 option prices | A direct prediction of an individual stock return |
| Point-in-time | Feature information known *before* a trade decision | Same-day closing VIX for a morning entry |
| Model–journal gap | Modeled reference PnL minus original journal PnL | A measured error in MPO's live strategy by itself |
| Multiple testing | Testing many tickers/conditions increases false discoveries | Proof that all favorable results are spurious |

## Commands and configurable fields

```text
--journal                 live trades Excel workbook (required)
--vix                     daily VIX CSV (required)
--prices-dir              folder of ticker candles, default data/prices
--ticker                  all or a particular ticker, default all
--simulations             random runs per comparison, default 2000
--seed                    starting deterministic random seed, default 11
--window-days             2, 5, 10 or 20 trading sessions, default 2
--ladder                  run all four entry windows for B11 comparison
--slippage-bps            modeled bps per side, default 5 (0.05%)
--commission-per-order    modeled USD per buy/sell order, default 2
--out                     results folder, default results
```

Each generated run exports `research_report.html`, `summary.json`, `monte_carlo_by_scope.csv`, `monte_carlo_by_ticker.csv`, `monte_carlo_runs*.csv`, `mc_reconciliation.csv`, `market_data_coverage.csv`, `vix_regime_analysis.csv`, `performance_by_ticker.csv`, `journal_trades_*.csv`, and baseline reconciliation files. They are deterministic for a fixed input set, seed and package version. Archive the source files, code hash and output together for an auditable research record.

## Testing and known limitations

```bash
python test_v1.py
python test_multi_ticker.py
python test_simulator.py
python test_reconciliation.py
```

No proof of full-book edge, no realized buy-and-hold comparison, and no broker-verified daily portfolio Sharpe can be made with the present inputs. The data subset, randomization specification, treatment of corporate actions, broker entry timestamps, execution path (manual vs automated), missing tickers, IBKR account NAV, idle-cash T-bill return and currency conversion must all be validated. Before claiming a strong OOS result, Jerry's Paper 1 criterion is **at least the 90th percentile in dollar PnL with 300+ OOS trades**, matching data and costs. Do not report “100% confidence” even if no simulated run outperforms MPO.

## Version 2 direction

TradingView MCP can be added later as a separate trade-source adapter. It must not change the independent V1 accounting methodology or silently rewrite historical research results.

## V1.5 — Row-level population reconciliation (new)

`research_v1.py` now writes `results/journal_audit.html` plus:

- `journal_row_audit.csv`: every ticker row, exact workbook row, parser inclusion/exclusion and (if market data exists) market-price eligibility and modeled reference PnL.
- `journal_exclusion_reasons.csv`: exclusion counts by pre/post-August period.
- `monte_carlo_exclusion_reasons.csv`: missing ticker CSV, missing entry/exit trading session and eligible counts by period.
- `top_100_pnl_differences.csv`: modeled-vs-journal differences when historical prices are available.
- `journal_audit_summary.json`: counts and reference gaps.

The Validation tab links to `journal_audit.html`. MC algorithm and VIX results are **unchanged** from V1.4.

### Current verified journal findings

The supplied `ECP Live Trades (1).xlsx`, sheet `Trading Strategy (2)`, has **2,809 ticker-populated records**: 2,774 accepted closed, 11 open/missing exit, 6 exit-before-entry and 18 outside the main year-coded table (mostly undated exits). Consequently Jerry's 2,824 closed-trade number cannot be reached by a less restrictive parser on this workbook alone. This strongly suggests a different journal snapshot/source was used in the research brief, but does not prove which.

The supplied Claude source's `load.py` initially selects ticker+TD rows without requiring Year, while its later Monte Carlo scripts load derived `S.pkl` and `t2.pkl`; neither is in the supplied code package. Therefore the exact 1,016-trade reference membership **cannot be established** from source files currently available. The original `S.pkl`/`t2.pkl` or a row-ID list is needed for precise trade-ID reconciliation.

### Run full analysis + audit

```bash
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices --ticker all --simulations 2000 \
  --seed 11 --window-days 2 --ladder --out results
open results/research_report.html
open results/journal_audit.html
```

### Run only audit (fast)

```bash
python journal_audit.py --journal "ECP Live Trades (1).xlsx" --prices-dir data/prices --out results
open results/journal_audit.html
```

If you have 18 ticker CSVs in `data/prices` the audit will recompute the 18-ticker eligibility locally. The included example only has AAOI price data, so it cannot independently validate the combined 979 count from your Mac.
