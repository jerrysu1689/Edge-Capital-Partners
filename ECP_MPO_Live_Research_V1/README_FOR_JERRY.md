# ECP MPO Research V1.7 — Jerry’s operational guide

**Start here:** The V1.7 engine adds daily risk-adjusted research and an MPO versus buy-and-hold page. See `README.md` for copy/paste commands and `METHODOLOGY.md` for all formulas. The original V1.6 procedures below remain relevant to the Claude baseline experiment and trade audit.

## What you need to supply locally

1. `ECP Live Trades (1).xlsx` in the project root.
2. `VIX_index_1_day_RTH1_20060101_20261202.csv` in the root.
3. The IBKR five-minute ticker CSVs and optional manifests inside `data/prices/`. At present, the model uses only ticker histories that match live trade dates.
4. Optional dividend-adjusted SPY/QQQ prices (use `--spy-file` / `--qqq-file` if not auto-discovered).
5. For a credible account-level comparison, the actual capital allocated to this portfolio (`--capital-usd`) and ultimately daily IBKR NAV, FX, and dividends for independent verification.

## Run it

```bash
python -m pip install -r requirements.txt
python research_v1.py --journal "ECP Live Trades (1).xlsx" --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" --prices-dir data/prices --ticker all --mc-method claude_baseline --simulations 2000 --seed 11 --window-days 2 --ladder --capital-usd 1000000 --out results
open results/research_report.html
open results/journal_audit.html
```

`1000000` is an **illustrative research-sleeve capital**, NOT confirmed ECP NAV. Replace with actual committed capital before discussing true account Sharpe.

## Where to look

- **Overview**: high-level evidence with caveats; do not use an observed MC percentile as a probability MPO has a genuine edge.
- **MPO vs Buy-and-Hold**: **new V1.7** daily total return, annualized Sharpe, Sortino, maximum drawdown, random outcome quantiles, comparison against covered-stock passive and exposure-matched passive baskets, and SPY/QQQ if available. A growth-of-$100 chart uses the same dates for available lines.
- **Monte Carlo**: Claude-inspired five-minute random entry/exit B11 reproduction, with seed and ±N session ladder. This is a different experiment from the daily-account simulation in the new tab.
- **VIX Analysis**: actual recorded trade outcomes by VIX state known at the prior close.
- **Validation**: B1–B16 status and differences from Claude reference population.
- **Journal Audit**: exact included and excluded journal rows.

## How to read the verdict

A strong observed percentile is **descriptive evidence**, not a statistically established tradable edge. The actual question is whether MPO beats (1) entry-timing randomization at equal exposure and risk, (2) buy-and-hold of comparable assets at the same capital and dates, and (3) exposure-matched passive benchmarks—**after costs, dividend/FX reconciliation and in fresh out-of-sample records**. Jerry’s 300+ out-of-sample trade threshold applies independently.

## Research input controls and limitations

Costs default to **5 bps per side plus $2 per side** in the daily-account study; Claude-style B11 replication retains its zero-additional-cost baseline. Cash financing defaults to 4.2% annually and changes with `--cash-rate`. If SPY/QQQ files are missing, only those comparisons display Not available: the program does not fetch or fake benchmark returns. The recorded journal entry/exit prices differ from exact broker fill timestamps and the stock basket is selected from known eligible tickers; both limit inference. If the journal has missing ticker history, only the price-covered subset is simulated.

---

# ECP MPO Research V1.6 — Jerry's Run & Review Guide

**Purpose:** Run a repeatable investigation of ECP's **live** long-only equity trades, see whether recorded MPO trades outperform nearby random-entry alternatives, examine VIX conditions, and audit the data. **V1 uses the live trade journal and IBKR candles, not TradingView or MCP.**

**Start here:** This is a research replication tool, not a live trading system, investment signal, or evidence that MPO has a proven edge. The dashboard shows what was measured **and what remains unverified**. The technical notes and equations live in [`README.md`](README.md).

## 1. Where to go and what to put where

Open a terminal in the folder containing `research_v1.py` (for example, `Edge-Capital-Partners/ECP_MPO_Live_Research_V1/`). All commands in this guide assume you're **inside that folder**.

Expected local layout:

```text
ECP_MPO_Live_Research_V1/
├── research_v1.py                 # Main analysis command
├── mc_five_minute.py              # 5-minute matched-entry experiment
├── journal_audit.py               # Excel-row-level audit
├── requirements.txt
├── README.md                      # Technical reference and glossary
├── README_FOR_JERRY.md            # This guide
├── ECP Live Trades (1).xlsx       # PRIVATE — live journal
├── VIX_index_1_day_RTH1_20060101_20261202.csv  # PRIVATE — daily VIX
├── data/
│   └── prices/
│       ├── AAOI_5_mins_RTH1_20210101_20261201.csv
│       ├── AAOI_5_mins_RTH1_20210101_20261201_manifest.json
│       ├── AAPL_5_mins_...csv
│       └── ...other ticker 5-minute IBKR CSVs
└── results/                       # Generated locally by the script
```

**Add or update:**

1. The latest live Excel workbook, named `ECP Live Trades (1).xlsx`, in the project folder (or supply its actual name in `--journal`). The code looks for a worksheet whose name begins with **`Trading Strategy`**.
2. The daily VIX CSV in the project folder (or supply its actual path in `--vix`). VIX is necessary for this command and for VIX analysis, but a ticker need not have candle history to be tagged with VIX.
3. Each ticker's **actual five-minute OHLCV** CSV in `data/prices/`. Put any matching `*_manifest.json` beside its CSV. A manifest is optional; it is metadata for validation, **not** a substitute for price candles.
4. Keep all ticker CSVs in this one directory. The script discovers them from filename/symbol and reports which are eligible. Missing tickers are **excluded from Monte Carlo**, not filled with fabricated prices.

The supplied ZIP contains an **AAOI example**, not the other 17 ticker price files. If updating from an older package, **preserve your existing complete `data/prices/` folder**.

> **Privacy:** Do **not** commit the journal, VIX data, candles, account statements, `results/`, or exported reports to GitHub. The included `.gitignore` protects these paths and data extensions for newly untracked files. It does not erase files already in Git history. Check `git status` and `git diff --cached --name-only` before pushing.

## 2. Installation and first run (Mac)

In Terminal, `cd` into the folder with `research_v1.py`, and run:

```bash
python -m pip install -r requirements.txt
```

To reproduce the Claude-style five-minute **±2 trading-session** baseline **and** its ±5/±10/±20-day sensitivity ladder:

```bash
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices \
  --ticker all \
  --mc-method claude_baseline \
  --simulations 2000 \
  --seed 11 \
  --window-days 2 \
  --ladder \
  --out results
```

When it finishes, open **both** reports:

```bash
open results/research_report.html
open results/journal_audit.html
```

No browser server, API key, TradingView, Supabase, or MCP connection is needed. These files open locally in a browser; the research script regenerates them after each run.

### What to look for in the terminal

The final JSON summary includes:

- `trades`: the number of closed journal records **accepted by this parser**.
- `journal_tickers`: ticker count represented by those records.
- `vix_matched`: number of trades with a valid **previous completed** VIX close.
- `audit.ticker_rows`, `audit.excluded`: source-row audit counts; not the same as Monte Carlo exclusions.
- `mc.method`, `mc.tickers`, `mc.eligible`: selected methodology, covered ticker count, and eligible reference trades.
- `mc.percentile`, `pre_percentile`, `post_percentile`: all / before August 1, 2026 / from August 1, 2026. These are **percentiles relative to the random benchmark**, not probabilities that the strategy works.

**Do not expect the journal count, eligible count, or percentiles to match figures from an earlier workbook or another MC method.** Coverage and methods must be reconciled before comparing conclusions.

## 3. Exactly how to review the HTML dashboard

Use the tabs in the order below. At the top, select **ALL** tickers first, then inspect specific tickers; use **All / Pre-August / Post-August** date filters to check stability. The journal/VIX panels can cover more tickers than Monte Carlo because MC requires candles.

| Tab | What to inspect | How to interpret it |
|---|---|---|
| **Overview** | MC percentile, number of random runs beating MPO, recent percentile, eligible trade coverage, journal PnL, random median/P95, evidence status | A high rank is *relative to the current benchmark*, not demonstrated forecast skill; low coverage and unverified fills keep evidence provisional. |
| **Monte Carlo** | Combined results, individual-ticker results, random PnL distribution/thresholds, original vs random PnL, method/seed/window, recent split | Confirm the selected method is `claude_baseline`, that sufficient tickers and trades are included, and whether the observed result persists after August 1. Do **not** average ticker percentiles to obtain a portfolio percentile. |
| **Validation & Data Quality** | B11 entry-window ladder, B1–B16 status, journal/candle coverage, link to audit | Compare Jerry's published first-pass figures with our results. Mark differences as findings, not as errors to suppress; the source trade selection is not yet identical. |
| **VIX Analysis** | High/low and rising/falling prior-close regimes, number of trades, average return, profit factor, dollar PnL, VIX change during holding | Prior-close regimes are knowable before entry; *during-trade* VIX changes explain outcomes after the fact and are not usable as entry-time forecasts. Check small-sample regimes carefully. |
| **Performance** | Recorded journal PnL, profit factor and results by ticker | These are closed-trade statistics, **not** a broker-verified daily equity curve. Annualized Sharpe, Sortino, alpha, beta and drawdown are not calculated here. |
| **Methods** | Exact definitions, equations and study limitations | Use this tab to explain each number before sharing findings externally. |

Click **`Open the row-by-row audit`** within Validation, or open `results/journal_audit.html` directly. The audit identifies spreadsheet rows excluded for missing/invalid fields, dates, or rules and highlights the differences between the current workbook and Jerry's reference counts.

## 4. What Monte Carlo actually does in V1.6

For each eligible **recorded live trade**, the `claude_baseline` experiment:

1. Keeps the **ticker**, original number of **trading sessions held**, and the original recorded **trade cost/notional**.
2. Draws a random **five-minute entry-bar open** on a trading session in the ±N-day window around the recorded entry day.
3. Draws a random **five-minute exit-bar close** on the corresponding exit session, after the same holding-session count.
4. Computes the hypothetical long-only return and multiplies it by the recorded trade cost/notional.
5. Repeats this for every eligible reference trade to form **one randomized combined portfolio**; repeats for **2,000 runs** using seed 11.
6. Compares the distribution of combined random dollar PnL against the **journal-recorded PnL of those same eligible MPO trades**.

**In Claude-baseline mode there are no additional simulated commissions or slippage applied to either arm**, matching the first-pass approach. It is not a broker-execution parity test. The journal lacks exact intraday signal timestamps; original Claude intermediate trade-selection files are also unavailable. These limitations can shift results substantially.

**How to read key numbers:**

| Metric | Plain-English meaning | Calculation |
|---|---|---|
| **MC percentile** | Percentage of simulated portfolios MPO earned more than | `100 × (runs with random PnL < MPO reference PnL) ÷ N` |
| **Random exceedances** | How many random runs did as well as or better than MPO | `count(random PnL >= MPO PnL)` |
| **Empirical one-sided tail estimate** | How unusual MPO's observed score is *under this random-entry model* | `(exceedances + 1) / (N + 1)` |
| **Random median PnL** | Middle simulated outcome | 50th percentile of random PnL |
| **Random P95** | Threshold exceeded by roughly the best 5% of runs | 95th percentile of random PnL |
| **Post-August percentile** | Same comparison using the newer reference trades | Trades entered August 1, 2026 onward |
| **Coverage** | Fraction of closed journal trades eligible for MC | Eligible reference trades / parsed closed journal trades |

If a result shows **100.00%**, it means **0 of the 2,000 sampled random portfolios matched MPO**, *not* a 100% probability of a true edge. With 2,000 runs the finite-run estimated upper-tail probability is about **0.0005**, conditional on the model, and model selection, omitted fills, or missing tickers can still invalidate a broad claim.

### Jerry's B11 results are targets for reconciliation, not targets to fit

Jerry's brief reports dollar percentiles of **99.8%, 99%, 82%, 63%** for the ±2/±5/±10/±20-session comparisons. His original work used **1,016 trades**, whereas the package may accept a different set from the current workbook/price coverage. To call a reproduction *matched*, first reconcile which trades were used, random bar selection, positions, costs and dates. Matching percentiles by coincidence is insufficient.

## 5. How to read the VIX research

Every closed trade is associated with the **last completed daily VIX close before its entry**. The report groups entries into four conditions:

| Volatility state at entry | Definition |
|---|---|
| **Below 20, falling** | Previous VIX close < 20; five-session VIX change < 0 |
| **Below 20, rising** | Previous VIX close < 20; five-session VIX change >= 0 |
| **20+, falling** | Previous VIX close >= 20; five-session change < 0 |
| **20+, rising** | Previous VIX close >= 20; five-session change >= 0 |

**Read all four values together:** number of trades (**sample size**), average recorded trade return, profit factor (winning dollars divided by losing dollars), and recorded dollar PnL. A large average return from a small regime is weak evidence. Repeat the comparison for the post-August period and per ticker. **Correlation with VIX moves while a trade is open is descriptive, not an entry-time forecast.** This release does not yet reproduce all VIX3M/VVIX and volatility-derivative research from the brief.

## 6. What is / is not established

**Measured in V1.6:** parsed closed live-trade outcomes, per-ticker descriptive PnL, prior-close VIX groupings, covered-ticker matched-entry MC distributions, entry-window sensitivity, a row-by-row journal audit, and partial reconciliation against the B1–B16 reference table.

**Not established:** whether MPO truly beats a properly capital- and exposure-matched **buy-and-hold strategy**; broker-reconciled daily NAV; verified daily Sharpe, Sortino, alpha, beta and drawdown; exact reproduction of Claude's `S.pkl` / `t2.pkl` population; consistent costs and execution path for every live trade; whole-222-ticker edge. These items need additional inputs and controls. The Overview correctly identifies them as **pending**, not as zero or failed tests.

A credible finding needs a defined hypothesis, same-price and same-execution comparison, adequate ticker/trade coverage, out-of-sample support, daily risk accounting where required, and traceable source records. An observed high percentile alone is not enough.

## 7. Reviewing data quality and discrepancies

After every run, examine the following in this order:

1. **`results/journal_audit.html`**: Why was each Excel row included or excluded? Are there unexpected open/invalid/datetime records?
2. **`results/market_data_coverage.csv`**: Which ticker candle files are recognized or missing? Does the sample cover the intended live strategies?
3. **`results/monte_carlo_by_scope.csv`**: How many eligible trades are in all / pre / post? How many random runs matched/exceeded MPO? Is recent performance materially weaker?
4. **`results/mc_reconciliation.csv`**: How do our ±2/5/10/20-day outcomes compare with Jerry's first-pass B11? Why are differences not yet considered matched?
5. **`results/baseline_reconciliation.csv`**: Which B1–B16 tests are partial or blocked, and which additional data are needed?

You can open these CSVs in Excel. All outputs are regenerated in `results/`; use a different `--out` path if you want to preserve separate experiment runs.

### Known reconciliation issues

The supplied workbook was previously parsed as **2,774 accepted closed trades** from **2,809 ticker-bearing rows**, versus **2,824 closed trades** in Jerry's brief. This is a **source-version / selection discrepancy**, not a reason to insert trades or force agreement. The earlier 18-ticker engine covered **979 trades** versus Claude's **1,016** reference selections; the count can change with the current five-minute eligibility policy. Treat current command output and audit CSVs as the record of what actually ran.

## 8. Other useful commands

**Run only AAOI** for a focused diagnostic (the rest of the journal still loads):

```bash
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices --ticker AAOI \
  --mc-method claude_baseline --simulations 2000 --seed 11 \
  --window-days 2 --out results_AAOI
open results_AAOI/research_report.html
```

**Run the older session-open/session-close method** for comparison (do not mix results with Claude mode):

```bash
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices --ticker all \
  --mc-method legacy_session --simulations 2000 --seed 11 \
  --window-days 2 --out results_legacy
```

**Run automated regression tests:**

```bash
python -m unittest discover -p 'test_*.py' -v
```

**Compare different entry windows:** the full command in section 2 with `--ladder` runs the four available windows. Without `--ladder`, only the selected `--window-days` setting runs. Using 2,000 simulations with four windows means **2,000 draws per window**, not one pooled 8,000-run distribution.

## 9. Troubleshooting

| Symptom | Check / solution |
|---|---|
| `No module named openpyxl` | Run `python -m pip install -r requirements.txt` in the same environment that launches Python. |
| `FileNotFoundError` for Excel or VIX | Put the files beside `research_v1.py` or supply the correct paths in `--journal` / `--vix`. |
| Monte Carlo covers only AAOI | Check that the other ticker **CSV files**, not just manifests, are under `data/prices/`; run with `--ticker all`; inspect `results/market_data_coverage.csv`. |
| The result is much lower/higher than a past run | Confirm `mc-method`, seed, window, data version and eligible population. `legacy_session` and `claude_baseline` measure different experiments. |
| A missing/open position is excluded | Open `results/journal_audit.html` for the original Excel row and recorded reason. |
| VIX coverage exceeds MC coverage | Expected: VIX only needs trade entry dates, whereas MC also needs matching five-minute ticker candles and valid exit windows. |
| Browser still shows older results | Rerun the command, reopen the exact `--out` directory, then refresh the browser page. |
| A metric shows **Not calculated** | The required broker, daily NAV, FX or total-return benchmark inputs are absent; it is not a zero or a failure. |

## 10. What to share for an independent review

For a data-restricted internal review, share **only with authorized ECP collaborators**:

- `results/summary.json` (run configuration, main outcomes and source hashes)
- `results/monte_carlo_by_scope.csv` and `results/monte_carlo_by_ticker.csv`
- `results/mc_reconciliation.csv` and `results/baseline_reconciliation.csv`
- `results/market_data_coverage.csv`
- `results/journal_audit.html` **only if sharing row-level trade details is approved**

These generated files can contain sensitive performance information and are ignored by Git. **They should not be pushed to a public repository.** For a reproducible review, also record the code commit hash and which private data version was used.

---

**Suggested review decision:** First validate source coverage and the Excel row audit; then assess the ±2-day MC percentile alongside out-of-sample results, random exceedance counts and the full window ladder; then review VIX regimes and B1–B16 gaps. Only after these agree with independently verified broker records should the report be considered a publishable claim about MPO reliability.

## Individual-ticker bias and concentration analysis (recommended)

To check whether one or two tickers are disproportionately driving the results, add
`--ticker-bias` to the normal research command. From the folder containing
`research_v1.py`, for example:

```bash
python research_v1.py \
  --journal "ECP Live Trades (1).xlsx" \
  --vix "VIX_index_1_day_RTH1_20060101_20261202.csv" \
  --prices-dir data/prices \
  --ticker all \
  --mc-method claude_baseline \
  --simulations 2000 \
  --seed 11 \
  --window-days 2 \
  --capital-usd 1000000 \
  --cash-rate 0.042 \
  --slippage-bps 5 \
  --commission-per-order 2 \
  --ticker-bias \
  --out results

open results/ticker_bias_report.html
```

This runs additional individual-ticker and leave-one-ticker-out Monte Carlo
scenarios for each price-covered ticker. It can be substantially more
computationally intensive than the base research run. For a quick development
check, first use `--simulations 100`; for final research, use 2,000 or more.

The report provides three separate views:

1. **Recorded PnL concentration.** Shows how much each ticker contributes to
   the covered live-journal sample's net PnL and absolute ticker PnL.
2. **Individual-ticker comparisons.** Each ticker's MPO daily research return,
   equal-weight buy-and-hold, exposure-matched buy-and-hold, Sharpe, and
   daily-random rank over that ticker's own test dates.
3. **Leave-one-out sensitivity.** The combined MPO daily scenario is rerun
   after removing each ticker; the change in MPO return, Sharpe, Monte Carlo
   rank and passive return difference is reported. A large change after
   removal signals potential dependence on that ticker.

Exports: `results/ticker_concentration.csv`, `ticker_single_name.csv`,
`ticker_leave_one_out.csv`, `ticker_bias_summary.json` and
`ticker_bias_report.html`. You can open the supplementary report directly
from the main dashboard after running with `--ticker-bias`.

**Important limitations:** Excluding a ticker can change the research window;
read the `same_dates_as_full` column. Runs have separate random draws,
so percentile changes contain finite-Monte-Carlo noise. A highly correlated
pair of tickers can create combined sector exposure even when neither
single-name exclusion explains it. Scenarios use synthetic capital and
cash interest, not the actual broker NAV. The passive stocks are selected
from the eligible historical trading sample, which introduces hindsight
selection bias.
