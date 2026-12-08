# V1.7 verification — December 7, 2026

## Delivered and exercised

- Existing live journal parser, previous Claude-like five-minute Monte Carlo, VIX, reconciliation, journal row audit and offline HTML dashboard retained.
- New `edge_validation.py`: modeled daily PnL/NAV, cash financing, overlapping long positions, same-cost random alternative five-minute entries/exits, account-scenario return, Sharpe, Sortino, max drawdown, Newey–West beta/alpha when SPY supplied, finite-Monte-Carlo percentile and Wilson precision interval.
- Same-stock equal-weight buy-and-hold, exposure-matched equal-weight diagnostics, optional SPY and QQQ with common start/end dates, downloadable daily returns and simulation-level CSVs.
- Benjamini–Hochberg per-ticker correction in `mc_ticker_fdr.csv`, explicit multi-test/out-of-sample decision matrix and evidence status.
- Interactive **MPO vs Buy-and-Hold** tab added to existing report, growth-of-$100 chart and expanded methods.
- Jerry operator guide and exact methodology glossary; `.gitignore` excludes private data and generated reports.

## Verified execution

Ran complete CLI on the actual supplied AAOI five-minute history, live journal and daily VIX, **2,000 runs** plus ±2/5/10/20-day ladder. It generated the main HTML, separate journal audit, three daily-return CSVs and three 2,000-row random-run CSVs, output JSON, baseline reconciliation and BH per-ticker file. The embedded HTML JavaScript passed `node --check`; the regression test scripts passed. Only AAOI prices were accessible in this runtime. The additional 17 ticker CSVs the user stores locally were **not** available here, so the 18-ticker result was not claimed to be verified.

### AAOI test illustration (NOT the 18-ticker book)

- Eligible AAOI trades: 85; selected market history available from user upload.
- Claude-like B11 trade-PnL percentile ±2: 77.3%, 2,000 runs.
- New fixed-capital daily scenario (illustrative $1,000,000 research sleeve, 4.2% cash annual, 5bps/slippage/side, $2 commission/side): MPO total return **8.615%**; same-stock AAOI passive price-return **96.724%**; MPO-versus-random daily-return percentile **84.4%**.
- This is a *useful negative / mixed* observation: despite a positive live-journal trade result, the AAOI-only modeled strategy did **not** beat the same-stock buy-and-hold under this particular fixed-capital scenario. Do not generalize to 222 live tickers.
- The old B11 and new daily percentiles are intentionally different tests and should not be conflated.

## Unresolved facts requiring external inputs

The engine is complete as executable software, but **actual strategy superiority remains unproven** until same-capital broker NAV and FX are reconciled, dividend-adjusted total-return benchmarks supplied, Claude trade selection fully reconstructed, and post-August sample reaches Jerry's pre-specified 300-trade threshold with independent robustness tests. Current spreadsheet journal has 2,774 parsed closed trades, not the reported 2,824 reference; prices supplied here cover only AAOI. These limitations are displayed instead of manufacturing unavailable outcomes.

## Package contents and sensitive files

The code ZIP includes Python modules, tests, examples, README, methodology, and `.gitignore`. **It intentionally excludes** the original live-trades workbook, VIX/IBKR CSVs, any source pickles, and generated results. Preserve those private local files when deploying updates. Review `.gitignore` and staged changes before pushing anything to GitHub.
