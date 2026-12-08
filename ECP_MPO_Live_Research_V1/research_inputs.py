"""Read the V1.7 live journal and IBKR candle formats."""

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import load_workbook

NY = "America/New_York"


def numeric(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return np.nan


def excel_date(value):
    if hasattr(value, "year"):
        return pd.Timestamp(value).normalize()
    serial = numeric(value)
    if 40000 < serial < 60000:
        return (pd.Timestamp("1899-12-30") + pd.Timedelta(days=serial)).normalize()
    return pd.NaT


def load_journal(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    records, anomalies = [], []
    extras = open_count = 0
    try:
        sheet = next((sheet for sheet in workbook.worksheets if sheet.title.startswith("Trading Strategy")), None)
        if sheet is None:
            raise ValueError("Trading Strategy sheet missing")
        rows = sheet.iter_rows(min_row=21, min_col=1, max_col=19, values_only=True)
        for number, row in enumerate(rows, 21):
            ticker = str(row[3]).strip().upper()
            if ticker in ("", "NONE", "NAN"):
                continue
            if not 2020 <= numeric(row[0]) <= 2035:
                extras += 1
                continue
            entry, exit = excel_date(row[1]), excel_date(row[2])
            entry_price, exit_price, shares, pnl = (numeric(row[col]) for col in (4, 5, 6, 9))
            if pd.isna(entry) or not (np.isfinite(entry_price) and entry_price > 0
                                      and np.isfinite(shares) and shares > 0):
                reason = "Invalid entry, price, or shares"
            elif pd.isna(exit) or not np.isfinite(exit_price):
                open_count += 1
                continue
            elif exit < entry or exit_price <= 0:
                reason = "Invalid exit date or price"
            elif not np.isfinite(pnl):
                reason = "No recorded PnL"
            else:
                records.append({
                    "row": number, "ticker": ticker, "entry": entry, "exit": exit,
                    "entry_price": entry_price, "exit_price": exit_price, "shares": shares,
                })
                continue
            anomalies.append({"row": number, "ticker": ticker, "reason": reason})
    finally:
        workbook.close()
    if not records:
        raise ValueError("No dated closed trades parsed")
    return pd.DataFrame(records), {
        "source_sheet": sheet.title, "main_closed_trades": len(records),
        "main_open_positions": open_count, "extra_rows_outside_main_table": extras,
        "invalid_main_rows": len(anomalies), "invalid_examples": anomalies[:20],
    }


def load_vix(path):
    prices = pd.read_csv(path, encoding="utf-8-sig")
    prices.columns = prices.columns.str.lower().str.strip()
    dates = pd.to_datetime(prices.date, format="mixed", utc=True, errors="coerce")
    vix = pd.DataFrame({
        "date": dates.dt.tz_localize(None).dt.normalize(),
        "close": pd.to_numeric(prices.close, errors="coerce"),
    })
    vix = vix[vix.close.gt(0)].dropna().drop_duplicates("date").sort_values("date").set_index("date")
    return vix.assign(change_5d=vix.close.pct_change(5))


def read_ibkr_csv(path, manifest=None):
    bars = pd.read_csv(path, encoding="utf-8-sig")
    bars.columns = bars.columns.str.lower().str.strip()
    field = next(
        (name for name in ("datetime_utc", "timestamp", "datetime", "date", "time", "datetime_et") if name in bars),
        None,
    )
    if field is None:
        raise ValueError("missing candle timestamp column")
    if field == "datetime_et":
        times = pd.to_datetime(bars[field], format="mixed", errors="coerce")
        times = times.dt.tz_localize(NY, ambiguous="NaT", nonexistent="NaT")
    else:
        times = pd.to_datetime(bars[field], format="mixed", utc=True, errors="coerce").dt.tz_convert(NY)
    columns = ("open", "high", "low", "close")
    if not set(columns).issubset(bars):
        raise ValueError("missing candle OHLC column")
    clean = pd.DataFrame({"time": times, **{name: pd.to_numeric(bars[name], errors="coerce") for name in columns}})
    clean = clean.dropna().drop_duplicates("time").sort_values("time")
    clean["day"] = clean.time.dt.tz_localize(None).dt.normalize()
    info = {
        "file": str(path), "bars": len(clean), "first": str(clean.time.min()),
        "last": str(clean.time.max()), "manifest_status": "not supplied",
    }
    if manifest and manifest.exists():
        saved = json.loads(manifest.read_text()).get("bars_saved")
        info["manifest_bars"] = saved
        info["manifest_status"] = "matched" if numeric(saved) == len(clean) else "ROW COUNT MISMATCH"
    return clean, info


def discover_price_files(folder):
    """Choose a five-minute CSV per ticker, preferring regular-session data."""
    folder = Path(folder)
    if not folder.exists():
        raise FileNotFoundError(f"Price directory not found: {folder}")
    selected, duplicates = {}, []
    pattern = re.compile(r"^([A-Za-z0-9.^!\-]+)_(?:5_mins_|5min_)(RTH[01])_", re.I)
    for path in sorted(folder.glob("*.csv")):
        match = pattern.match(path.stem)
        if not match:
            continue
        ticker, session = (value.upper() for value in match.groups())
        if ticker in ("VIX", "VVIX", "VIX3M"):
            continue
        rank = (
            session == "RTH1", bool(re.search(r"20[0-9]{6}_20[0-9]{6}", path.stem)),
            path.with_name(path.stem + "_manifest.json").exists(), path.stat().st_size, path.name,
        )
        previous = selected.get(ticker)
        if previous is None or rank > previous[0]:
            if previous is not None:
                duplicates.append({"ticker": ticker, "ignored": str(previous[1]), "chosen": str(path)})
            selected[ticker] = (rank, path)
        else:
            duplicates.append({"ticker": ticker, "ignored": str(path), "chosen": str(previous[1])})
    return {ticker: item[1] for ticker, item in sorted(selected.items())}, duplicates
