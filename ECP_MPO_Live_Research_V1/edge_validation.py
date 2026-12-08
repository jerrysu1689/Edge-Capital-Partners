"""Daily portfolio / buy-and-hold / randomized-entry validation for ECP.

Research scenario, NOT broker-verified account NAV. No proprietary MPO source needed.
All observed positions use recorded entry/exit *prices*, while randomized alternatives
use five-minute bars. Only complete price-matched live trades are included. Reports
explicitly distinguish modeled return series from account-statement returns.
"""
from __future__ import annotations
import hashlib, json, math
from pathlib import Path
import numpy as np
import pandas as pd

NY = 'America/New_York'


def hac_alpha(excess, market_excess):
    """Newey–West HAC intercept t-statistic for excess-return beta regression."""
    y=np.asarray(excess,float);m=np.asarray(market_excess,float)
    X=np.column_stack([np.ones(len(y)),m])
    b=np.linalg.lstsq(X,y,rcond=None)[0]
    u=y-X@b
    inverse=np.linalg.pinv(X.T@X)
    scores=X*u[:,None]
    meat=scores.T@scores
    lag=min(len(y)-1,max(1,int(4*(len(y)/100)**(2/9))))
    for j in range(1,lag+1):
        G=scores[j:].T@scores[:-j]
        meat+=(1-j/(lag+1))*(G+G.T)
    cov=inverse@meat@inverse
    se=np.sqrt(max(0.,cov[0,0]))
    return float(b[0]/se) if se>1e-14 else None,lag


def wilson_interval(success,n,z=1.959963984540054):
    """Binomial simulation-resolution interval, not a CI for genuine strategy alpha."""
    if n<1:return (None,None)
    p=success/n;d=1+z*z/n;c=(p+z*z/(2*n))/d
    h=z*np.sqrt((p*(1-p)+z*z/(4*n))/n)/d
    return (round(100*(c-h),3),round(100*(c+h),3))


def calculate_metrics(daily_return, annual_cash_rate=.042, reference_return=None):
    r=np.asarray(daily_return,float)
    r=r[np.isfinite(r)]
    if not len(r):return {}
    rf=annual_cash_rate/252.
    excess=r-rf
    vol=float(np.std(excess,ddof=1)) if len(r)>1 else 0.0
    downside=float(np.sqrt(np.mean(np.minimum(excess,0)**2)))
    nav=np.cumprod(1+r)
    peak=np.maximum.accumulate(np.r_[1.,nav])[1:]
    ret=float(nav[-1]-1)
    ans={'observations':int(len(r)), 'total_return_pct':round(ret*100,3),
         'annualized_return_pct':round(((1+ret)**(252/len(r))-1)*100,3) if ret>-1 else None,
         'sharpe':round(float(np.mean(excess)/vol*np.sqrt(252)),4) if vol>1e-14 else None,
         'sortino':round(float(np.mean(excess)/downside*np.sqrt(252)),4) if downside>1e-14 else None,
         'max_drawdown_pct':round(float(np.min(nav/peak-1)*100),3),
         'worst_day_pct':round(float(np.min(r)*100),3),
         'daily_skew':round(float(pd.Series(r).skew()),4) if len(r)>2 else None}
    if reference_return is not None:
        m=np.asarray(reference_return,float)
        if len(m)==len(r) and len(r)>3 and np.isfinite(m).all() and np.var(m-rf)>1e-14:
            x=m-rf; beta=float(np.cov(excess,x,ddof=1)[0,1]/np.var(x,ddof=1)); alpha=float(np.mean(excess)-beta*np.mean(x))
            resid=excess-alpha-beta*x
            se=float(np.std(resid,ddof=1)/np.sqrt(len(r))/np.std(x,ddof=1)) if np.std(x,ddof=1)>0 else np.nan
            t_hac,lag=hac_alpha(excess,x)
            ans.update(beta=round(beta,4), annualized_alpha_pct=round(alpha*252*100,3),
                       alpha_t_hac=round(t_hac,3) if t_hac is not None else None, hac_lags=lag,
                       information_ratio=round(float(alpha*np.sqrt(252)/np.std(resid,ddof=1)),4) if np.std(resid,ddof=1)>1e-14 else None,
                       inference_note='Newey-West HAC t-statistic accounts approximately for time dependence, but asset/sector factor selection and multiple testing remain unadjusted.')
    return ans


def load_bars(path):
    from research_v1 import read_ibkr_csv
    d=pd.read_csv(path,nrows=2)
    # A date-only daily index is a trading date, not a timestamp to convert to US/Eastern.
    if 'date' in d and len(str(d['date'].iloc[0]))==10:
        a=pd.read_csv(path); a.columns=[str(c).lower().strip() for c in a.columns]
        a['day']=pd.to_datetime(a['date'],errors='coerce').dt.normalize()
        a['close']=pd.to_numeric(a['close'],errors='coerce')
        a=a.dropna(subset=['day','close']).sort_values('day')
        return a[['day','close']]
    return read_ibkr_csv(path)[0]


def build_market(trades, price_dir, selected_ticker='ALL'):
    from research_v1 import discover_price_files, read_ibkr_csv
    files, duplicates=discover_price_files(price_dir)
    if selected_ticker!='ALL':files={k:v for k,v in files.items() if k==selected_ticker}
    indexed={}; failures=[]
    for name,path in files.items():
        if name not in set(trades.ticker):continue
        try:
            m=path.with_name(path.stem+'_manifest.json')
            bars,meta=read_ibkr_csv(path,m if m.exists() else None)
            if meta['manifest_status']=='ROW COUNT MISMATCH':
                failures.append({'ticker':name,'reason':'manifest row count mismatch'});continue
            day=pd.DatetimeIndex(sorted(bars.day.unique()))
            if len(day)<4:continue
            counts=bars.groupby('day',sort=True).size().values
            first=np.r_[0,counts.cumsum()[:-1]]
            last=counts.cumsum()-1
            indexed[name]={'bars':bars,'days':day,'first':first,'last':last,
                           'open':bars.open.to_numpy(float),'close':bars.close.to_numpy(float),'path':str(path)}
        except Exception as ex:failures.append({'ticker':name,'reason':repr(ex)})
    return indexed,failures,duplicates


def eligible_trades(trades,market,window=2,price_tolerance_pct=30):
    eligible=[];excluded=[]
    for row in trades.itertuples():
        key=row.ticker
        if key not in market:
            excluded.append({'row':int(row.row),'ticker':key,'reason':'missing_market_prices'});continue
        market_t=market[key];days=market_t['days']
        a=int(days.get_indexer([row.entry])[0]);b=int(days.get_indexer([row.exit])[0])
        if a<0 or b<0 or b<a:
            excluded.append({'row':int(row.row),'ticker':key,'reason':'entry_or_exit_session_unavailable'});continue
        hold=b-a
        low=max(0,a-window);high=min(len(days)-hold,a+window+1)
        if high<=low:
            excluded.append({'row':int(row.row),'ticker':key,'reason':'no_random_entry_window'});continue
        if not(np.isfinite(row.entry_price) and np.isfinite(row.exit_price) and row.entry_price>0 and row.exit_price>0 and row.shares>0):
            excluded.append({'row':int(row.row),'ticker':key,'reason':'invalid_reference_price'});continue
        # Price checks use nearest daily close; cannot definitively reject valid gap fills,
        # only flag for review. Splits/adjustment differences can create fictitious PnL.
        entry_close=market_t['close'][market_t['last'][a]]
        mismatch=abs(entry_close/row.entry_price-1)*100 if row.entry_price else np.inf
        eligible.append({'row':int(row.row),'ticker':key,'entry':a,'exit':b,'hold':hold,'choices':np.arange(low,high,dtype=int),
                         'shares':float(row.shares),'entry_price':float(row.entry_price),'exit_price':float(row.exit_price),
                         'journal_pnl':float(row.pnl),'entry_gap_pct':float(mismatch),'entry_date':row.entry,
                         'exit_date':row.exit})
    return eligible,excluded


def _add_position_events(pnl,exposure,global_lookup,market_t,ent,ext,entry_price,exit_price,shares,cost_bps,commission,observed=False):
    """Vectorized path; n paths each with its own entry / exit daily bar.
    Entry price is the first mark on entry day, exit price is last mark on exit day.
    """
    n=len(ent);rid=np.arange(n)
    day_close=market_t['close'][market_t['last']]
    max_h=int(np.max(ext-ent))
    # opening and closing costs are applied symmetrically to observed and randomized trades
    entry_cost=shares*entry_price*cost_bps/10000+commission
    exit_cost=shares*exit_price*cost_bps/10000+commission
    np.add.at(pnl,(rid,global_lookup[ent]),-entry_cost)
    for offset in range(max_h+1):
        active=(ext-ent)>=offset
        if not np.any(active):continue
        ia=rid[active];ii=ent[active]+offset
        if offset==0:
            prev=entry_price[active]
        elif offset==1:
            prev=entry_price[active]
        else:
            prev=day_close[ii-1]
        closing=ii==ext[active]
        marked=np.where(closing,exit_price[active],day_close[ii])
        if offset==0:
            delta=np.where(closing,shares*(exit_price[active]-entry_price[active]),0.)
        else:
            delta=shares*(marked-prev)
        delta-=np.where(closing,exit_cost[active],0.)
        np.add.at(pnl,(ia,global_lookup[ii]),delta)
        # end-of-day share exposure: no position left once exit executes
        if np.any(~closing):
            np.add.at(exposure,(ia[~closing],global_lookup[ii[~closing]]),shares*marked[~closing])


def daily_returns(pnl,exposure,capital=1000000,cash_rate=.042):
    """Research sleeve NAV; interest is paid/charged on prior-day cash balance.
    Full notional can exceed capital; borrowing has same rate (explicit simplification).
    """
    if capital<=0:raise ValueError('research capital must be positive')
    pnl=np.asarray(pnl,float);exposure=np.asarray(exposure,float)
    if pnl.shape!=exposure.shape:raise ValueError('daily PnL and exposure shape mismatch')
    r=np.zeros_like(pnl,dtype=float)
    prev=np.full(pnl.shape[0],float(capital))
    prev_exp=np.zeros(pnl.shape[0])
    for j in range(pnl.shape[1]):
        financing=(prev-prev_exp)*(cash_rate/252.)
        today=prev+pnl[:,j]+financing
        if np.any(today<=0):raise ValueError('Capital exhausted in the research sleeve; increase --capital-usd or use broker NAV')
        r[:,j]=(today-prev)/prev
        prev=today;prev_exp=exposure[:,j]
    return r,prev


def passive_benchmark(global_dates,market,eligible,capital,cash_rate,slip_bps,commission,exposure_weight=None):
    """Passive equal-dollar, buy once on common first test date, hold until end.
    Restricted to tickers with prices spanning complete comparison window.
    """
    if not eligible:return None,[], 'no eligible trades'
    first=global_dates[0];last=global_dates[-1]
    names=sorted(set(x['ticker'] for x in eligible))
    paths=[];omitted=[]
    for ticker in names:
        m=market[ticker];s=pd.Series(m['close'][m['last']],index=m['days']).reindex(global_dates).ffill()
        if not np.isfinite(s.iloc[0]) or not np.isfinite(s.iloc[-1]):
            omitted.append(ticker);continue
        paths.append((ticker,s.to_numpy(float)))
    if not paths:return None,omitted,'no ticker spans the comparison window'
    weight=(1.0 if exposure_weight is None else float(exposure_weight))/len(paths)
    price_pnl=np.zeros((1,len(global_dates)))
    exposure=np.zeros_like(price_pnl)
    for ticker,px in paths:
        shares=capital*weight/(px[0]*(1+slip_bps/10000))
        price_pnl[0,0]-=commission+shares*px[0]*slip_bps/10000
        price_pnl[0,1:]+=shares*np.diff(px)
        # on final date, sell with transaction costs; no exposure after end
        price_pnl[0,-1]-=commission+shares*px[-1]*slip_bps/10000
        exposure[0,:-1]+=shares*px[:-1]
    r,ending=daily_returns(price_pnl,exposure,capital,cash_rate)
    return {'status':'calculated','metrics':calculate_metrics(r[0],cash_rate),'returns':r[0], 'ending_nav':round(float(ending[0]),2),'tickers':len(paths),
            'omitted':omitted,'exposure_fraction':weight*len(paths),
            'note':'Price-return benchmark unless input candles are corporate-action/dividend total-return adjusted. Static equal initial weights; eligible-stock selection may have hindsight bias.'},omitted,None


def index_benchmark(path,global_dates,capital,cash_rate,slip_bps,commission):
    if not path:return {'status':'not_available','reason':'index price source not provided'}
    market=load_bars(path)
    day=pd.Series(market.close.values,index=market.day).groupby(level=0).last()
    px=day.reindex(global_dates).ffill()
    if pd.isna(px.iloc[0]) or pd.isna(px.iloc[-1]):return {'status':'not_available','reason':'index missing first or final benchmark date'}
    p=px.to_numpy(float);sh=capital/(p[0]*(1+slip_bps/10000))
    pnl=np.zeros((1,len(p)));exp=np.zeros_like(pnl)
    pnl[0,0]-=commission+sh*p[0]*slip_bps/10000
    pnl[0,1:]+=sh*np.diff(p)
    pnl[0,-1]-=commission+sh*p[-1]*slip_bps/10000
    exp[0,:-1]=sh*p[:-1]
    r,end=daily_returns(pnl,exp,capital,cash_rate)
    return {'status':'calculated','metrics':calculate_metrics(r[0],cash_rate),'returns':r[0], 'ending_nav':round(float(end[0]),2),
            'price_file':str(path),'data_type':'price return unless this input is adjusted for all dividends/splits'}


def run_scope(eligible,market,simulations,seed,window,capital,cash_rate,slippage_bps,commission,spy_path=None,qqq_path=None):
    if not eligible:return {'status':'blocked','reason':'no eligible market-matched trades'},None
    # Common daily calendar across covered tickers, limited to dates on which eligible references exist.
    first=min(x['entry_date'] for x in eligible);last=max(x['exit_date'] for x in eligible)
    dates=pd.DatetimeIndex(sorted(set().union(*[set(market[x['ticker']]['days']) for x in eligible if x['ticker'] in market])))
    dates=dates[(dates>=first)&(dates<=last)]
    n=len(dates);N=int(simulations)
    if N<1 or n<3:raise ValueError('insufficient simulations or trading days')
    index={d:i for i,d in enumerate(dates)}
    observed_pnl=np.zeros((1,n));observed_exposure=np.zeros((1,n))
    random_pnl=np.zeros((N,n));random_exposure=np.zeros((N,n))
    rng=np.random.default_rng(seed)
    mismatches=[];covered=[];entry_exclusions=[]
    for t in eligible:
        m=market[t['ticker']];ds=m['days'];h=t['hold']
        # Only simulated reference entries within the given research scope.
        choices=t['choices']
        choices=choices[(ds[choices]>=dates[0])&(ds[choices+h]<=dates[-1])]
        if not len(choices):entry_exclusions.append({'row':t['row'],'ticker':t['ticker'],'reason':'random alternative outside selected period'});continue
        indexes=np.array([index.get(pd.Timestamp(day),-1) for day in ds],dtype=int)
        if indexes[t['entry']]<0 or indexes[t['exit']]<0:continue
        observed_en=np.array([t['entry']]);observed_ex=np.array([t['exit']])
        observed_entry=np.array([t['entry_price']]);observed_exit=np.array([t['exit_price']])
        _add_position_events(observed_pnl,observed_exposure,indexes,m,observed_en,observed_ex,observed_entry,observed_exit,t['shares'],slippage_bps,commission)
        choice_bars=[]
        # Uniform selection of 5-minute bars across eligible sessions, like Claude ladder2.
        for day_ix in choices:
            lo=m['first'][day_ix];hi=m['last'][day_ix]
            choice_bars.extend(range(int(lo),int(hi)+1))
        if not choice_bars:continue
        entry_bars=rng.choice(np.asarray(choice_bars,int),size=N)
        # Find source day index per bar, robust to partial sessions.
        sampled_day=np.searchsorted(m['last'],entry_bars,side='left')
        exit_day=sampled_day+h
        exits_first=m['first'][exit_day];exits_last=m['last'][exit_day]
        exit_bars=exits_first+(rng.random(N)*(exits_last-exits_first+1)).astype(int)
        # An intraday trade cannot exit before it enters when hold=0.
        if h==0:exit_bars=np.maximum(exit_bars,entry_bars)
        drawn_entry=m['open'][entry_bars];drawn_exit=m['close'][exit_bars]
        # Exclude non-finite paths, never silently add NaNs to distribution.
        if not(np.isfinite(drawn_entry).all() and np.isfinite(drawn_exit).all() and (drawn_entry>0).all() and (drawn_exit>0).all()):
            entry_exclusions.append({'row':t['row'],'ticker':t['ticker'],'reason':'invalid sampled prices'});continue
        _add_position_events(random_pnl,random_exposure,indexes,m,sampled_day,exit_day,drawn_entry,drawn_exit,t['shares'],slippage_bps,commission)
        mismatches.append(t['entry_gap_pct']);covered.append(t)
    if not covered:return {'status':'blocked','reason':'no same-scope random alternative trades'},None
    ref_ret,ref_nav=daily_returns(observed_pnl,observed_exposure,capital,cash_rate)
    sim_ret,sim_nav=daily_returns(random_pnl,random_exposure,capital,cash_rate)
    # end-of-period NAV includes entry/exit costs, daily financing and compounding.
    sim_metrics=[calculate_metrics(row,cash_rate) for row in sim_ret]
    obs=calculate_metrics(ref_ret[0],cash_rate)
    rand_total=(sim_nav/capital-1)*100
    rand_sharpe=np.array([a.get('sharpe') if a.get('sharpe') is not None else np.nan for a in sim_metrics])
    rand_sortino=np.array([a.get('sortino') if a.get('sortino') is not None else np.nan for a in sim_metrics])
    rand_dd=np.array([a.get('max_drawdown_pct') for a in sim_metrics])
    def compare(metric_name, reference, values, higher=True):
        mask=np.isfinite(values)
        if not np.any(mask) or reference is None:return {'status':'not_available'}
        v=values[mask]
        n=len(v)
        lower=int(np.sum(v<reference)) if higher else int(np.sum(v>reference))
        surpass=n-lower
        ci=wilson_interval(lower,n)
        return {'status':'calculated','observed':round(float(reference),4),'random_median':round(float(np.median(v)),4),
            'random_p05':round(float(np.quantile(v,.05)),4),'random_p95':round(float(np.quantile(v,.95)),4),
            'percentile_pct':round(lower/n*100,3),'mc_resolution_95pct_interval_pct':ci,'random_at_or_better':surpass,
            'empirical_one_sided_p':round((surpass+1)/(n+1),6),'valid_runs':n}
    comparisons={'total_return_pct':compare('total_return_pct',obs.get('total_return_pct'),rand_total),
                 'sharpe':compare('sharpe',obs.get('sharpe'),rand_sharpe),
                 'sortino':compare('sortino',obs.get('sortino'),rand_sortino),
                 'max_drawdown_pct':compare('max_drawdown_pct',obs.get('max_drawdown_pct'),rand_dd)}
    bh,omitted,bh_reason=passive_benchmark(dates,market,covered,capital,cash_rate,slippage_bps,commission)
    average_exposure=float(np.mean(observed_exposure)/capital)
    matched,_,_=passive_benchmark(dates,market,covered,capital,cash_rate,slippage_bps,commission,average_exposure)
    spy=index_benchmark(spy_path,dates,capital,cash_rate,slippage_bps,commission)
    qqq=index_benchmark(qqq_path,dates,capital,cash_rate,slippage_bps,commission)
    # Regression against SPY only when complete index data covers dates.
    if spy.get('status')=='calculated':obs.update({k:v for k,v in calculate_metrics(ref_ret[0],cash_rate,spy['returns']).items() if k in ('beta','annualized_alpha_pct','information_ratio','alpha_t_hac','hac_lags','inference_note')})
    journal_total=float(sum(x['journal_pnl'] for x in covered))
    modeled_total=float(np.sum(observed_pnl))
    result={'status':'calculated_research_scenario','period_start':str(dates[0].date()),'period_end':str(dates[-1].date()),
            'sessions':n,'eligible_trades':len(covered),'covered_tickers':len(set(x['ticker'] for x in covered)),
            'research_capital_usd':capital,'cash_rate_annual':cash_rate,'commission_per_side':commission,
            'max_gross_exposure_x':round(float(np.max(observed_exposure)/capital),3),
            'mean_gross_exposure_x':round(float(np.mean(observed_exposure)/capital),3),
            'slippage_bps_per_side':slippage_bps,'random_simulations':N,
            'reference':{'metrics':obs,'end_nav_usd':round(float(ref_nav[0]),2),
                         'modeled_trade_pnl_usd':round(modeled_total,2),'journal_recorded_pnl_usd':round(journal_total,2),
                         'modeled_minus_journal_pnl_usd':round(modeled_total-journal_total,2),
                         'mean_entry_price_gap_pct':round(float(np.mean(mismatches)),3),
                         'entry_price_gap_gt_20pct_trades':int(np.sum(np.array(mismatches)>20))},
            'random_comparison':comparisons,
            'benchmarks':{'same_stock_equal_weight':_trim_benchmark(bh),'exposure_matched_equal_weight':_trim_benchmark(matched),
                          'SPY':_trim_benchmark(spy),'QQQ':_trim_benchmark(qqq)},
            'warnings':['Synthetic fixed-capital research sleeve, NOT broker NAV or realized account returns.',
                        'Stock candle data can be price-only (no dividends) and/or different corporate-action adjustments from recorded fills.',
                        'Recorded trade prices and account/reporting currencies are treated as USD; reconcile mixed-currency accounts and FX before use.',
                        'Random entries preserve original holding-session length but DO NOT recreate proprietary indicator exits.',
                        'Individual position overlap is retained; same tickers can overlap, as in journal.',
                        'Reference uses journal entry/exit prices; random uses 5-minute sampled entry open/exit close with same slippage/commissions.',
                        'Equal-weight passive stock benchmark uses an ex-post covered-ticker set and is descriptive.',
                        'Alpha/beta if shown are descriptive OLS and require factor adjustment plus robust errors.',
                        'No trade population or selection-bias parity with Claude source intermediate pickles yet.']}
    details=pd.DataFrame({'date':dates.astype(str),'observed_daily_return':ref_ret[0],
        'observed_daily_pnl':observed_pnl[0],'observed_gross_exposure':observed_exposure[0],
        'random_daily_return_median':np.median(sim_ret,axis=0),'random_daily_return_p05':np.quantile(sim_ret,.05,axis=0),
        'random_daily_return_p95':np.quantile(sim_ret,.95,axis=0),
        'buyhold_daily_return':bh['returns'] if bh else np.nan,
        'spy_daily_return':spy['returns'] if spy.get('status')=='calculated' else np.nan,
        'qqq_daily_return':qqq['returns'] if qqq.get('status')=='calculated' else np.nan})
    # Embedded chart values are downsampled deterministically; full daily series is exported.
    sample_idx=np.unique(np.linspace(0,len(dates)-1,min(130,len(dates)),dtype=int))
    lines={'MPO':ref_ret[0], 'Stock basket':bh['returns'] if bh else None,
           'SPY':spy['returns'] if spy.get('status')=='calculated' else None,
           'QQQ':qqq['returns'] if qqq.get('status')=='calculated' else None}
    result['equity_chart']={'dates':[str(dates[i].date()) for i in sample_idx],
        'series':{name: [round(float(x),4) for x in np.cumprod(1+r)[sample_idx]*100]
                  for name,r in lines.items() if r is not None}}
    # Explicit test criteria; not an automatic claim of a genuine edge.
    bh_metrics=bh['metrics'] if bh else None
    pass_vs_bh=bool(bh_metrics and all(obs.get(name) is not None and bh_metrics.get(name) is not None and
                 (obs[name]>bh_metrics[name] if name!='max_drawdown_pct' else obs[name]>bh_metrics[name])
                 for name in ('sharpe','sortino','max_drawdown_pct')))
    triple=all(comparisons[k].get('percentile_pct',0)>=90 for k in ('total_return_pct','sharpe','sortino'))
    result['assessment']={'daily_sharpe_sortino_drawdown_vs_basket':'provisional_pass' if pass_vs_bh else 'not_passed',
      'random_90th_on_return_sharpe_sortino':'provisional_pass' if triple else 'not_passed',
      'out_of_sample_minimum_trades_300':'provisional_pass' if len(covered)>=300 else 'not_passed',
      'broker_nav_verified':'not_verified','total_return_adjusted_benchmarks_verified':'not_verified',
      'edge_established':False,
      'verdict':'Research scenario only; broker reconciliation, dividend total returns, robust inference, multiple-testing and out-of-sample requirements not all satisfied.'}
    distributions=pd.DataFrame({'seed_run':np.arange(N)+seed,'random_total_return_pct':rand_total,
        'random_sharpe':rand_sharpe,'random_sortino':rand_sortino,'random_max_drawdown_pct':rand_dd})
    return result,{'daily':details,'runs':distributions,'excluded':pd.DataFrame(entry_exclusions)}


def _trim_benchmark(v):
    if v is None:return {'status':'not_available'}
    return {k:value for k,value in v.items() if k!='returns'}


def resolve_index(ticker,price_dir,override=None):
    if override:return override if Path(override).exists() else None
    from research_v1 import discover_price_files
    files,_=discover_price_files(price_dir)
    return str(files[ticker]) if ticker in files else None


def run_research(trades,price_dir,simulations=2000,seed=11,window=2,capital=1000000,cash_rate=.042,
                 slippage_bps=5.,commission=2.,selected_ticker='ALL',spy_file=None,qqq_file=None,out='results'):
    if simulations<=0:raise ValueError('simulations must be positive')
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    market,load_errors,duplicates=build_market(trades,price_dir,selected_ticker)
    eligible,excluded=eligible_trades(trades,market,window)
    if not eligible:
        result={'status':'blocked','reason':'No trades have both valid ticker bar histories and reference sessions',
                'load_errors':load_errors,'excluded_count':len(excluded)}
        (out/'edge_validation.json').write_text(json.dumps(result,indent=2));return result
    spy_file=resolve_index('SPY',price_dir,spy_file)
    qqq_file=resolve_index('QQQ',price_dir,qqq_file)
    results={'version':'1.7','method':'five_minute_randomized_entry_exit_with_daily_accounting',
             'capital_type':'user-defined hypothetical research sleeve, NOT broker account NAV',
             'eligibility':{'total_journal_trades':len(trades),'price_matched':len(eligible),'excluded':len(excluded),
                            'load_errors':load_errors,'duplicate_price_candidates':duplicates},
             'scopes':{}}
    pd.DataFrame(excluded).to_csv(out/'edge_trade_exclusions.csv',index=False)
    cut=pd.Timestamp('2026-08-01')
    for scope in ('all','pre','post'):
        subset=[t for t in eligible if scope=='all' or (t['entry_date']<cut if scope=='pre' else t['entry_date']>=cut)]
        if not subset:
            results['scopes'][scope]={'status':'blocked','reason':'no eligible trades in period'};continue
        # Keep random paths independent across scopes for repeatability.
        scope_seed=seed+{'all':0,'pre':3000011,'post':6000017}[scope]
        try:
            result,details=run_scope(subset,market,simulations,scope_seed,window,capital,cash_rate,
                                       slippage_bps,commission,spy_file,qqq_file)
            results['scopes'][scope]=result
            if details:
                details['daily'].to_csv(out/f'edge_daily_{scope}.csv',index=False)
                details['runs'].to_csv(out/f'edge_random_runs_{scope}.csv',index=False)
                if len(details['excluded']):details['excluded'].to_csv(out/f'edge_scope_exclusions_{scope}.csv',index=False)
        except Exception as ex:
            results['scopes'][scope]={'status':'blocked','reason':f'{type(ex).__name__}: {ex}'}
    rows=[]
    for scope,z in results['scopes'].items():
        if z.get('status')!='calculated_research_scenario':continue
        for check,result in z['assessment'].items():
            if check=='verdict':continue
            rows.append({'period':scope,'check':check,'status':result,'eligible_trades':z['eligible_trades'],
                         'research_capital_usd':capital})
    post=results['scopes'].get('post',{})
    active=post.get('status')=='calculated_research_scenario'
    post_n=post.get('eligible_trades',0) if active else 0
    post_mc=post.get('random_comparison',{}) if active else {}
    triple_post=all(post_mc.get(metric,{}).get('percentile_pct',0)>=90 for metric in ('total_return_pct','sharpe','sortino'))
    results['overall_verdict']={
      'edge_proven':False,
      'post_august_eligible_trades':post_n,
      'post_august_300_trade_requirement_met':post_n>=300,
      'post_august_mc_90th_on_all_three_metrics':triple_post,
      'broker_verified_nav':False,
      'dividend_and_fx_reconciled':False,
      'source_population_reconciled_with_jerry':False,
      'status':'EVIDENCE INCOMPLETE: no proof of strategy edge or superiority to passive investing until data/benchmark parity and pre-specified tests are satisfied.'}
    pd.DataFrame(rows).to_csv(out/'edge_decision_matrix.csv',index=False)
    (out/'edge_validation.json').write_text(json.dumps(results,indent=2,allow_nan=False,default=str))
    return results
