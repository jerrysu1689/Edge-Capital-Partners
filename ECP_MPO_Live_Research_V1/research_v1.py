#!/usr/bin/env python3
"""ECP live-journal research V1. Offline HTML report, deterministic matched-entry simulations.
Use journal trades; not TradingView. Historical prices are required for matched random tests.
"""
from __future__ import annotations
import argparse, json, html, hashlib, math, re, csv
from pathlib import Path
from datetime import datetime, timedelta, timezone
import numpy as np
import pandas as pd
from openpyxl import load_workbook
from journal_audit import write_audit
from mc_five_minute import simulate as simulate_five_minute

NY='America/New_York'
BASELINES={'B1': 'Whole-book closed-trade metrics', 'B2':'SPY beta/alpha per holding window',
'B3':'VIX movement vs return regression', 'B4':'VIX spike-entry timing',
'B5':'±10-day 18-ticker random entry benchmark','B6':'Post-Aug-2026 random entry benchmark',
'B7':'SPY exposure-matched book','B8':'TradingView alert results','B9':'Exit sensitivity',
'B10':'Equal-dollar position sizing','B11':'±2/5/10/20-day ladder',
'B12':'Same-day entry/exit bar decomposition', 'B13':'VIX level + five-day direction',
'B14':'Single-name live edge tests','B15':'Additional account-specific tests','B16':'Additional account-specific tests'}

def numeric(v):
    try:
        if v is None or isinstance(v,str) and (not v.strip() or v.startswith('#')):return float('nan')
        return float(v)
    except (TypeError,ValueError):return float('nan')

def excel_date(v):
    if hasattr(v,'year'):return pd.Timestamp(v).normalize()
    x=numeric(v)
    if np.isfinite(x) and 40000<x<60000:return pd.Timestamp('1899-12-30')+pd.Timedelta(days=x)
    return pd.NaT

def load_journal(path):
    w=load_workbook(filename=str(path), read_only=True, data_only=True)
    sheet=next((s for s in w.worksheets if s.title.startswith('Trading Strategy')),None)
    if sheet is None:raise ValueError('Trading Strategy sheet missing')
    rows=sheet.iter_rows(min_row=21, max_row=3500, min_col=1, max_col=19, values_only=True)
    out=[]; anomalies=[]; extras=0; open_count=0
    for ix,row in enumerate(rows,21):
        ticker=str(row[3]).strip().upper() if row[3] is not None else ''
        if not ticker or ticker in ('NONE','NAN'):continue
        is_main=bool(np.isfinite(numeric(row[0])) and 2020<=numeric(row[0])<=2035)
        if not is_main:
            extras+=1;continue
        entry,exit=excel_date(row[1]),excel_date(row[2])
        open_px,exit_px,shares,cost,pnl=[numeric(row[k]) for k in (4,5,6,7,9)]
        if pd.isna(entry) or not np.isfinite(open_px) or not np.isfinite(shares) or open_px<=0 or shares<=0:
            anomalies.append({'row':ix,'reason':'Invalid entry, price, or shares','ticker':ticker});continue
        if pd.isna(exit) or not np.isfinite(exit_px):open_count+=1;continue
        if exit<entry:
            anomalies.append({'row':ix,'reason':'Exit precedes entry','ticker':ticker});continue
        if not np.isfinite(pnl):
            anomalies.append({'row':ix,'reason':'No recorded PnL','ticker':ticker});continue
        ret=pnl/cost if np.isfinite(cost) and cost>0 else (exit_px/open_px-1)
        out.append(dict(row=ix,ticker=ticker,entry=entry,exit=exit,entry_price=open_px,exit_price=exit_px,shares=shares,cost=cost,pnl=pnl,ret=ret,hold_calendar_days=(exit-entry).days))
    df=pd.DataFrame(out)
    if df.empty:raise ValueError('No dated closed trades parsed')
    return df,{'source_sheet':sheet.title,'main_closed_trades':len(df),'main_open_positions':open_count,'extra_rows_outside_main_table':extras,'invalid_main_rows':len(anomalies),'invalid_examples':anomalies[:20]}

def load_vix(path):
    a=pd.read_csv(path,encoding='utf-8-sig');a.columns=[c.lower().strip() for c in a.columns]
    a['date']=pd.to_datetime(a['date'],utc=True).dt.tz_localize(None).dt.normalize()
    a=a.dropna(subset=['date','close']).drop_duplicates('date').sort_values('date').set_index('date')
    a['change_5d']=a['close'].pct_change(5)
    a['rank_252']=a['close'].rolling(252,min_periods=252).apply(lambda x: float(np.mean(x<=x[-1])),raw=True)
    a['log_close']=np.log(a['close'].where(a['close']>0))
    return a

def vix_tags(trades,vix):
    t=trades.copy();dates=vix.index.to_numpy(dtype='datetime64[ns]');entry=t['entry'].to_numpy(dtype='datetime64[ns]');end=t['exit'].to_numpy(dtype='datetime64[ns]')
    prior=np.searchsorted(dates,entry,side='left')-1
    ex=np.searchsorted(dates,end,side='right')-1
    def lookup(col,idx):
        arr=vix[col].to_numpy();res=np.full(len(idx),np.nan);ok=(idx>=0)&(idx<len(arr));res[ok]=arr[idx[ok]];return res
    t['vix_prior']=lookup('close',prior)
    t['vix_5d_prior']=lookup('change_5d',prior)
    t['vix_rank_prior']=lookup('rank_252',prior)
    t['vix_log_change_hold']=lookup('log_close',ex)-lookup('log_close',prior)
    t['vix_regime']=np.select([
        (t.vix_prior<20)&(t.vix_5d_prior<0),(t.vix_prior<20)&(t.vix_5d_prior>=0),
        (t.vix_prior>=20)&(t.vix_5d_prior<0),(t.vix_prior>=20)&(t.vix_5d_prior>=0)],
        ['Below 20 · falling','Below 20 · rising','20+ · falling','20+ · rising'],default='Missing')
    return t

def stats(df):
    p=df['pnl'].to_numpy(float);r=df['ret'].to_numpy(float)
    win=p>0;lose=p<0
    pf=p[win].sum()/-p[lose].sum() if lose.any() else None
    return {'closed_trades':len(df),'tickers':int(df.ticker.nunique()),'total_pnl_usd_as_recorded':round(float(p.sum()),2),
            'win_rate_pct':round(float(win.mean()*100),2),'profit_factor':round(float(pf),4) if pf is not None else None,
            'mean_trade_return_pct':round(float(np.nanmean(r)*100),4),
            'mean_winner_return_pct':round(float(np.nanmean(r[win])*100),4) if win.any() else None,
            'mean_loser_return_pct':round(float(np.nanmean(r[lose])*100),4) if lose.any() else None,
            'median_trade_return_pct':round(float(np.nanmedian(r)*100),4),
            'first_entry':str(df.entry.min().date()),'last_exit':str(df.exit.max().date())}

def regime_summary(t):
    x=[]
    for key,g in t.groupby('vix_regime',sort=False):
        r=stats(g);x.append({'regime':key,'trades':len(g),'average_return_pct':r['mean_trade_return_pct'],
                            'profit_factor':r['profit_factor'],'pnl':r['total_pnl_usd_as_recorded']})
    return sorted(x,key=lambda v:v['regime'])

def read_ibkr_csv(path,manifest=None):
    d=pd.read_csv(path,encoding='utf-8-sig');raw_cols=list(d.columns);cols={str(c).strip().lower():c for c in d.columns}
    ts=next((cols[k] for k in ('datetime_utc','timestamp','datetime','date','time','datetime_et') if k in cols),None)
    if ts is None:raise ValueError('No timestamp field in '+str(path)+'; columns='+str(raw_cols))
    if ts.lower()=='datetime_et':
        date=pd.to_datetime(d[ts],errors='coerce').dt.tz_localize(NY).dt.tz_convert(NY)
    else:
        date=pd.to_datetime(d[ts],utc=True,errors='coerce').dt.tz_convert(NY)
    out=pd.DataFrame({'time':date})
    for name in ('open','high','low','close'):
        if name not in cols:raise ValueError('Missing '+name+' in '+str(path))
        out[name]=pd.to_numeric(d[cols[name]],errors='coerce')
    out=out.dropna().drop_duplicates('time').sort_values('time');out['day']=out['time'].dt.tz_localize(None).dt.normalize()
    details={'file':str(path),'bars':len(out),'first':str(out.time.min()),'last':str(out.time.max()),'manifest_status':'not supplied'}
    if manifest and Path(manifest).exists():
        j=json.loads(Path(manifest).read_text());details['manifest_status']='matched' if int(j.get('bars_saved',-1))==len(out) else 'ROW COUNT MISMATCH';details['manifest_bars']=j.get('bars_saved')
    return out,details

def mc_matched_entry_day(trades,bars,simulations=2000,window=2,seed=11,slippage_bps=5.0,commission_per_order=2.0):
    """One independently drawn matched-date trade per reference trade per simulation.
    Random day +/- N observed market sessions, retain observed trading-session holding gap.
    Match entry at first available bar OPEN and exit at last bar CLOSE; does not claim fill parity.
    """
    bar_days=np.array(sorted(pd.unique(bars['day'])),dtype='datetime64[ns]')
    first=bars.groupby('day',sort=True)['open'].first().to_numpy(float)
    last=bars.groupby('day',sort=True)['close'].last().to_numpy(float)
    use=[];skipped={'entry_not_available':0,'exit_not_available':0,'no_window':0}
    for row in trades.itertuples():
        ent=np.datetime64(row.entry,'ns');ex=np.datetime64(row.exit,'ns')
        ent_ix=np.searchsorted(bar_days,ent)
        exit_ix=np.searchsorted(bar_days,ex)
        if ent_ix>=len(bar_days) or bar_days[ent_ix]!=ent:skipped['entry_not_available']+=1;continue
        if exit_ix>=len(bar_days) or bar_days[exit_ix]!=ex:skipped['exit_not_available']+=1;continue
        hold=exit_ix-ent_ix
        choices=np.arange(max(0,ent_ix-window),min(len(bar_days)-hold,ent_ix+window+1))
        if len(choices)==0:skipped['no_window']+=1;continue
        # Model the observed entry/exit using EXACTLY the same fill convention
        # as random draws. Never compare broker/journal fill PnL to modeled fills.
        ref_entry=first[ent_ix]*(1+slippage_bps/10000)
        ref_exit=last[exit_ix]*(1-slippage_bps/10000)
        ref_model_pnl=row.shares*(ref_exit-ref_entry)-2*commission_per_order
        ref_model_ret=ref_model_pnl/(row.shares*ref_entry)
        use.append((choices,hold,row.shares,row.pnl,row.ret,row.cost,row.entry,ref_model_pnl,ref_model_ret))
    if not use:return None,{'eligible':0,'skipped':skipped}
    rng=np.random.default_rng(seed);N=int(simulations);results=np.zeros(N);rets=np.zeros(N);worse=np.zeros(N)
    for choices,hold,shares,pnl,ret,cost,entry,ref_model_pnl,ref_model_ret in use:
        idx=rng.choice(choices,size=N)
        en=first[idx]*(1+slippage_bps/10000)
        out=last[idx+hold]*(1-slippage_bps/10000)
        pl=shares*(out-en)-2*commission_per_order
        results+=pl
        rets+=pl/(shares*en)
    rets=rets/len(use)
    journal_reference=sum(u[3] for u in use)
    reference=sum(u[7] for u in use)
    reference_avg_return=float(np.mean([u[8] for u in use]))
    answer={'eligible_trades':len(use),'simulations':N,'window_days':window,'entry_fill':'first RTH bar open','exit_fill':'last RTH bar close','slippage_bps_per_side':slippage_bps,'commission_per_order':commission_per_order,
        'reference_eligible_pnl':round(float(reference),2),'journal_reference_pnl':round(float(journal_reference),2),
        'reference_model_minus_journal_pnl':round(float(reference-journal_reference),2),
        'reference_eligible_avg_return_pct':round(reference_avg_return*100,3),
        'random_pnl_median':round(float(np.median(results)),2),'random_pnl_p05':round(float(np.percentile(results,5)),2),
        'random_pnl_p95':round(float(np.percentile(results,95)),2),'reference_pnl_percentile':round(float(np.mean(results<reference)*100),2),
        'random_runs_at_or_above_reference':int(np.sum(results>=reference)),
        'monte_carlo_upper_tail_p':round(float((1+np.sum(results>=reference))/(N+1)),6),
        'random_avg_return_median_pct':round(float(np.median(rets)*100),3),'reference_avg_return_percentile':round(float(np.mean(rets<reference_avg_return)*100),2),
        'skipped':skipped,'warning':'Modeled reference and random draws share first-RTH-open/last-RTH-close fills and modeled costs. Journal PnL is reported as the original reference in Claude mode. This does not reproduce actual broker fills or MPO exit rules.'}
    return pd.DataFrame({'run':np.arange(seed,seed+N),'random_pnl':results,'random_avg_return_pct':100*rets}),answer

def discover_price_files(folder):
    """Return one canonical IBKR CSV per ticker; prefer dated RTH files with matching manifests."""
    folder=Path(folder)
    selected={}; discarded=[]
    if not folder.exists():
        raise FileNotFoundError(f"Price directory not found: {folder}")
    for path in sorted(folder.glob('*.csv')):
        name=path.stem
        m=re.match(r'^([A-Za-z0-9.\^!\-]+)_(?:5_mins_RTH[01]_|5min_RTH|[0-9]+_mins_RTH[01]_)',name,re.I)
        if not m:continue
        ticker=m.group(1).upper()
        if ticker in ('VIX','VVIX','VIX3M'):continue
        manifest=path.with_name(name+'_manifest.json')
        # Prefer dated files, with matching manifests; deterministic tie-break.
        rank=(int(bool(re.search(r'20[0-9]{6}_20[0-9]{6}',name))),int(manifest.exists()),path.stat().st_size,path.name)
        if ticker not in selected or rank>selected[ticker][0]:
            if ticker in selected:discarded.append({'ticker':ticker,'ignored':str(selected[ticker][1]),'chosen':str(path)})
            selected[ticker]=(rank,path)
        else:discarded.append({'ticker':ticker,'ignored':str(path),'chosen':str(selected[ticker][1])})
    return {k:v[1] for k,v in sorted(selected.items())},discarded

def run_multi_ticker_mc(trades,price_dir,simulations,seed,slippage_bps,commission_per_order,selected_ticker='ALL',window_days=2,method='claude_baseline'):
    files,discarded=discover_price_files(price_dir)
    if selected_ticker!='ALL':files={k:v for k,v in files.items() if k==selected_ticker}
    coverage=[];by_ticker=[];scopes={};run_exports={}
    ticker_counts=trades.groupby('ticker').size().to_dict()
    all_tickers=sorted(set(trades.ticker))
    for symbol in all_tickers:
        if selected_ticker!='ALL' and symbol!=selected_ticker:continue
        coverage.append({'ticker':symbol,'journal_closed_trades':int(ticker_counts[symbol]),'file':str(files[symbol]) if symbol in files else '', 'status':'pending' if symbol in files else 'missing_price_csv', 'eligible_trades':0,'manifest_status':'not checked'})
    totals={k:{'pnl':np.zeros(simulations),'returns_weighted':np.zeros(simulations),'reference_pnl':0.0,'journal_reference_pnl':0.0,'reference_ret_weighted':0.0,'trades':0,'tickers':0} for k in ('all','pre','post')}
    for i,item in enumerate(coverage):
        symbol=item['ticker']
        if symbol not in files:continue
        path=files[symbol];manifest=path.with_name(path.stem+'_manifest.json')
        try:
            bars,details=read_ibkr_csv(path,manifest if manifest.exists() else None)
            item['manifest_status']=details['manifest_status'];item['bars']=details['bars']
            if item['manifest_status']=='ROW COUNT MISMATCH':
                item['status']='manifest_mismatch';continue
            full=trades[trades.ticker==symbol]
            for period,subset in [('all',full),('pre',full[full.entry<pd.Timestamp('2026-08-01')]),('post',full[full.entry>=pd.Timestamp('2026-08-01')])]:
                if subset.empty:continue
                # deterministic but independent random streams per ticker and period
                independent_seed=int(seed+int.from_bytes(hashlib.sha256(symbol.encode()).digest()[:4], 'big')+{'all':0,'pre':3000011,'post':6000017}[period])
                runs,metrics=(simulate_five_minute(subset,bars,simulations,window_days,independent_seed) if method=='claude_baseline' else mc_matched_entry_day(subset,bars,simulations,window_days,independent_seed,slippage_bps,commission_per_order))
                if runs is None:continue
                n=metrics['eligible_trades'];tot=totals[period]
                tot['pnl']+=runs.random_pnl.to_numpy(float)
                tot['returns_weighted']+=runs.random_avg_return_pct.to_numpy(float)*n
                tot['reference_pnl']+=metrics['reference_eligible_pnl']
                tot['journal_reference_pnl']+=metrics['journal_reference_pnl']
                tot['reference_ret_weighted']+=metrics['reference_eligible_avg_return_pct']*n
                tot['trades']+=n;tot['tickers']+=1
                by_ticker.append({'ticker':symbol,'period':period,**metrics})
                if period=='all':item['eligible_trades']=n
            item['status']='simulated' if item['eligible_trades'] else 'no_eligible_trades'
        except Exception as e:
            item['status']='error';item['error']=f'{type(e).__name__}: {e}'
    for period,tot in totals.items():
        if not tot['trades']:continue
        pnl=tot['pnl'];ret=tot['returns_weighted']/tot['trades']
        reference=tot['reference_pnl'];ref_ret=tot['reference_ret_weighted']/tot['trades']
        scopes[period]={'period':period,'eligible_trades':tot['trades'],'covered_tickers':tot['tickers'],
          'simulations':simulations,'window_days':window_days,'method':method,'reference_eligible_pnl':round(reference,2),
          'journal_reference_pnl':round(tot['journal_reference_pnl'],2),
          'reference_model_minus_journal_pnl':round(reference-tot['journal_reference_pnl'],2),
          'reference_eligible_avg_return_pct':round(ref_ret,3),
          'random_pnl_median':round(float(np.median(pnl)),2),
          'random_pnl_p05':round(float(np.percentile(pnl,5)),2),
          'random_pnl_p95':round(float(np.percentile(pnl,95)),2),
          'reference_pnl_percentile':round(float(np.mean(pnl<reference)*100),2),
          'random_runs_at_or_above_reference':int(np.sum(pnl>=reference)),
          'monte_carlo_upper_tail_p':round(float((1+np.sum(pnl>=reference))/(simulations+1)),6),
          'random_avg_return_median_pct':round(float(np.median(ret)),3),
          'reference_avg_return_percentile':round(float(np.mean(ret<ref_ret)*100),2),
          'warning':('Claude-style five-minute random entry/exit baseline, journal recorded reference, zero added costs; not a broker-execution or daily-NAV test.' if method=='claude_baseline' else 'Legacy modeled RTH first-open/last-close; not a broker-execution or daily-NAV test.')}
        run_exports[period]=pd.DataFrame({'run':np.arange(seed,seed+simulations),
                      'random_pnl':pnl,'random_avg_return_pct':ret})
    return {'scopes':scopes,'by_ticker':by_ticker,'coverage':coverage,'duplicates':discarded,
            'available_files':len(files),'simulated_tickers':sum(x['status']=='simulated' for x in coverage)},run_exports


# Jerry's December 2026 v2 figures are references, not pre-verified truth.
JERRY_MC_REFERENCE = {
    2: {'all':99.8,'post':87.0},
    5: {'all':99.0,'post':66.0},
    10:{'all':82.0,'post':46.0},
    20:{'all':63.0,'post':29.0},
}

def build_reconciliation(mc, window_days, ladder_results=None):
    """Descriptive cross-method comparison; never call a percentile matched without population/price parity."""
    ladder_results=ladder_results or {window_days:mc}
    out=[]
    for window,run in sorted(ladder_results.items()):
        for period in ['all','post']:
            observed=run.get('scopes',{}).get(period)
            expected=JERRY_MC_REFERENCE[window][period]
            if not observed:
                out.append({'window_days':window,'period':period,'jerry_pct':expected,'ours_pct':None,
                    'delta_pp':None,'our_trades':0,'jerry_trades':1016 if period=='all' else 281,
                    'status':'blocked','reason':'No eligible matching historical ticker data for this period.'})
                continue
            ours=observed['reference_pnl_percentile']
            count_ref=1016 if period=='all' else 281
            reasons=[]
            if observed['eligible_trades']!=count_ref:
                reasons.append('Population mismatch ('+str(observed['eligible_trades'])+' vs '+str(count_ref)+' eligible trades).')
            reasons.append('V1.6 uses five-minute entry and exit randomization in Claude mode, but original S.pkl/t2.pkl trade IDs and RNG iteration order are unavailable.' if observed.get('method')=='claude_baseline' else 'Legacy mode uses first-session-open/last-session-close prices, unlike Jerry.')
            reasons.append('Execution-path matching, journal dataset snapshot, and per-trade random stream alignment remain unreconciled.')
            out.append({'window_days':window,'period':period,'jerry_pct':expected,'ours_pct':ours,
                'delta_pp':round(ours-expected,2),'our_trades':observed['eligible_trades'],
                'jerry_trades':count_ref,'exceedances':observed['random_runs_at_or_above_reference'],
                'simulations':observed['simulations'],'status':'not_comparable',
                'reason':' '.join(reasons)})
    return out

def calculate_b3(t):
    q=t[['vix_log_change_hold','ret']].dropna()
    if len(q)<5:return None
    X=np.vstack((np.ones(len(q)),q.vix_log_change_hold.values)).T
    beta=np.linalg.lstsq(X,q.ret.values,rcond=None)[0];prediction=X@beta
    ss=np.sum((q.ret.values-prediction)**2);sst=np.sum((q.ret.values-np.mean(q.ret.values))**2)
    return {'count':len(q),'intercept_pct':round(float(beta[0]*100),3),'slope':round(float(beta[1]),3),'r2':round(float(1-ss/sst),4) if sst>0 else None,'note':'Descriptive unclustered OLS; not Jerry’s final inference.'}

def serializable(df):
    return df.assign(entry=df.entry.dt.strftime('%Y-%m-%d'),exit=df.exit.dt.strftime('%Y-%m-%d')).replace({np.nan:None})

def safe_json(v):return json.dumps(v,ensure_ascii=False,allow_nan=False,default=str)

def build_html(summary,regimes,tickers,mc,quality,b3,baselines,by_period,scope_regimes,reconciliation,configuration):
    payload=safe_json({'summary':summary,'regimes':regimes,'tickers':tickers,'mc':mc,'quality':quality,'b3':b3,'baselines':baselines,'by_period':by_period,'regime_by_scope':scope_regimes,'reconciliation':reconciliation,'configuration':configuration})
    # All content fully embedded. Filtering is client-side; no external scripts/fonts/CDNs.
    return '''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ECP · MPO Live Research</title><style>
:root{--bg:#f5f7fb;--card:#fff;--ink:#182437;--muted:#617084;--border:#e1e7ef;--blue:#2355be;--green:#087a58;--amber:#a15f11;--red:#b02a3c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header{background:#142642;color:white;padding:26px max(24px,calc((100vw - 1240px)/2))}header h1{font-size:25px;margin:2px 0}header p{margin:0;color:#b9c9de}.shell{max-width:1240px;margin:auto;padding:22px}
.head{display:flex;gap:14px;flex-wrap:wrap;align-items:center;justify-content:space-between}.pill{font-size:11px;font-weight:700;border-radius:20px;padding:5px 10px;background:#eaf2ff;color:#2355be}.note{color:var(--muted);font-size:12px}.filters{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0}select{padding:10px 12px;border:1px solid var(--border);border-radius:8px;background:white;min-width:170px;color:var(--ink)}
.tabs{display:flex;gap:6px;overflow:auto;padding:0 0 10px;margin-bottom:14px}.tabs button{border:0;background:#e9edf5;color:#46546a;padding:10px 15px;border-radius:8px;white-space:nowrap;cursor:pointer;font-weight:600}.tabs button.active{background:#193f87;color:white}
.panel{display:none}.panel.active{display:block}.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.card{background:var(--card);border:1px solid var(--border);padding:18px;border-radius:12px;box-shadow:0 2px 10px #15305006;margin-bottom:14px}.metric .caption{font-size:12px;color:var(--muted)}.metric .num{font-size:26px;font-weight:760;letter-spacing:-.7px;margin:4px 0}.metric .small{font-size:11px;color:var(--muted)}h2{font-size:18px;margin:2px 0 14px}h3{font-size:15px;margin:0 0 10px}.tablewrap{overflow:auto}table{width:100%;border-collapse:collapse;font-size:13px}th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);background:#f6f8fc}td,th{padding:11px;border-bottom:1px solid var(--border);white-space:nowrap}td.num{text-align:right;font-variant-numeric:tabular-nums}th.num{text-align:right}.status{border-radius:6px;font-weight:650;padding:3px 7px;font-size:11px;background:#edf0f4;color:#546176}.status.partial{background:#fff2df;color:#935b08}.status.done{background:#def6ec;color:#0b7656}.status.blocked{background:#edf0f4;color:#58647a}.banner{background:#fff9e9;border:1px solid #f1dfb9;color:#75500e;padding:12px 16px;border-radius:9px;margin-bottom:15px}.legend{display:flex;gap:15px;flex-wrap:wrap;color:var(--muted);font-size:12px}canvas{width:100%;height:280px;display:block}.subtle{font-size:12px;color:var(--muted);margin-top:8px}.empty{padding:25px;background:#f6f8fc;border:1px dashed #c7d2df;border-radius:9px;color:var(--muted)}.twocol{display:grid;grid-template-columns:1fr 1fr;gap:14px}.good{color:var(--green)}.warn{color:var(--amber)}.vix-lead{padding:13px 16px;border-left:3px solid var(--blue);background:#f1f6ff;border-radius:6px;margin:12px 0}.vix-lead p{margin:5px 0}.vix-meta{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}.vix-meta span{background:#eef1f6;padding:5px 10px;border-radius:20px;font-size:12px;color:#46546a}.vix-regime-row{display:grid;grid-template-columns:190px 1fr 90px;align-items:center;gap:10px;margin:10px 0}.vix-track{height:12px;border-radius:6px;background:#edf0f4;overflow:hidden}.vix-fill{height:100%;background:#4169ad}.vix-pill{font-size:11px;color:var(--muted)}@media(max-width:600px){.vix-regime-row{grid-template-columns:110px 1fr 60px}}@media(max-width:900px){.grid{grid-template-columns:repeat(2,1fr)}.twocol{grid-template-columns:1fr}}@media(max-width:500px){.grid{grid-template-columns:1fr}}
details.explain{background:#f8fafc;border:1px solid #dfe6f1;border-radius:9px;padding:12px 16px;margin:12px 0}details.explain summary{font-weight:700;cursor:pointer;color:#214774}details.explain p{margin:7px 0}details.explain ul{margin:6px 0;padding-left:20px}.method-panel{border-left:3px solid #4d75ad;padding:12px 16px;background:#eff5fc;margin-bottom:15px;border-radius:5px}.method-panel h3{margin:0 0 6px}.label-p{color:#7c3b17;font-weight:700}.tab-method{font-size:12px;color:#516782}.warning-soft{background:#fff8e9;padding:10px 14px;border-radius:8px;margin:10px 0}
</style></head><body><header><h1>ECP / MPO — Live Research</h1><p>V1.6 research and audit dashboard · Observed journal trades, independent market data and evidence quality</p></header>
<main class="shell"><div class="head"><div><h2>Research overview</h2><div class="note">Live trading journal only · Standalone offline HTML · No TradingView integration</div></div><span class="pill">V1.6 · FIVE-MINUTE RESEARCH</span></div>
<div class="banner">Evidence status matters: profitability alone is not proof of an MPO timing edge. Confidence and risk-adjusted measures need complete ticker prices, broker account NAV, and execution reconciliation. No results are invented for missing data.</div>
<div class="filters"><label>Scope <select id="scope"><option value="all">All live trades</option><option value="pre">Before Aug 2026</option><option value="post">Aug 2026 onward (OOS)</option></select></label><label>Ticker <select id="ticker"><option value="ALL">All tickers</option></select></label></div>
<div class="tabs" id="tabs"><button data-tab="overview" class="active">Overview</button><button data-tab="performance">Performance</button><button data-tab="monte">Monte Carlo</button><button data-tab="vix">VIX Analysis</button><button data-tab="validation">Validation & Data Quality</button><button data-tab="methods">Methods</button></div>
<section class="panel active" id="overview"><div class="method-panel"><h3>How to read this overview</h3><p>Population: closed, dated live journal trades, not paper TradingView backtests. Metrics above are descriptive until execution and daily-account NAV reconcile. Monte Carlo coverage is only the tickers with historical candles; VIX coverage can be wider.</p><p><strong>Interpretation:</strong> a high Monte Carlo percentile is a rank against the specified random benchmark, not a probability that MPO has an edge. In Claude baseline mode no extra costs are added; in legacy mode modeled costs are symmetric. Review recent trades, random exceedances, trade coverage and original journal selection before concluding.</p></div><div class="grid" id="metrics"></div><div class="card"><h3>How reliable is MPO compared with alternatives?</h3><p class="note">This scorecard separates observed random-entry evidence from buy-and-hold and risk-adjusted comparisons that still need daily portfolio accounting. It updates when you change ticker or period.</p><div class="grid" id="benchmarkScorecard"></div><div id="benchmarkExplanation"></div></div><div class="twocol"><div class="card"><h3>Evidence of an edge</h3><div id="edgeMessage"></div></div><div class="card"><h3>Data availability</h3><div id="qualitySummary"></div></div></div><div class="card"><h3>VIX regime snapshot</h3><div id="overviewRegimes"></div></div></section>
<section class="panel" id="performance"><div class="method-panel"><h3>How performance is calculated</h3><p>Recorded trade PnL = the live journal's PnL field; net costs depend on how Jerry logged the trade. Profit factor = sum of positive recorded PnL / absolute sum of negative recorded PnL. Mean trade return = average of recorded per-trade returns, not a portfolio annualized return.</p><p><strong>Not computed:</strong> Sharpe, Sortino, beta, annualized alpha, information ratio and portfolio drawdown need daily marked-to-market account capital, FX and cash balances; we intentionally do not infer them from trade win rate.</p></div><div class="card"><h2>Performance by ticker</h2><div class="note">The displayed dollar results are journal-recorded values. They are not broker-verified or capital-normalized portfolio returns.</div><div class="tablewrap" id="tickerTable"></div></div><div class="card"><h3>Daily-return metrics</h3><div class="empty">Sharpe, Sortino, beta, annualized alpha, and max drawdown from daily account NAV are blocked until position marks for all open tickers, capital allocation and broker/FX data are available. Trade-level estimates are deliberately not substituted.</div></div></section>
<section class="panel" id="monte"><div class="method-panel"><h3>Exact experiment protocol</h3><p>Five-minute baseline: for each eligible long live trade, randomly sample an eligible five-minute entry-bar OPEN within ±N trading sessions and a random five-minute exit-bar CLOSE after the same trading-session holding duration. MPO reference is the journal-recorded return and PnL; neither side receives extra modeled costs, following Claude’s B11 configuration. Legacy mode instead models first-session OPEN and last-session CLOSE with symmetric costs. Both modes have selection and fill limitations.</p><p>Sum matched-trade dollar PnL across covered tickers for each run. Percentile = 100 × (runs with random PnL strictly below reference MPO PnL) / total runs. One-sided upper-tail estimate uses (exceedances+1)/(runs+1). We do not reproduce intraday fill signals, MPO exits, or exact broker accounting. A 100% observed percentile means no random run exceeded MPO <em>in this sample</em>.</p><div id="mcProtocol"></div></div><div class="card"><h2>Matched-entry Monte Carlo</h2><div id="mcMain"></div></div><div class="card"><h3>Interpretation</h3><p>The selected method uses the original trade holding length, matched ticker, and randomized entries in nearby sessions. In Claude mode it draws actual five-minute entry/exit bars and uses recorded journal reference PnL; in legacy mode it uses modeled session opening/closing prices. Results cover only tickers with eligible historical candles. The original journal lacks intraday execution timestamps and Claude’s original selected-trade files, so all Monte Carlo results remain provisional and do not validate execution parity.</p><p class="note">The 95th random percentile is a distribution threshold, not a statistical confidence interval for alpha. The combined percentile is for the covered ticker subset, not the full 222-ticker live book.</p></div></section>
<section class="panel" id="vix"><div class="method-panel"><h3>VIX method and limits</h3><p>For each trade, join the most recent VIX daily close strictly <em>before</em> its entry date. Classify high/low using VIX 20 and rising/falling using five-session change. Within each group, report count, mean recorded trade return, recorded PnL and profit factor. The regression describes association between trade return and VIX change <em>during</em its holding period, which is not available at entry; it is not a forecasting model.</p><p><strong>Interpretation:</strong> strongest/weakest labels describe observed means (minimum 30 trades for ranking), not a proven trading rule. Results can change with ticker, account or date filters.</p></div><div class="card"><h2>VIX and MPO: executive view</h2><p class="note">Trade outcomes grouped by the VIX information known <strong>before</strong> each entry. These are observational associations, not confirmed predictive signals.</p><div class="grid" id="vixMetrics"></div><div class="vix-lead" id="vixTakeaway"></div><div class="vix-meta" id="vixNotes"></div></div><div class="twocol"><div class="card"><h3>Where were trades concentrated?</h3><div id="vixMix"></div><p class="note">Share of matched closed trades per VIX regime.</p></div><div class="card"><h3>Reading these results</h3><p><b>Average return</b> describes the typical recorded trade in that regime, not a daily portfolio return.</p><p><b>Profit factor</b> is total winning trade dollars divided by losing trade dollars; above 1.0 means more winning than losing dollars in this sample.</p><p><b>Evidence strength:</b> A high return in a small group can be noise. We show trade counts and separate pre-August versus out-of-sample records using the filters above.</p></div></div><div class="card"><h2>How the four VIX regimes compare</h2><p class="note">VIX level below 20 versus 20 or above, combined with its preceding five-session change. Green returns are positive, red are negative.</p><canvas id="vixChart" width="900" height="280"></canvas><div class="tablewrap" id="vixTable"></div></div><div class="card"><h3>Did VIX move while trades were open? (B3)</h3><div id="vixRegression"></div><p class="note">Changes during the holding period are known only afterward. This relationship helps explain PnL but is not itself a tradable entry-time signal.</p></div></section>
<section class="panel" id="validation"><div class="card"><h3>Journal population audit</h3><p>Review every Excel ticker row, why the parser accepted or excluded it, and which trades have matching historical market sessions. The audit also distinguishes Jerry's reference numbers from this workbook's actual contents.</p><p><a href="journal_audit.html">Open the row-by-row audit</a> · <a href="journal_row_audit.csv">Download all row classifications</a></p></div><div class="method-panel"><h3>How reconciliation is judged</h3><p>Jerry's v2 baseline figures are independent reference targets. Each reproduced number must use the same population, price source, fill convention, return definition and costs before it can be called matched. Missing or inconsistent sources are marked partial, blocked or not comparable; differences are findings, not numbers to overwrite.</p></div><div class="card"><h3>Monte Carlo vs Jerry's B11 reference</h3><p class="note">The following reports values even when methods differ; percentile closeness alone is NOT validation.</p><div id="reconMC"></div></div><div class="card"><h2>Baseline B1–B16 reconciliation</h2><div class="tablewrap" id="baselineTable"></div></div><div class="card"><h2>Journal quality and source coverage</h2><div id="fullQuality"></div></div></section>
<section class="panel" id="methods"><div class="method-panel"><h3>Metric glossary / definitions</h3><p><b>MC percentile:</b> fraction of simulated alternative portfolios with PnL below reference MPO. <b>Empirical upper-tail p:</b> (random runs ≥ reference MPO + 1) / (N + 1); conditional on this simulation design. <b>Profit factor:</b> total profits / magnitude of total losses. <b>Net PnL:</b> sum of trade dollars after whatever costs the chosen input explicitly reflects. <b>VIX regime:</b> previous VIX close and trailing five-session change. <b>Out-of-sample:</b> journal entries dated August 1, 2026 or later; calling that period a validation set does not itself resolve ticker selection bias. <b>Drawdown:</b> greatest peak-to-trough loss of a daily equity curve, not inferable from closed trades alone.</p><p>Where a page shows <em>Not established</em>, it means the evidence needed for that metric was not available or the source/test assumptions are insufficient to make that statistical claim.</p><div id="runConfig"></div><h3>Detailed metric reference</h3>
<details class="explain"><summary>Reliability, empirical significance and simulation resolution</summary><p><b>Observed MC percentile</b> = 100 × number of random outcomes strictly less than reference / N. <b>Monte Carlo tail p</b> = (number of random outcomes at least as large as reference + 1)/(N+1). Both depend on the random-entry null model; neither is the probability the strategy has a real edge. Running more seeds reduces numerical sampling noise but does not correct biases in fills, sample selection or exit assumptions.</p><p><b>Out-of-sample</b> here means trades whose entry dates are on/after August 1, 2026; whether the ticker and strategy were selected independently is a separate question. <b>Multiple testing:</b> 18 tickers examined can yield apparent winners by chance. Correct for selection before claiming individual ticker significance.</p></details>
<details class="explain"><summary>Dollar PnL, model-to-journal gap, profit factor and capital</summary><p><b>Recorded PnL:</b> sum of journal dollars, potentially reflecting its own cost convention. <b>Modeled PnL:</b> shares × (modeled exit − modeled entry) − explicit commission, with price adjustments for modeled slippage. <b>Model–journal gap:</b> modeled minus journal PnL for matched trades. <b>Profit factor:</b> gross winning-trade dollars / absolute gross losing-trade dollars; it is not annualized and does not adjust for capital at risk. Total dollar PnL across tickers is meaningful only if positions and currency conversions are consistently accounted for.</p></details>
<details class="explain"><summary>Sharpe, Sortino, beta, alpha and maximum drawdown</summary><p><b>Sharpe:</b> annualized mean daily excess return / daily excess-return standard deviation × √252. <b>Sortino:</b> annualized mean excess return divided by downside deviation, × √252. <b>Beta:</b> slope of strategy excess daily returns on market excess returns. <b>Alpha:</b> regression intercept ×252 for annualized alpha. <b>Maximum drawdown:</b> worst percentage decline from a previous peak in marked-to-market account equity. These metrics are NOT derived from isolated closed-trade outcomes; they require an accurately reconstructed daily account value and capital base.</p></details>
<details class="explain"><summary>Buy-and-hold and exposure-matched benchmarks</summary><p><b>Buy-and-hold:</b> buy the same ticker at the defined start and keep it through the period, including distributions/dividends and comparable costs. <b>Exposure-matched:</b> combine the stock's return at the strategy's average capital exposure with cash/T-bill returns for the remainder. Compare both on the same currency, date range, capital amount and daily timeline. These benchmarks are not yet computed in the supplied V1 data.</p></details>
<details class="explain"><summary>VIX and look-ahead rules</summary><p><b>Prior-close VIX:</b> most recent completed VIX daily close strictly before entry. <b>Five-day VIX direction:</b> trailing change ending on that prior close. <b>VIX during holding:</b> a descriptive outcome/association, NOT an entry-time predictor because it uses future information. A correlation or high regime profit factor does not alone establish a statistically significant trading filter.</p></details></div><div class="card"><h2>Method and reproducibility</h2><p>Source: ECP Live Trades, main Trading Strategy worksheet. Closed, dated records only. Lines outside the primary year-coded table are excluded and separately counted. Journal PnL is taken as recorded, not assumed to be broker reconciled.</p><p>VIX at entry uses the most recent VIX close strictly <strong>before</strong> the trade's entry date. Five-session change uses that day's last five VIX observations. The B3 descriptive regression uses VIX log change from prior entry close to the exit-date close.</p><p>Randomization requires actual ticker five-minute candles and uses a fixed seed, ticker and original holding sessions. The five-minute Claude-style mode uses intraday randomly sampled bar opens/closes and journal baseline without extra costs. The optional legacy mode uses modeled first-session-open/last-session-close and symmetric costs. This is a provisional benchmark, not the final parity-verified methodology.</p><p>All values are exported alongside this HTML in CSV and JSON. The legacy Python Monte Carlo script is included unchanged for backward compatibility.</p></div></section>
<footer class="note">Generated locally · ECP research V1 · Not a recommendation to trade or invest.</footer></main>
<script>const D=__PAYLOAD__;
const money=(n)=>n===null||n===undefined?'—':new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0}).format(n);
const fmt=(v,d=2)=>v===null||v===undefined||!Number.isFinite(Number(v))?'—':Number(v).toFixed(d);
const el=id=>document.getElementById(id);const tr=(heads,rows)=>'<table><thead><tr>'+heads.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(cell=>'<td>'+cell+'</td>').join('')+'</tr>').join('')+'</tbody></table>';
for(const x of D.tickers)el('ticker').insertAdjacentHTML('beforeend','<option value="'+x.ticker+'">'+x.ticker+'</option>');
function metric(k,v,detail){return '<div class="card metric"><div class="caption">'+k+'</div><div class="num">'+v+'</div><div class="small">'+detail+'</div></div>'}
function current(){let ticker=el('ticker').value,scope=el('scope').value;if(ticker==='ALL'&&scope==='all')return D.summary;const list=D.by_period.filter(x=>(ticker==='ALL'||ticker===x.ticker)&&(scope==='all'||scope===x.period));if(!list.length)return null;let N=list.reduce((a,x)=>a+x.trades,0),pnl=list.reduce((a,x)=>a+x.pnl,0),grossProfit=list.reduce((a,x)=>a+x.gross_profit,0),grossLoss=list.reduce((a,x)=>a+x.gross_loss,0),wins=list.reduce((a,x)=>a+x.wins,0),rSum=list.reduce((a,x)=>a+x.return_sum,0);return{closed_trades:N,total_pnl_usd_as_recorded:pnl,profit_factor:grossLoss>0?grossProfit/grossLoss:null,win_rate_pct:N?wins/N*100:null,mean_trade_return_pct:N?rSum/N*100:null,tickers:new Set(list.map(x=>x.ticker)).size}}
function render(){let s=current();if(!s){el('metrics').innerHTML='<div class="empty">No trades in this selection</div>';el('benchmarkScorecard').innerHTML='';return}
let sel=el('ticker').value,scope=el('scope').value,allmc=D.mc||{},overviewM=sel==='ALL'?((allmc.scopes||{})[scope]):(allmc.by_ticker||[]).find(x=>x.ticker===sel&&x.period===scope);
let eligible=overviewM?Number(overviewM.eligible_trades):0,coveragePct=s.closed_trades?100*eligible/s.closed_trades:0;
let evidence= overviewM ? (Number(overviewM.random_runs_at_or_above_reference)===0?'0 runs matched/exceeded MPO':overviewM.random_runs_at_or_above_reference+' / '+overviewM.simulations+' runs matched/exceeded MPO'):'No eligible random-entry test';
let oos=sel==='ALL'?(allmc.scopes||{}).post:(allmc.by_ticker||[]).find(x=>x.ticker===sel&&x.period==='post');
let oosNote=oos?('Observed post-Aug percentile '+fmt(oos.reference_pnl_percentile,2)+'% on '+oos.eligible_trades+' trades'):'No eligible post-Aug sample';
let reliability='Research incomplete';
let oosEnough=oos&&Number(oos.eligible_trades)>=300;
let evidenceText='Provisional: '+evidence+'. ';if(!oosEnough)evidenceText+='Post-Aug sample has fewer than 300 matched trades (Jerry Paper 1 threshold) or is unavailable. ';evidenceText+='Modeled/broker fills and daily return benchmark remain unreconciled.';
el('metrics').innerHTML=metric('Random-entry rank',overviewM?fmt(overviewM.reference_pnl_percentile,2)+'%':'No price match',overviewM?evidence:'Random benchmark requires candles')+metric('Out-of-sample rank',oos?fmt(oos.reference_pnl_percentile,2)+'%':'No recent sample',oosNote)+metric('Tested journal share',fmt(coveragePct,1)+'%',eligible+' of '+s.closed_trades+' closed trades')+metric('Observed journal PnL',money(s.total_pnl_usd_as_recorded),'Closed-trade PnL; not daily NAV');
el('benchmarkScorecard').innerHTML=metric('MPO versus random',overviewM?fmt(overviewM.reference_pnl_percentile,2)+'th percentile':'No matched data',overviewM?'Tail p '+fmt(overviewM.monte_carlo_upper_tail_p,4)+' · '+overviewM.simulations+' runs':'Requires ticker market data')+metric('Random benchmark median',overviewM?money(overviewM.random_pnl_median):'No matched data','Sum of simulated PnL on covered tickers')+metric('Random benchmark 95th',overviewM?money(overviewM.random_pnl_p95):'No matched data','Threshold that 95% of simulated outcomes fall below')+metric('Buy-and-hold comparison','Pending daily accounting','Requires capital, dividends, FX and position exposure');
el('benchmarkExplanation').innerHTML='<details class="explain" open><summary>What does this scorecard actually tell us?</summary><p><b>Random-entry percentile:</b> a ranking against '+(overviewM?overviewM.simulations:'the')+' simulated alternatives, not probability that MPO is reliable. Higher ranks indicate the reference PnL was unusual under the simulated entry assumptions, not a guaranteed future return.</p><p><b>Empirical tail p-value:</b> (random runs with PnL ≥ MPO + 1)/(simulations + 1); conditional on this experiment. A 100% percentile has finite resolution and must not be described as certainty.</p><p><b>Out-of-sample:</b> entries since August 2026; only a separate sample, not automatically untouched by strategy or ticker selection.</p><p><b>Buy-and-hold:</b> <i>unavailable</i> until dividend-inclusive benchmark prices, capital exposure, daily equity and currency assumptions are reconciled. We do not treat random-entry returns as a substitute for buy-and-hold.</p><p><b>Reliability verdict:</b> '+evidenceText+'</p></details>';
el('edgeMessage').innerHTML='<p><b>'+reliability+'.</b></p><p>'+evidenceText+'</p><p><b>Jerry Paper 1 target:</b> ≥90th percentile on post-August dollar PnL with ≥300 matched trades and execution/data parity. This scorecard does not claim the target is met solely from a high percentile.</p>';
let activeRegimes=D.regime_by_scope.filter(x=>(el('ticker').value==='ALL'||x.ticker===el('ticker').value)&&(x.period===el('scope').value));let regimes=activeRegimes.length?activeRegimes.map(x=>({regime:x.regime,trades:x.trades,average_return_pct:x.average_return_pct,profit_factor:x.profit_factor,pnl:x.pnl})):[];
let visible=D.tickers.filter(x=>el('ticker').value==='ALL'||x.ticker===el('ticker').value);el('tickerTable').innerHTML=tr(['Ticker','Trades','Recorded PnL','Profit factor','Avg trade %'],visible.map(x=>[x.ticker,x.closed_trades,money(x.total_pnl_usd_as_recorded),fmt(x.profit_factor),fmt(x.mean_trade_return_pct,3)+'%']));
let q=D.quality;el('qualitySummary').innerHTML='<p><b>'+q.journal.main_closed_trades.toLocaleString()+'</b> dated closed trades · <b>'+q.journal.main_open_positions+'</b> open positions.</p><p>MC historical-price tickers: '+((D.mc&&D.mc.simulated_tickers)||0)+' · VIX: '+q.vix_rows.toLocaleString()+' days.</p><p class="note">Jerry baseline references 2,824 trades; source differences require reconciliation.</p>';
el('overviewRegimes').innerHTML=tr(['Regime','Trades','Avg return','Profit factor'],regimes.map(x=>[x.regime,x.trades,fmt(x.average_return_pct)+'%',fmt(x.profit_factor)]));
const validRegimes=regimes.filter(x=>x.regime!=='Missing'),counted=validRegimes.reduce((n,x)=>n+x.trades,0),matched=regimes.reduce((n,x)=>n+x.trades,0),minN=30,qualified=validRegimes.filter(x=>x.trades>=minN&&Number.isFinite(Number(x.average_return_pct)));const sorted=qualified.slice().sort((a,b)=>b.average_return_pct-a.average_return_pct);const best=sorted.length?sorted[0]:null,worst=sorted.length?sorted[sorted.length-1]:null;const delta=best&&worst&&best.regime!==worst.regime?best.average_return_pct-worst.average_return_pct:null;let vixMetric=(title,value,desc)=>metric(title,value,desc);el('vixMetrics').innerHTML=vixMetric('VIX-classified trades',counted.toLocaleString(),matched===counted?'No unclassified trades':(matched-counted)+' without full regime')+vixMetric('Strongest regime',best?best.regime:'Insufficient sample',best?fmt(best.average_return_pct,2)+'% avg return · '+best.trades+' trades':'Minimum 30 trades required')+vixMetric('Weakest regime',worst?worst.regime:'Insufficient sample',worst?fmt(worst.average_return_pct,2)+'% avg return · '+worst.trades+' trades':'Minimum 30 trades required')+vixMetric('Return spread',delta===null?'—':fmt(delta,2)+' pp','Difference between strongest and weakest mean trade returns');let headline=best&&worst?(best.regime===worst.regime?'Only one regime has at least 30 trades in this selection.':'In this selection, '+best.regime+' has the highest observed mean trade return ('+fmt(best.average_return_pct)+'%), while '+worst.regime+' has the lowest ('+fmt(worst.average_return_pct)+'%).'):'There are too few trades to rank the VIX regimes reliably.';el('vixTakeaway').innerHTML='<b>Key observation</b><p>'+headline+'</p><p class="note">This ranking is descriptive; it does not establish that VIX predicts MPO performance. Check out-of-sample results before proposing filters.</p>';el('vixNotes').innerHTML='<span>VIX known at prior close</span><span>5-session trend</span><span>At least 30 trades to rank</span><span>No significance claim</span>';el('vixMix').innerHTML=counted?validRegimes.map(x=>'<div class="vix-regime-row"><span>'+x.regime+'</span><div class="vix-track"><div class="vix-fill" style="width:'+Math.min(100,100*x.trades/counted).toFixed(2)+'%"></div></div><span class="vix-pill">'+fmt(100*x.trades/counted,1)+'% ('+x.trades+')</span></div>').join(''):'<div class="empty">No VIX-classified trades in this selection.</div>';el('vixTable').innerHTML=tr(['Prior-close regime','Trades','Sample %','Avg trade return','Profit factor','Recorded PnL'],regimes.map(x=>[x.regime,x.trades,counted&&x.regime!=='Missing'?fmt(100*x.trades/counted,1)+'%':'—',fmt(x.average_return_pct)+'%',fmt(x.profit_factor),money(x.pnl)]));
let selection=el('ticker').value,period=el('scope').value,mcData=D.mc||{},individual=(mcData.by_ticker||[]).find(x=>x.ticker===selection&&x.period===period),m=selection==='ALL'?(mcData.scopes||{})[period]:individual;
let scopeLabel=selection==='ALL'?'Combined covered tickers':selection;
let mcList=(mcData.by_ticker||[]).filter(x=>x.period===period).sort((a,b)=>b.eligible_trades-a.eligible_trades);
let coverage=(mcData.coverage||[]),eligibleCoverage=coverage.filter(x=>x.status==='simulated');
let mcHtml=m?('<div class="grid">'+metric(scopeLabel+' MC percentile (observed)',fmt(m.reference_pnl_percentile,2)+'%','Observed rank; '+m.random_runs_at_or_above_reference+' / '+m.simulations+' runs ≥ MPO; not confidence')+metric('Eligible reference trades',m.eligible_trades.toLocaleString(),(m.covered_tickers||1)+' ticker(s) in this comparison')+metric('Reference MPO PnL',money(m.reference_eligible_pnl),'Recorded journal baseline in five-minute mode; modeled fills in legacy mode' )+metric('Random median PnL',money(m.random_pnl_median),'Matched-date random entries')+'</div><div class="twocol"><div class="card"><b>Random PnL: 5th–95th percentile</b><p>'+money(m.random_pnl_p05)+' to '+money(m.random_pnl_p95)+'</p></div><div class="card"><b>Evidence status</b><p class="warn">Provisional · execution and costs not reconciled</p></div></div><p class="note"><b>Journal PnL:</b> '+money(m.journal_reference_pnl)+' · <b>Legacy session model/journal gap:</b> '+money(m.reference_model_minus_journal_pnl)+' · <b>Random runs at/above MPO:</b> '+m.random_runs_at_or_above_reference+' / '+m.simulations+'</p><p class="note">'+m.warning+'</p>'):'<div class="empty">No eligible simulations for this ticker and period. Check candle coverage below.</div>';
if(selection==='ALL')mcHtml+='<div class="card"><h3>Individual tickers · '+period+'</h3><div class="tablewrap">'+tr(['Ticker','Trades','ECP percentile','Reference MPO PnL','Random median'],mcList.filter(x=>x.eligible_trades>0).map(x=>[x.ticker,x.eligible_trades,fmt(x.reference_pnl_percentile,2)+'%',money(x.reference_eligible_pnl),money(x.random_pnl_median)]))+'</div></div>';
mcHtml+='<div class="card"><h3>Historical-price coverage</h3><p class="note">'+eligibleCoverage.length+' simulated ticker(s) of '+coverage.length+' journal ticker(s). Combined results are not full-book results.</p><div class="tablewrap">'+tr(['Ticker','Journal trades','Matched trades','Status'],coverage.filter(x=>selection==='ALL'?x.status!=='missing_price_csv':x.ticker===selection).map(x=>[x.ticker,x.journal_closed_trades,x.eligible_trades,x.status]))+'</div></div>';
el('mcMain').innerHTML=mcHtml;
el('vixRegression').innerHTML=D.b3?'<p>OLS slope: <b>'+fmt(D.b3.slope,3)+'</b> · intercept: <b>'+fmt(D.b3.intercept_pct,3)+'%</b> · R²: <b>'+fmt(D.b3.r2,3)+'</b> · N='+D.b3.count+'</p><p class="note">'+D.b3.note+'</p>':'Not available';
let cfg=D.configuration||{};
el('mcProtocol').innerHTML='<p class="tab-method"><b>Configuration:</b> '+(cfg.simulations||'—')+' runs, method '+(cfg.mc_method||'—')+', seed '+(cfg.seed??'—')+', entry window ±'+(cfg.window_days??2)+' sessions, slippage '+(cfg.slippage_bps_per_side??'—')+' bps/side, commission $'+(cfg.commission_per_order??'—')+'/order. <b>Selected period:</b> '+period+'.</p>'+(m?'<details class="explain"><summary>What does this percentile mean?</summary><p>Modeled MPO '+money(m.reference_eligible_pnl)+' versus median random '+money(m.random_pnl_median)+'. '+m.random_runs_at_or_above_reference+' of '+m.simulations+' random runs matched or exceeded MPO. Estimated one-sided upper-tail p = '+fmt(m.monte_carlo_upper_tail_p,4)+' (conditional on these assumptions); this is not the probability MPO is real or profitable in the future.</p><p><b>Reconciliation:</b> journal '+money(m.journal_reference_pnl)+'; model minus journal '+money(m.reference_model_minus_journal_pnl)+'.</p></details>':'<p>No matching Monte Carlo data for this selection.</p>');
el('runConfig').innerHTML='<p><b>Run settings:</b> simulations '+(cfg.simulations||'—')+', seed '+(cfg.seed??'—')+', entry window ±'+(cfg.window_days??2)+' sessions, slip '+(cfg.slippage_bps_per_side??'—')+' bps/side, commission $'+(cfg.commission_per_order??'—')+' per order.</p><p><b>Inputs:</b> ECP Live Trades workbook, IBKR five-minute candles from the given price directory, daily VIX CSV. Price files are selected by ticker with dated-file precedence and optional manifest verification.</p>';
let recon=(D.reconciliation||[]).filter(x=>x.period===period||(period==='pre'&&x.period==='all'));
if(period==='pre')recon=[];
el('reconMC').innerHTML=recon.length?tr(['Window','Period','Jerry %','Ours %','Delta (pp)','Our / Jerry trades','Status'],recon.map(x=>['±'+x.window_days+' sessions',x.period,fmt(x.jerry_pct)+'%',fmt(x.ours_pct)+'%',fmt(x.delta_pp),x.our_trades+' / '+x.jerry_trades,'<span class="label-p">'+x.status+'</span>']))+'<details class="explain"><summary>Why not yet matched?</summary>'+recon.map(x=>'<p><b>±'+x.window_days+', '+x.period+':</b> '+x.reason+'</p>').join('')+'</details>':'<p class="note">Jerry did not specify a separate pre-August baseline reference for this table. Choose All or Post to compare.</p>';
el('baselineTable').innerHTML=tr(['Test','Research question','Status','Notes'],D.baselines.map(x=>[x.id,x.label,'<span class="status '+x.status+'">'+x.status+'</span>',x.note]));
el('fullQuality').innerHTML=tr(['Measure','Value'],[['Parsed main closed records',q.journal.main_closed_trades],['Main open records (excluded)',q.journal.main_open_positions],['Extra outside-main rows (excluded)',q.journal.extra_rows_outside_main_table],['Malformed main rows',q.journal.invalid_main_rows],['Prior-close VIX matches',q.vix_matched],['VIX missing',q.vix_missing],['Jerry baseline trade count',2824],['Difference vs baseline',q.journal.main_closed_trades-2824]]);draw();}
function draw(){let c=el('vixChart');if(!c)return;let ctx=c.getContext('2d');let w=c.width,h=c.height;ctx.clearRect(0,0,w,h);let vals=D.regime_by_scope.filter(x=>(el('ticker').value==='ALL'||x.ticker===el('ticker').value)&&(x.period===el('scope').value)).filter(x=>x.regime!=='Missing').map(x=>({label:x.regime,val:x.average_return_pct}));if(!vals.length)return;let min=Math.min(-0.4,...vals.map(v=>v.val)),max=Math.max(.5,...vals.map(v=>v.val));let y=v=>22+(max-v)/(max-min)*(h-75);ctx.strokeStyle='#aab6c5';ctx.beginPath();ctx.moveTo(35,y(0));ctx.lineTo(w-20,y(0));ctx.stroke();let step=(w-75)/vals.length;ctx.font='13px system-ui';vals.forEach((v,i)=>{let x=50+i*step,bottom=y(0),top=y(v.val);ctx.fillStyle=v.val>=0?'#1d8f73':'#bb5262';ctx.fillRect(x,Math.min(bottom,top),step*.55,Math.abs(bottom-top));ctx.fillStyle='#26374a';ctx.fillText(v.val.toFixed(2)+'%',x,Math.min(bottom,top)-8);ctx.fillText(v.label.replace(' · ',' / '),x,h-17)})}
el('tabs').addEventListener('click',e=>{let b=e.target.closest('button');if(!b)return;document.querySelectorAll('.tabs button').forEach(x=>x.classList.toggle('active',x===b));document.querySelectorAll('.panel').forEach(x=>x.classList.toggle('active',x.id===b.dataset.tab));if(b.dataset.tab==='vix')draw()});el('scope').addEventListener('change',render);el('ticker').addEventListener('change',render);render();</script></body></html>'''.replace('__PAYLOAD__',payload.replace('</','<\\/'))

def main():
    a=argparse.ArgumentParser(description='ECP live-journal research: all covered tickers or one selected ticker')
    a.add_argument('--journal',required=True);a.add_argument('--vix',required=True)
    a.add_argument('--prices-dir',default='data/prices');a.add_argument('--ticker',default='all')
    a.add_argument('--simulations',type=int,default=2000);a.add_argument('--seed',type=int,default=11)
    a.add_argument('--out',default='results');a.add_argument('--slippage-bps',type=float,default=5.0)
    a.add_argument('--commission-per-order',type=float,default=2.0)
    a.add_argument('--mc-method',choices=['claude_baseline','legacy_session'],default='claude_baseline',help='Five-minute Claude-style baseline or previous session-open/close comparison')
    a.add_argument('--window-days',type=int,default=2,choices=[2,5,10,20],help='Matched-entry window in trading sessions')
    a.add_argument('--ladder',action='store_true',help='Also run +/- 5, 10, 20-day comparison windows')
    o=a.parse_args()
    if o.simulations<1:raise ValueError('simulations must be positive')
    out=Path(o.out);out.mkdir(parents=True,exist_ok=True)
    trades,jquality=load_journal(Path(o.journal));vix=load_vix(Path(o.vix));t=vix_tags(trades,vix)
    overall=stats(t);regimes=regime_summary(t)
    ticker_rows=[dict(ticker=s,**stats(g)) for s,g in t.groupby('ticker')]
    ticker_rows=sorted(ticker_rows,key=lambda x:x['closed_trades'],reverse=True)
    b3=calculate_b3(t)
    mc,mc_exports=run_multi_ticker_mc(t,o.prices_dir,o.simulations,o.seed,o.slippage_bps,o.commission_per_order,o.ticker.upper(),o.window_days,o.mc_method)
    ladder_results={o.window_days:mc}
    if o.ladder:
        for w in (2,5,10,20):
            if w==o.window_days:continue
            extra,_=run_multi_ticker_mc(t,o.prices_dir,o.simulations,o.seed,o.slippage_bps,o.commission_per_order,o.ticker.upper(),w,o.mc_method)
            ladder_results[w]=extra
    mc_reconciliation=build_reconciliation(mc,o.window_days,ladder_results)
    pd.DataFrame(mc_reconciliation).to_csv(out/'mc_reconciliation.csv',index=False)
    for period,df in mc_exports.items():df.to_csv(out/('monte_carlo_runs.csv' if period=='all' else f'monte_carlo_runs_{period}.csv'),index=False)
    pd.DataFrame(mc['by_ticker']).to_csv(out/'monte_carlo_by_ticker.csv',index=False)
    pd.DataFrame(mc['coverage']).to_csv(out/'market_data_coverage.csv',index=False)
    pd.DataFrame(mc['scopes'].values()).to_csv(out/'monte_carlo_by_scope.csv',index=False)
    quality={'journal':jquality,'vix_rows':len(vix),'vix_matched':int(t.vix_prior.notna().sum()),'vix_missing':int(t.vix_prior.isna().sum()),'market':{'simulated_tickers':mc['simulated_tickers'],'available_files':mc['available_files']}}
    pre=t[t.entry<pd.Timestamp('2026-08-01')];post=t[t.entry>=pd.Timestamp('2026-08-01')]
    for period,g in [('all',t),('pre',pre),('post',post)]:g.to_csv(out/f'journal_trades_{period}.csv',index=False)
    by_period=[]
    for period,g in [('all',t),('pre',pre),('post',post)]:
        for symbol,z in g.groupby('ticker'):
            p=z.pnl.to_numpy();by_period.append({'ticker':symbol,'period':period,'trades':len(z),'pnl':float(p.sum()),'gross_profit':float(p[p>0].sum()),'gross_loss':float(-p[p<0].sum()),'wins':int((p>0).sum()),'return_sum':float(z.ret.sum())})
    scope_regimes=[]
    for period,group in [('all',t),('pre',pre),('post',post)]:
        for ticker,subset in [('ALL',group)]+[(ticker,g) for ticker,g in group.groupby('ticker')]:
            for row in regime_summary(subset):scope_regimes.append(dict(ticker=ticker,period=period,**row))
    baselines=[]
    for code,label in BASELINES.items():
        if code=='B1':status='partial';note='Journal statistics available; count differs from Jerry’s 2,824, date-clustered inference pending.'
        elif code=='B3':status='partial' if b3 else 'blocked';note='Descriptive VIX regression; final broker reconciliation/inference pending.'
        elif code=='B10':status='partial';note='Equal-dollar journal comparison possible; daily risk-adjusted metrics need fuller data.'
        elif code=='B13':status='partial';note='Previous-close VIX regimes calculated; exact method reconciliation pending.'
        elif code in ('B5','B6','B11') and mc['simulated_tickers']:status='partial';note=f"Matched entries on {mc['simulated_tickers']} covered tickers; check against Jerry’s 18-ticker sample and actual fills."
        else:status='blocked';note='Needs additional price, broker, account, execution or strategy-specific data.'
        baselines.append({'id':code,'label':label,'status':status,'note':note})
    summary={'generated_at_utc':datetime.now(timezone.utc).isoformat(),'source':'ECP live journal','overall':overall,'regimes':regimes,'b3':b3,'mc':mc,'quality':quality,'baseline_status':baselines,'mc_reconciliation':mc_reconciliation,'configuration':{'simulations':o.simulations,'seed':o.seed,'ticker':o.ticker,'slippage_bps_per_side':o.slippage_bps,'commission_per_order':o.commission_per_order,'window_days':o.window_days,'ladder':o.ladder,'mc_method':o.mc_method},'sha256':{str(p):hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in [o.journal,o.vix]}}
    (out/'summary.json').write_text(safe_json(summary),encoding='utf-8')
    pd.DataFrame(ticker_rows).to_csv(out/'performance_by_ticker.csv',index=False)
    pd.DataFrame(regimes).to_csv(out/'vix_regime_analysis.csv',index=False)
    pd.DataFrame(baselines).to_csv(out/'baseline_reconciliation.csv',index=False)
    audit_summary=write_audit(o.journal,out,o.prices_dir)
    (out/'research_report.html').write_text(build_html(overall,regimes,ticker_rows,mc,quality,b3,baselines,by_period,scope_regimes,mc_reconciliation,summary['configuration']),encoding='utf-8')
    top=mc['scopes'].get('all')
    print(json.dumps({'report':str(out/'research_report.html'),'trades':overall['closed_trades'],'journal_tickers':overall['tickers'],'vix_matched':quality['vix_matched'],'audit':{'ticker_rows':audit_summary['total_ticker_rows'],'closed':audit_summary['current_parser_closed'],'excluded':audit_summary['total_ticker_rows']-audit_summary['current_parser_closed'],'claude_reference_match':'NOT VERIFIED'},'mc':{'method':o.mc_method,'tickers':mc['simulated_tickers'],'eligible':top['eligible_trades'] if top else 0,'percentile':top['reference_pnl_percentile'] if top else None,'pre_percentile':mc['scopes'].get('pre',{}).get('reference_pnl_percentile'),'post_percentile':mc['scopes'].get('post',{}).get('reference_pnl_percentile')}},indent=2))
if __name__=='__main__':main()
