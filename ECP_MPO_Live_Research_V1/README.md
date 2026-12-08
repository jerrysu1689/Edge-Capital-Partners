# ECP MPO Research V1.6 — Live Journal Research & Validation

**A single runnable package:** live journal ingestion, comprehensive row-level audit, deterministic five-minute Monte Carlo, a legacy simulation mode, VIX analysis, baseline reconciliation, and an offline interactive HTML report. No TradingView dependency. V2 can add TradingView MCP separately.

**What has actually been implemented:** Five-minute random entry/exit bar sampling modeled on Claude's `ladder2.py`; audit of every journal ticker record; ±2/5/10/20 trading-session tests; before/after August 1, 2026 splits; per-ticker and combined outcomes, VIX prior-close regimes and a descriptive VIX-change regression. **Not implemented:** daily account NAV, broker fill reconciliation, true risk-adjusted benchmark metrics, or complete B1–B16 reproduction. These cannot be fabricated from closed trades alone.

## 1 — Quick start (Mac, Python 3.10+)

Keep **all of your 18 ticker CSVs** in `data/prices/`, plus their optional `_manifest.json` files. Do not replace your complete `data/prices/` with the AAOI-only example from this ZIP. Keep the workbook and VIX CSV in the project folder.

```bash
python -m pip install -r requirements.txt
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices \
  --ticker all \
  --mc-method claude_baseline \
  --simulations 2000 --seed 11 \
  --window-days 2 --ladder \
  --out results
open results/research_report.html
open results/journal_audit.html
```

**What the ZIP includes:** the source live Excel, VIX CSV, AAOI five-minute CSV and matching manifest, Python research and audit code, the older `monte_carlo.py` for backward compatibility, tests, and a generated AAOI-only sample HTML report. **Your other 17 price CSVs are not included** because they were visible on your Mac screenshots but not uploaded here.

### Two separate research methods

| Switch | Reference MPO outcome | Randomized trades | Costs | Intended use |
|---|---|---|---|---|
| `--mc-method claude_baseline` (default) | Journal's recorded trade PnL and return | Draw random actual 5-minute entry-bar OPEN within ±N trading sessions; draw random exit-bar CLOSE the same number of trading sessions later | No **additional** costs in either arm, as in Claude B11 | Reproduce original experiment design; not yet the exact input population |
| `--mc-method legacy_session` | Model both MPO and random using first RTH open and last RTH close | Randomize entry trading session within ±N | Configurable 5 bps/side + $2/order by default | Historic V1.5 comparison and regression checking |

Claude's supplied `ladder2.py` draws intraday entry and exit bars using NumPy with seed 11 and reports 2,000 runs per window. His `S.pkl` and `t2.pkl` source populations are missing. Accordingly the new mode **matches the core bar-sampling methodology**, but doesn't guarantee identical samples, return columns, RNG sequence or percentiles. Don't interpret the output as a proof that all 2,824 journal trades or 1,016 selected trades were reproduced.

To compare the previous approach using unchanged input files:

```bash
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices --ticker all \
  --mc-method legacy_session --simulations 2000 --seed 11 \
  --window-days 2 --out results_legacy
```

## 2 — Reading the report

The standalone `results/research_report.html` is the main interface. Start **Overview → Monte Carlo → Validation → VIX → Performance → Methods**. Select a ticker, or ALL; select all/pre-August/post-August periods. The audit is linked from Validation and lives at `results/journal_audit.html`.

**Overview cards prioritize observed evidence**, not win rate: Monte Carlo rank, recent rank, proportion of closed trades with verified price coverage, recorded PnL, random median and random 95th percentile. The buy-and-hold row is identified as **pending daily accounting**, not converted into a bogus number. The strong-looking percentile should always be read together with missing-ticker coverage, recent sample size, exit assumptions and the count of random exceedances.

**Monte Carlo:** Each simulation creates one random alternative for each eligible real reference trade, then sums the alternatives' dollar PnL. All 2,000 runs combine the *same group of tickers*. Individual-ticker ranks are computed separately. We do **not** average ticker percentiles. A 100.00% result means **0 of 2,000 random outcomes matched/exceeded** the reference under that model; it does not imply certainty. The one-sided finite-run tail estimate is `(exceedances + 1)/(N + 1)`.

**VIX Analysis:** Every trade is joined to the last *completed* VIX close before its entry. We classify VIX below/above 20 and its preceding five-trading-session direction. Mean trade returns, profit factor, trade counts and PnL are descriptive. Changes in VIX during trades cannot be used as look-ahead-free entry filters. VIX3M and VVIX are still needed for the full v2 brief's Paper 2.

**Validation:** The full B1–B16 matrix labels tests partial/blocked rather than claiming coverage. The B11 ladder compares our result to Jerry's reference by window and post-August cutoff, but **method and population parity remain unresolved**. Audit output includes exact spreadsheet row IDs and reasons for exclusion.

**Performance:** Journal PnL and profit factor are shown. These are *closed-trade* statistics, not broker-verified daily risk-adjusted portfolio performance. We do not calculate account Sharpe/Sortino, beta, alpha or capital-matched passive returns without the necessary daily account equity, cash, FX, positions and dividend-adjusted benchmarks.

## 3 — Auditing data and source selection

The included workbook has **2,809 ticker-populated rows**, of which **2,774** meet this engine's closed-trade criteria. The exclusions include open/missing exits, exit-before-entry, and records outside the year-coded main block. Jerry's brief says 2,824 closed trades; that cannot be established from this workbook's ticker rows alone. The original Claude `S.pkl` / `t2.pkl` or reference trade-ID list is still required for one-to-one alignment of the 1,016 selected trades.

Each full report run produces `results/journal_audit.html` and `results/journal_row_audit.csv`, `results/journal_exclusion_reasons.csv`, `results/monte_carlo_exclusion_reasons.csv`, and `results/top_100_pnl_differences.csv`. **Important:** modeled reference PnL in the audit is explicitly the *legacy first-session-open/last-session-close* diagnostic; do not compare it with the recorded-reference PnL in the five-minute Monte Carlo mode as if both were the same estimator.

## 4 — Output inventory

| File | Purpose |
|---|---|
| `results/research_report.html` | Main offline HTML with contextual metric definitions |
| `results/journal_audit.html` | Standalone audit of journal inclusion and exclusion |
| `results/summary.json` | Settings, input hashes, core results |
| `results/monte_carlo_by_scope.csv` | All / pre / post distributions and reference percentiles |
| `results/monte_carlo_by_ticker.csv` | Per-ticker outcomes |
| `results/monte_carlo_runs.csv`, `monte_carlo_runs_pre.csv`, `monte_carlo_runs_post.csv` | Per-run random PnL and mean returns |
| `results/mc_reconciliation.csv` | Jerry reference vs reproduced outcomes at each requested entry window |
| `results/market_data_coverage.csv` | Available, missing and skipped ticker histories |
| `results/baseline_reconciliation.csv` | Status of B1–B16 research targets |
| `results/journal_row_audit.csv` | Every Excel ticker row and exclusion rationale |
| `results/vix_regime_analysis.csv` | VIX regime return, profit factor, sample size and PnL |
| `results/performance_by_ticker.csv` | Recorded journal performance by ticker |

## 5 — Glossary and formulas

| Measure | Calculation | Correct interpretation |
|---|---|---|
| **Monte Carlo percentile** | `100 × count(random_PnL < reference_PnL) / N` | Percent of *simulated* portfolios below MPO. Not probability that MPO has a true edge. |
| **Empirical upper-tail p** | `(count(random_PnL ≥ MPO_PnL)+1)/(N+1)` | Finite-run tail frequency conditional on data, null model and selection; **not** future success probability. |
| **Out-of-sample** | Here: reference entries on/after Aug 1, 2026 | A calendar split; ticker selection can still induce selection bias. |
| **Eligible trades** | Closed reference trades with entry/exit market sessions and valid random windows | Coverage of the tested subsample, not all journal positions. |
| **Random median PnL** | Median of the N summed portfolio alternatives | Typical randomized dollar outcome under the specified rules. |
| **Random p95 PnL** | 95th percentile of randomized summed PnL | Only ~5% of alternatives score above this threshold. |
| **Profit factor** | Sum of winning trade PnL / absolute sum of losing trade PnL | Gross win-to-loss ratio; says nothing by itself about variance, market beta or leverage. |
| **Trade-level mean return** | Average of individual trade PnL / recorded trade cost | Not a daily or annualized portfolio return. |
| **Mark-to-market NAV** | Daily marked positions + cash – liabilities | Necessary for capital-weighted risk/return ratios. Not available from closing trades alone. |
| **Sharpe** | `mean(daily excess return)/std(daily excess return)*sqrt(252)` | Annualized risk-adjusted return; requires daily capital/NAV. |
| **Sortino** | Excess daily return / downside semi-deviation × sqrt(252) | Downside-risk-adjusted return; not profit factor. |
| **Alpha / beta** | Daily excess-return regression against benchmark; alpha × 252 annualized | Requires aligned daily asset returns, capital and benchmark. |
| **Maximum drawdown** | Largest drop from past peak in cumulative daily equity | A closed-trade-only drawdown omits open-position risk. |
| **Buy-and-hold** | Dividend-inclusive stock/index total return with equal starting capital, period and relevant costs | Not equivalent to random-entry trades; requires explicit capital and exposure. |
| **VIX prior close** | Last VIX daily close strictly before trade entry | Eligible entry-time predictor; avoids intraday look-ahead. |
| **VIX five-day direction** | Change across the last 5 completed VIX sessions | Entry-time market-volatility regime. |
| **VIX change during holding** | Log VIX move over entry-to-exit interval | Descriptive; unavailable at entry. |

## 6 — Reproduction limits and roadmap

This release is an **integrated and runnable research prototype**, not a claim that all Jerry B1–B16 tests have been fully reproduced. For true benchmark-grade daily Sharpe/Sortino and buy-and-hold, obtain IBKR position-level cash/NAV and FX series, dividend-inclusive price histories, and exit/entry execution timestamps. Exact replication of Claude B11 additionally needs his intermediate selected-trade IDs (`S.pkl`, `t2.pkl`). A future separate rigorous mode can incorporate these sources without altering the Claude-style baseline or rewriting past outputs.

Tests: `python -m unittest discover -p 'test_*.py' -v`.
