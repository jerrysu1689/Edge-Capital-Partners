#!/usr/bin/env python3
"""ECP random-entry benchmark prototype. Synthetic mode is NOT an ECP performance test.
Requires numpy + pandas. TradingView-exact fill parity is NOT claimed.
"""
from __future__ import annotations
import argparse, json, math
from pathlib import Path
import numpy as np
import pandas as pd

NY = 'America/New_York'
INITIAL_CAPITAL = 1_000_000.0


def synthetic_bars(years: int, minutes: int, seed: int = 123, start: str = '2021-12-01', initial_price: float = 165.0) -> pd.DataFrame:
    if minutes not in (1, 5, 15, 30, 60, 120):
        raise ValueError('Supported candle sizes are 1,5,15,30,60,120 minutes')
    dates = pd.bdate_range(start, periods=252 * years, tz=NY)
    # Approximate US equity RTH; business days include some holidays. Purpose: code testing only.
    rng = np.random.default_rng(seed)
    data = []
    price = initial_price
    vol = 0.20
    for d in dates:
        day_start = d + pd.Timedelta(hours=9, minutes=30)
        for minute_offset in range(0, 390, minutes):
            span = min(minutes, 390 - minute_offset)
            ts = day_start + pd.Timedelta(minutes=minute_offset)
            if rng.random() < .02:
                vol = float(rng.uniform(.12, .65))
            vol = .99 * vol + .01 * .23
            sigma = vol * math.sqrt(span / (252 * 390 * 60))
            if minute_offset == 0:
                price *= math.exp(float(rng.normal(0, 0.006)))
            op = price
            cl = max(0.01, op * math.exp(float(rng.normal(0.0000004 * span, sigma))))
            wick = abs(float(rng.normal(0, sigma * 0.60)))
            hi = max(op, cl) * (1 + wick)
            lo = max(.01, min(op, cl) * (1 - wick))
            data.append((ts, op, hi, lo, cl, max(1, int(rng.lognormal(9, .6)))))
            price = cl
    df = pd.DataFrame(data, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    return df


def load_bars(file: Path, source_minutes: int, target_minutes: int) -> pd.DataFrame:
    df = pd.read_csv(file, encoding='utf-8-sig')
    names = {str(c).lower().strip(): c for c in df.columns}
    tcol = next((names[k] for k in ('timestamp', 'datetime_et', 'datetime', 'date', 'time') if k in names), None)
    if tcol is None:
        raise ValueError('OHLCV CSV requires timestamp/date/datetime/time column')
    for name in ('open', 'high', 'low', 'close'):
        if name not in names:
            raise ValueError(f'Missing OHLCV column: {name}')
    raw_ts = pd.to_datetime(df[tcol], errors='coerce')
    if raw_ts.isna().any():
        raise ValueError('Invalid timestamps in input')
    if raw_ts.dt.tz is None:
        if tcol.lower() != 'datetime_et':
            raise ValueError('Naive timestamps require a datetime_et column explicitly indicating Eastern local time')
        t = raw_ts.dt.tz_localize(NY, ambiguous='raise', nonexistent='raise')
    else:
        t = raw_ts.dt.tz_convert(NY)
    out = pd.DataFrame({'timestamp': t})
    for col in ('open', 'high', 'low', 'close'):
        out[col] = pd.to_numeric(df[names[col]], errors='raise')
    out['volume'] = pd.to_numeric(df[names['volume']], errors='coerce').fillna(0) if 'volume' in names else 0
    out = out.sort_values('timestamp').drop_duplicates('timestamp').reset_index(drop=True)
    local_times = out['timestamp'].dt.hour * 60 + out['timestamp'].dt.minute
    out = out[(local_times >= 570) & (local_times < 960)].copy()
    if target_minutes < source_minutes or target_minutes % source_minutes:
        raise ValueError('Target timeframe must be a multiple of source timeframe')
    if target_minutes != source_minutes:
        mins = (out['timestamp'].dt.hour * 60 + out['timestamp'].dt.minute - 570)
        # Session-anchored 09:30 bins; last 1h candle is 15:30-16:00.
        group_no = mins // target_minutes
        barstart = out['timestamp'].dt.normalize() + pd.Timedelta(minutes=570) + pd.to_timedelta(group_no * target_minutes, unit='m')
        out['barstart'] = barstart
        out = out.groupby('barstart', as_index=False).agg(open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),volume=('volume','sum')).rename(columns={'barstart':'timestamp'})
    if out.empty or (out['high'] < out[['open','close','low']].max(axis=1)).any() or (out['low'] > out[['open','close']].min(axis=1)).any():
        raise ValueError('Empty or invalid OHLC data')
    return out.reset_index(drop=True)


def ecp_closed_summary(file: Path) -> dict:
    d = pd.read_csv(file, encoding='utf-8-sig')
    exits = d[(d['Type'] == 'Exit long') & (d['Date and time'].astype(str).str.lower() != 'open')].copy()
    pnl = pd.to_numeric(exits['Net PnL USD'], errors='raise').to_numpy()
    wins = pnl[pnl > 0].sum()
    losses = -pnl[pnl < 0].sum()
    return {'closed_trades':len(exits), 'net_pnl_usd':round(float(pnl.sum()),2), 'profit_factor':round(float(wins/losses),4) if losses else None,
            'win_rate_pct':round(float((pnl>0).mean()*100),2) if len(pnl) else None,
            'first_exit':str(exits['Date and time'].iloc[0]) if len(exits) else None,
            'last_exit':str(exits['Date and time'].iloc[-1]) if len(exits) else None}


def simulate(prices: dict, seed: int, entry_prob: float, sl_pct: float, tp_pct: float, hold_bars: int, commission_per_order: float, slippage_ticks: int, tick_size: float, initial_capital: float = INITIAL_CAPITAL) -> dict:
    """Long-only; entry next-bar open, stop-first on same-bar ambiguity, 52-bar time proxy.
    Slippage: adverse on entry and exit. Stop/target checked per OHLC bar. No simultaneous positions.
    This is deliberately an approximation of TradingView, not Pine broker-emulator parity.
    """
    op,hi,lo,cl=prices['open'],prices['high'],prices['low'],prices['close']
    n=len(op)
    rng=np.random.default_rng(seed)
    cash=initial_capital
    shares=0
    entry_idx=-1
    entry_px=0.0
    pending_entry=False
    pending_exit=False
    pnls=[]
    peak=cash
    max_dd=0.0
    equity_last=cash
    slip=tick_size*slippage_ticks
    for i in range(n):
        # Market order submitted at previous close, filled this open.
        if pending_exit and shares:
            px=max(.01,op[i]-slip)
            cash += shares*px-commission_per_order
            pnl=shares*(px-entry_px)-2*commission_per_order
            pnls.append(pnl)
            shares=0
            pending_exit=False
        if pending_entry and not shares:
            px=op[i]+slip
            qty=math.floor((cash-commission_per_order)/px)
            if qty>=1:
                shares=qty
                entry_px=px
                entry_idx=i
                cash -= qty*px+commission_per_order
            pending_entry=False
        if shares:
            stop=entry_px*(1-sl_pct/100)
            target=entry_px*(1+tp_pct/100)
            # Gap at the open followed by intrabar high/low. Stops first if both touched.
            exit_px=None
            if op[i] <= stop:
                exit_px=op[i]-slip
            elif op[i] >= target:
                exit_px=op[i]-slip
            elif lo[i] <= stop:
                exit_px=stop-slip
            elif hi[i] >= target:
                exit_px=target-slip
            if exit_px is not None:
                exit_px=max(.01,exit_px)
                cash += shares*exit_px-commission_per_order
                pnls.append(shares*(exit_px-entry_px)-2*commission_per_order)
                shares=0
                pending_exit=False
            elif i-entry_idx>=hold_bars:
                pending_exit=True
        equity=cash+shares*cl[i]
        peak=max(peak,equity)
        max_dd=max(max_dd,100*(peak-equity)/peak)
        equity_last=equity
        if not shares and not pending_entry and i+1<n and rng.random()<entry_prob:
            pending_entry=True
    # End of window: mark any open position to market and include exit costs, not an extra full bar.
    if shares:
        exit_px=max(.01, cl[-1]-slip)
        cash+=shares*exit_px-commission_per_order
        pnls.append(shares*(exit_px-entry_px)-2*commission_per_order)
        shares=0
    pnls=np.asarray(pnls,dtype=float)
    profit=pnls[pnls>0].sum()
    loss=-pnls[pnls<0].sum()
    return {'seed':seed, 'trades':int(len(pnls)), 'net_pnl_usd':round(float(cash-initial_capital),2),
            'return_pct':round(float(100*(cash/initial_capital-1)),4),
            'profit_factor':round(float(profit/loss),4) if loss else None,
            'win_rate_pct':round(float(100*np.mean(pnls>0)),2) if len(pnls) else 0,
            'max_drawdown_pct':round(float(max_dd),2)}


def calibrate(prices: dict, target: int, sl_pct:float,tp_pct:float,hold_bars:int,fee:float,slippage_ticks:int,tick_size:float, samples:int=24) -> tuple[float, float]:
    def avg(p):
        return float(np.mean([simulate(prices,100000+i,p,sl_pct,tp_pct,hold_bars,fee,slippage_ticks,tick_size)['trades'] for i in range(samples)]))
    lo,hi=0.00001,1.0
    maximum=avg(1.0)
    if target>maximum*1.05:
        raise ValueError(f'Cannot match {target} trades with these exits. Maximum average count is {maximum:.1f}; need a different exit proxy.')
    for _ in range(16):
        mid=(lo+hi)/2
        if avg(mid)<target:lo=mid
        else:hi=mid
    p=(lo+hi)/2
    return p,avg(p)


def trade_reference(file: Path) -> dict:
    """Extract closed trades, including reference holding-time distribution."""
    df=pd.read_csv(file, encoding='utf-8-sig')
    required={'Type','Date and time','Net PnL USD'}
    if not required.issubset(df.columns):
        raise ValueError(f'Trade CSV needs columns: {sorted(required)}')
    d=df[df['Type'].astype(str).str.match(r'Exit (long|short)',case=False,na=False)].copy()
    d['exit_ts']=pd.to_datetime(d['Date and time'],errors='coerce')
    d=d[d['exit_ts'].notna()].copy()
    if d.empty: raise ValueError('No closed trades found in trade CSV')
    pnl=pd.to_numeric(d['Net PnL USD'],errors='raise')
    lengths=pd.to_numeric(d['Duration (bars)'], errors='coerce').dropna() if 'Duration (bars)' in d else pd.Series(dtype=float)
    entry=df[df['Type'].astype(str).str.match(r'Entry (long|short)',case=False,na=False)].copy()
    start=pd.to_datetime(entry['Date and time'],errors='coerce').dropna().min() if len(entry) else d['exit_ts'].min()
    wins=float(pnl[pnl>0].sum()); losses=float(-pnl[pnl<0].sum())
    return {'closed_trades':int(len(d)),'net_pnl_usd':round(float(pnl.sum()),2),
            'profit_factor':round(wins/losses,4) if losses else None,
            'win_rate_pct':round(float((pnl>0).mean()*100),2),
            'first_entry':str(start),'last_exit':str(d['exit_ts'].max()),
            'median_hold_bars':int(round(float(lengths.median()))) if len(lengths) else None,
            'max_exit':str(d['exit_ts'].max())}


def main():
    p=argparse.ArgumentParser(description='Reusable random-entry Monte Carlo benchmark; comparison is an exit-proxy approximation')
    p.add_argument('--data',type=Path,required=True,help='OHLCV CSV, e.g. AAPL hourly market data')
    p.add_argument('--strategy-trades','--ecp-trades',dest='strategy_trades',type=Path,required=True,
                   help='TradingView trade CSV with Exit long/short rows')
    p.add_argument('--ticker',default='UNKNOWN',help='Label in outputs, e.g. AAPL, SPY, IDXX')
    p.add_argument('--source-timeframe',type=int,default=60,help='Native candle size in minutes')
    p.add_argument('--timeframe',type=int,default=60,help='Test candle size in minutes')
    p.add_argument('--start',default='auto',help='YYYY-MM-DD or auto (first strategy entry date)')
    p.add_argument('--end',default='auto',help='YYYY-MM-DD or auto (last strategy closed-exit date)')
    p.add_argument('--simulations',type=int,default=1000)
    p.add_argument('--target-trades',default='auto',help='Integer or auto (number of closed strategy trades)')
    p.add_argument('--entry-prob',type=float,default=None,help='Entry probability 0..1; if omitted calibrate')
    p.add_argument('--sl',type=float,default=20,help='Stop loss percent')
    p.add_argument('--tp',type=float,default=20,help='Take profit percent')
    p.add_argument('--hold-bars',default='auto',help='Positive integer or auto (median closed-trade duration)')
    p.add_argument('--commission',type=float,default=2.0,help='USD per order')
    p.add_argument('--slippage-ticks',type=int,default=2)
    p.add_argument('--tick-size',type=float,default=.01)
    p.add_argument('--initial-capital',type=float,default=INITIAL_CAPITAL)
    p.add_argument('--seed',type=int,default=1)
    p.add_argument('--calibration-samples',type=int,default=24)
    p.add_argument('--out',type=Path,default=Path('outputs'))
    args=p.parse_args()
    if args.simulations<1 or args.calibration_samples<1: p.error('simulations and calibration-samples must be positive')
    if args.sl<=0 or args.tp<=0 or args.initial_capital<=0 or args.commission<0 or args.slippage_ticks<0 or args.tick_size<=0:
        p.error('SL, TP, initial capital and tick size must be positive; fees and slippage cannot be negative')
    ref=trade_reference(args.strategy_trades)
    target=ref['closed_trades'] if args.target_trades=='auto' else int(args.target_trades)
    hold=ref['median_hold_bars'] if args.hold_bars=='auto' else int(args.hold_bars)
    if not hold or hold<1: p.error('No usable trade duration; provide --hold-bars N')
    if target<1: p.error('target-trades must be positive')
    start=args.start if args.start!='auto' else ref['first_entry'][:10]
    end=args.end if args.end!='auto' else ref['last_exit'][:10]
    start_ts=pd.Timestamp(start,tz=NY)
    end_ts=pd.Timestamp(end,tz=NY)+pd.Timedelta(days=1)
    if end_ts<=start_ts: p.error('end date must be on or after start')
    d=load_bars(args.data,args.source_timeframe,args.timeframe)
    d=d[(d.timestamp>=start_ts)&(d.timestamp<end_ts)].reset_index(drop=True)
    if len(d)<100: raise ValueError('Too few market candles in the selected period')
    prices={k:d[k].to_numpy(dtype=float) for k in ('open','high','low','close')}
    # The original engine has a fixed default initial capital; expose the new capital option
    # by using the wrapper's injected partial-like wrapper below.
    def run(seed,prob):
        return simulate(prices,seed,prob,args.sl,args.tp,hold,args.commission,
                        args.slippage_ticks,args.tick_size,initial_capital=args.initial_capital)
    if args.entry_prob is None:
        def avg(prob):
            return float(np.mean([run(100000+i,prob)['trades'] for i in range(args.calibration_samples)]))
        maximum=avg(1.0)
        if target>maximum*1.05:
            raise ValueError(f'Cannot calibrate to {target} trades: maximum average count is {maximum:.1f} under these exits')
        low,high=0.00001,1.0
        for _ in range(16):
            mid=(low+high)/2
            if avg(mid)<target:low=mid
            else:high=mid
        prob=(low+high)/2
        calibrated=avg(prob)
    else:
        prob=args.entry_prob
        if not 0<prob<=1: p.error('entry-prob must be >0 and <=1')
        calibrated=None
    results=pd.DataFrame([run(seed,prob) for seed in range(args.seed,args.seed+args.simulations)])
    rp=results['net_pnl_usd']
    below=int((rp<ref['net_pnl_usd']).sum())
    equal=int((rp==ref['net_pnl_usd']).sum())
    summary={'ticker':args.ticker,'mode':'REAL_DATA','price_source':str(args.data),
             'reference_trade_source':str(args.strategy_trades),'period_start':start,'period_end':end,
             'first_bar':str(d.timestamp.iloc[0]),'last_bar':str(d.timestamp.iloc[-1]),'bars':len(d),
             'source_timeframe_minutes':args.source_timeframe,'timeframe_minutes':args.timeframe,
             'simulations':args.simulations,'seed_start':args.seed,'target_trades':target,
             'hold_bars':hold,'sl_pct':args.sl,'tp_pct':args.tp,'initial_capital_usd':args.initial_capital,
             'entry_probability_pct':round(prob*100,5),'calibration_average_trades':calibrated,
             'mean_trades':round(float(results.trades.mean()),2),
             'random_net_pnl_median_usd':round(float(rp.median()),2),
             'random_net_pnl_p05_usd':round(float(rp.quantile(.05)),2),
             'random_net_pnl_p95_usd':round(float(rp.quantile(.95)),2),
             'random_drawdown_median_pct':round(float(results.max_drawdown_pct.median()),2),
             'reference':ref,
             'comparison':{'random_runs_below_reference':below,'random_runs_equal_reference':equal,
                           'random_runs_at_or_above_reference':int((rp>=ref['net_pnl_usd']).sum()),
                           'descriptive_reference_percentile_pct':round(100*below/len(results),2),
                           'reference_minus_random_median_usd':round(float(ref['net_pnl_usd']-rp.median()),2)},
             'warning':'DESCRIPTIVE ONLY: exits are a holding-time proxy; data adjustments, fills, sizing and test windows require validation before treating this percentile as an entry-signal significance test.'}
    args.out.mkdir(parents=True,exist_ok=True)
    results.to_csv(args.out/'random_runs.csv',index=False)
    (args.out/'summary.json').write_text(json.dumps(summary,indent=2))
    (args.out/'comparison.json').write_text(json.dumps(summary['comparison'],indent=2))
    print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
