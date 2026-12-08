"""Five-minute bar matched-entry Monte Carlo, patterned after Claude's ladder2.py.

A research replication, not an assertion of trade execution parity. Note that
Claude's missing intermediate S.pkl/t2.pkl prevents exact source population parity.
"""
from __future__ import annotations
import numpy as np
import pandas as pd


def simulate(trades, bars, simulations=2000, window=2, seed=11):
    """N random portfolios using nearby ENTRY 5m bar opens and EXIT 5m bar closes.

    For each reference trade, draw independently: entry bar from any session in
    +/-window sessions around the journal entry; exit bar from the session after
    the same number of observed trading sessions. Reference performance is the
    recorded journal PnL and recorded return, consistent with Claude's B11.
    No additional costs applied on either side (as in original ladder2.py).
    """
    bars=bars.sort_values('time').reset_index(drop=True)
    day_idx=pd.DatetimeIndex(sorted(bars['day'].unique()))
    day_code=day_idx.get_indexer(pd.DatetimeIndex(bars['day']))
    first=np.full(len(day_idx),-1,dtype=np.int64)
    last=np.full(len(day_idx),-1,dtype=np.int64)
    for ix,code in enumerate(day_code):
        if code<0:continue
        if first[code]<0:first[code]=ix
        last[code]=ix
    op=bars['open'].to_numpy(float);cl=bars['close'].to_numpy(float)
    valid=(op>0)&(cl>0)&np.isfinite(op)&np.isfinite(cl)
    rng=np.random.default_rng(seed)
    n=int(simulations)
    pnl=np.zeros(n,float);avgret=np.zeros(n,float)
    observed_pnl=0.;observed_ret=0.
    eligible=0;skipped={'entry_session_missing':0,'exit_session_missing':0,'no_eligible_bars':0,'invalid_reference':0}
    for t in trades.itertuples():
        if not (np.isfinite(t.pnl) and np.isfinite(t.cost) and t.cost>0 and np.isfinite(t.shares) and t.shares>0):
            skipped['invalid_reference']+=1;continue
        en=day_idx.get_indexer([pd.Timestamp(t.entry)])[0]
        ex=day_idx.get_indexer([pd.Timestamp(t.exit)])[0]
        if en<0:skipped['entry_session_missing']+=1;continue
        if ex<0 or ex<en:skipped['exit_session_missing']+=1;continue
        hold=ex-en
        # Match Claude's ladder2: all eligible intraday entry bars in a nearby-session window.
        # Restrict to available valid exit sessions to avoid out-of-bounds / missing data.
        start=max(0,en-int(window));stop=min(len(day_idx)-hold,en+int(window)+1)
        if stop<=start:skipped['no_eligible_bars']+=1;continue
        choice=np.flatnonzero((day_code>=start)&(day_code<stop)&valid)
        if not len(choice):skipped['no_eligible_bars']+=1;continue
        allowed=first[day_code[choice]+hold]>=0
        choice=choice[allowed]
        if len(choice)==0:skipped['no_eligible_bars']+=1;continue
        entry_bars=rng.choice(choice,size=n)
        xday=day_code[entry_bars]+hold
        start_exit=first[xday];end_exit=last[xday]
        exit_bars=start_exit+(rng.random(n)*(end_exit-start_exit+1)).astype(np.int64)
        rr=cl[exit_bars]/op[entry_bars]-1.
        pnl+=rr*float(t.cost)
        avgret+=rr
        observed_pnl+=float(t.pnl)
        observed_ret+=float(t.ret)
        eligible+=1
    if not eligible:return None,{'eligible':0,'skipped':skipped}
    avgret/=eligible
    exceed=int(np.sum(pnl>=observed_pnl))
    metrics={'eligible_trades':eligible,'simulations':n,'window_days':window,
        'reference_eligible_pnl':round(observed_pnl,2),'journal_reference_pnl':round(observed_pnl,2),
        'reference_model_minus_journal_pnl':0.,
        'reference_eligible_avg_return_pct':round(observed_ret/eligible*100,4),
        'random_pnl_median':round(float(np.median(pnl)),2),
        'random_pnl_p05':round(float(np.percentile(pnl,5)),2),
        'random_pnl_p95':round(float(np.percentile(pnl,95)),2),
        'reference_pnl_percentile':round(float(np.mean(pnl<observed_pnl)*100),2),
        'random_runs_at_or_above_reference':exceed,
        'monte_carlo_upper_tail_p':round((exceed+1)/(n+1),6),
        'random_avg_return_median_pct':round(float(np.median(avgret)*100),4),
        'reference_avg_return_percentile':round(float(np.mean(avgret<observed_ret/eligible)*100),2),
        'entry_fill':'random five-minute bar open', 'exit_fill':'random five-minute bar close',
        'slippage_bps_per_side':0.0,'commission_per_order':0.0,'skipped':skipped,
        'warning':'Claude-style B11 replication: journal recorded PnL vs 5-minute randomized entries/exits; no extra modeled costs. Selection and journal data version do not yet match Claude S.pkl/t2.pkl. This is NOT a broker-fill-parity or daily-Sharpe test.'}
    runs=pd.DataFrame({'run':np.arange(seed,seed+n),'random_pnl':pnl,'random_avg_return_pct':avgret*100})
    return runs,metrics
