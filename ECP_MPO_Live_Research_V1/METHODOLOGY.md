# ECP MPO research — exact methodology and metric glossary (V1.7)

## Three independent evidence streams

**A. Legacy Claude-like B11 replication.** Uses recorded journal PnL versus alternative five-minute opening/closing bars within ±2, ±5, ±10, or ±20 trading sessions with each position's original number of trading-session holds. No extra costs are charged in this *replication* mode, matching the stated Claude assumption. This is a matched-random *trade outcome* test, **not** a whole-account daily performance test. The original 1,016 trade population and intermediate `.pkl` files have not been reproduced.

**B. V1.7 daily-equity research scenario.** Uses the same live journal *as input*, but constructs daily PnL from the journal's entry and exit prices, reported share counts, intermediate closing prices, and a **configurable hypothetical fixed USD capital** (`--capital-usd`). It applies 5 basis points of assumed slippage per side and $2 commission per side by default, to *both* observed and randomized trades. Trades may overlap; cash receives (or, when negative, pays) the specified annual risk-free rate (`--cash-rate`, default 4.2%). The journal's original recorded PnL is retained separately so price/fee differences are visible. No missing trades are silently replaced. Adjusted and unadjusted prices must be reconciled to avoid false profits from stock splits.

**C. Passive benchmarks.** Same dates, same research-sleeve capital. An equal-weight, initial buy-once basket of covered stocks is held until the last study date. A second basket uses the observed average gross exposure as its portfolio allocation (an ex-post, descriptive benchmark). Optional SPY and QQQ prices are loaded from `data/prices/` or explicit `--spy-file` / `--qqq-file`. Price-only input omits dividends; use total-return-adjusted history for a definitive comparison. Static basket members are selected using surviving available tickers and thus can have hindsight selection bias.

## How random daily equity is simulated

For each reference trade independently, the program samples a **five-minute entry bar open** from the ±N-session window. It picks an **exit five-minute bar close** on the day that preserves the original trade's number of held trading sessions. For same-day trades, the exit bar is at/after the entry bar. The position's daily PnL is accumulated in the combined portfolio by marking at the closing price on intermediate days; observed trades use recorded entry and exit prices. Both observed and random positions incur the same configured percentage and fixed transaction costs. Idle cash, leverage and overlapping trades contribute to daily account returns.

A run is an entire randomized portfolio of eligible trades, **not** one random trade. The fixed random seed makes results deterministic; trade population changes can change the sequences. The report provides per-run returns and performance metrics, the random median and 5th/95th quantiles, the observed percentile and the number of runs equal to or exceeding MPO.

## Exact performance definitions

| Metric | Definition | Interpretation |
|---|---|---|
| Net modeled daily return | (modeled daily position PnL + modeled cash financing) / previous research-sleeve NAV | Scenario result, not IBKR account statement |
| Total return | Product of (1 + daily return), minus 1 | Comparable only for the same capital and dates |
| Annualized return | (1 + total return)^(252 / sessions) − 1 | Annualizes the sampled period; especially unstable for short periods |
| Sharpe | mean(daily return − daily T-bill) / sample std(daily excess return) × √252 | Higher is better for this fixed-capital scenario |
| Sortino | mean(daily excess return) / sqrt(mean(min(excess,0)^2)) × √252 | Higher is better; downside defined relative to cash |
| Max drawdown | Minimum (equity / running maximum equity − 1), with initial equity at 1 | Less negative = smaller peak-to-trough loss |
| Alpha | Intercept of daily (MPO − cash) regression on (SPY − cash) × 252 | Requires a sufficiently complete SPY history |
| Beta | Coefficient on (SPY − cash) | Co-movement with index benchmark |
| Alpha t-stat | Newey–West heteroskedasticity/autocorrelation-robust intercept t | Still needs sector/style controls and multiple-testing adjustment |
| Monte Carlo percentile | % of random runs strictly below observed MPO metric | A rank under this randomization, **not** probability of skill |
| Monte Carlo tail p | (count of runs ≥ MPO + 1)/(runs + 1) | One-sided empirical tail measure, conditional on exact simulator |
| Monte Carlo Wilson interval | 95% binomial interval around simulated percentile | Finite-run numerical uncertainty only, not model uncertainty |
| Exposure | Market value of all active long positions ÷ assumed capital | Over 1 implies leveraged research-sleeve exposure |
| Exposure-matched passive | Buy-and-hold basket fraction equal to MPO's average invested fraction | Descriptive ex-post comparison, not prospective investable policy |
| Profit factor | Recorded gross profits / absolute recorded gross losses | Trade-level journal statistic, not risk-adjusted account metric |
| VIX prior-close state | Most recent VIX daily close strictly before entry date | Point-in-time feature, avoids using future entry-day close |

## Primary research hypothesis and pass criteria

Jerry's Paper 1 hypothesis is **MPO timing beats 90% of same-week randomized outcomes on average returns, daily Sortino and dollars, out-of-sample**. His required out-of-sample pool has at least 300 trades. The five-test standard additionally examines stock buy-and-hold (including exposure-matched), market and sector beta/alpha, prospective out-of-sample stability, and Sharpe versus SPY/QQQ.

The engine reports each calculated metric. It does **not** claim success unless observations satisfy the sample-size rule, data match, execution parity, correct total-return benchmarks, and robust inference. No amount of software can verify missing broker NAV, currency conversion, unprovided tickers, or dividend adjustments. V1.7 does **not** substitute a research-sleeve scenario for true broker-level account performance.

## Data and controls

- Live workbook: `ECP Live Trades (1).xlsx`, main `Trading Strategy` sheet. The existing parser's inclusion/exclusion audit is generated in every run.
- Ticker data: `data/prices/TICKER_5_mins_RTH1_...csv`, UTC timestamps, OHLCV. Manifest JSON optional; matching manifests checked.
- VIX: `VIX_index_1_day_RTH1_20060101_20261202.csv`.
- Never automatically backfill missing prices or alter source trades; audit exclusions and omissions.
- Run two fixed windows: pre-August 1, 2026 and from August 1, 2026 onward. Out-of-sample label reflects calendar selection and does not eliminate previous ticker selection bias.
- The package does not communicate with IBKR, Supabase, TradingView or network services.

## Multiple-testing correction

`mc_ticker_fdr.csv` reports Benjamini–Hochberg q-values for per-ticker Monte Carlo empirical p-values, separately by period. A q-value is not the chance of true skill; ticker selection and selection from many attempted strategy configurations are not fully identified by these rows. Do not claim corrected statistical significance across unobserved attempted tickers/setups.

## Current restrictions / reasons results remain preliminary

(1) A journal with 2,774 parsed closed trades differs from Jerry's 2,824 reference; (2) incomplete ticker data means partial trade coverage; (3) private source pickles and exact 1,016-trade sample were not supplied; (4) original journal does not contain all execution timestamps and execution paths; (5) corporate-action and dividend adjustment differences; (6) the live journal spans account currencies but the research model assumes USD; (7) fixed sleeve capital is not proven account capital; (8) 2000 random entries do not replace multi-ticker selection correction or forward testing. **A high observed percentile alone does not establish future profitability.**
