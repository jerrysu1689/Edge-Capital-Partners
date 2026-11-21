# AutoTrader

Executes TradingView alerts into IBKR. No short selling, ever.

## How it works

```
Email alert → Parse intent (BUY/SELL + ticker + SL/TP)
            → Lookup in reference file (quantity + instrument type)
            → Validate with IBKR positions (SELL only if long)
            → Place order
            → Log + notify
```

Every alert produces exactly one outcome: **Executed**, **Rejected** (with reason), or **Ignored** (duplicate/unparseable).

## Setup

1. Install: `pip install -r requirements.txt`
2. Copy `sample.env` → `.env` and fill in credentials
3. Edit `config/reference.json` with your tickers and quantities
4. Start TWS or IB Gateway with API enabled
5. Run: `python main.py`

## Reference file (`config/reference.json`)

This is the single source of truth. Alert quantities are never used.

```json
{
    "AAPL":  {"ibkr_symbol": "AAPL", "instrument_type": "STK", "quantity": 10},
    "MNQ1!": {"ibkr_symbol": "MNQ",  "instrument_type": "FUT", "quantity": 2}
}
```

- `alert_ticker` (key) — exact ticker from TradingView alert
- `ibkr_symbol` — symbol IBKR recognizes
- `instrument_type` — `STK` or `FUT`
- `quantity` — how many to trade (changing this changes trade size immediately)

If an alert ticker is not in this file, the trade is rejected.

## SL/TP support

Extracted from email subject and body. Body takes priority.

| Format | Example | Meaning |
|--------|---------|---------|
| Percentage | `3%SL 5%TP` | 3% stop loss, 5% take profit |
| Points | `2SL 4TP` | $2 stop loss, $4 take profit |
| TP only | `5%TP no SL` | Take profit only, no stop loss |
| None | (no SL/TP in email) | Simple order, no bracket |

## No short selling

- Every SELL queries IBKR positions first
- SELL only closes existing long positions
- If no long position exists → SELL is rejected and logged
- Late SELL emails (after SL/TP already exited) do nothing
- No code path can open a short position

## Notifications

Telegram message for every alert outcome (executed/rejected/error).
Structured log with alert_id, alert_name, action, ticker, outcome, reason.

## Files

```
main.py                    — Email listener + alert parsing
trade.py                   — IBKR order execution
config/reference.json      — Ticker mapping + quantities
config/logging.yml         — Log configuration
sample.env                 — Environment template
requirements.txt           — Python dependencies
log/application.log        — App logs
log/trade.log              — Trade-specific logs
```