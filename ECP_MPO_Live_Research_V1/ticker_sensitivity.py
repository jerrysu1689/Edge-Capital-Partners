"""Ticker concentration, solo and leave-one-ticker-out scenario diagnostics.

Not broker NAV. Leave-one-out portfolios use the surviving names and may have a
slightly different date range; comparisons flag this. The per-name passive buy
and hold covers only the name's own observed matched-trade period.
"""
from __future__ import annotations
import argparse, html, json
from pathlib import Path
import numpy as np
import pandas as pd
from edge_validation import build_market, eligible_trades, run_scope, resolve_index


def safe_num(x):
    try:
        f=float(x)
        return f if np.isfinite(f) else None
    except (TypeError,ValueError):
        return None


def flatten(ticker, kind, scope, result, full):
    row={'ticker':ticker,'scenario':kind,'period':scope,'status':result.get('status','blocked'),
         'eligible_trades':result.get('eligible_trades'), 'sessions':result.get('sessions'),
         'period_start':result.get('period_start'), 'period_end':result.get('period_end'),
         'same_dates_as_full':bool(result.get('period_start')==full.get('period_start') and result.get('period_end')==full.get('period_end'))}
    if result.get('status')!='calculated_research_scenario':
        row['reason']=result.get('reason');return row
    m=result['reference']['metrics'];comp=result['random_comparison']['total_return_pct'];bench=result['benchmarks']
    for k in ('total_return_pct','sharpe','sortino','max_drawdown_pct'):
        row['mpo_'+k]=m.get(k)
    row['journal_pnl_usd']=result['reference']['journal_recorded_pnl_usd']
    row['modeled_trade_pnl_usd']=result['reference']['modeled_trade_pnl_usd']
    row['random_median_return_pct']=comp.get('random_median')
    row['random_return_percentile_pct']=comp.get('percentile_pct')
    row['random_at_or_better']=comp.get('random_at_or_better')
    row['mean_gross_exposure_x']=result.get('mean_gross_exposure_x')
    for name,col in [('same_stock_equal_weight','full_passive'),('exposure_matched_equal_weight','matched_passive')]:
        z=bench.get(name,{})
        row[col+'_return_pct']=z.get('metrics',{}).get('total_return_pct') if z.get('status')=='calculated' else None
        row[col+'_sharpe']=z.get('metrics',{}).get('sharpe') if z.get('status')=='calculated' else None
        if row[col+'_return_pct'] is not None and m.get('total_return_pct') is not None:
            row['mpo_minus_'+col+'_pp']=round(m['total_return_pct']-row[col+'_return_pct'],3)
    if full.get('status')=='calculated_research_scenario':
        row['delta_mpo_return_vs_full_pp']=round(m['total_return_pct']-full['reference']['metrics']['total_return_pct'],3)
        row['delta_sharpe_vs_full']=round((m.get('sharpe') or 0)-(full['reference']['metrics'].get('sharpe') or 0),4) if m.get('sharpe') is not None and full['reference']['metrics'].get('sharpe') is not None else None
        if comp.get('percentile_pct') is not None:
            original=full['random_comparison']['total_return_pct'].get('percentile_pct')
            row['delta_random_percentile_vs_full_pp']=round(comp['percentile_pct']-original,3) if original is not None else None
    return row


def make_html(summary, solos, leave, journal, output):
    def fmt(x, suffix=''):
        if x is None or (isinstance(x,float) and not np.isfinite(x)):return '—'
        return f'{x:,.2f}{suffix}' if isinstance(x,(int,float,np.number)) else str(x)
    def render_table(rows, keys, labels):
        head=''.join('<th>'+html.escape(l)+'</th>' for l in labels)
        body=''.join('<tr>'+''.join('<td>'+html.escape(fmt(r.get(k),'%' if k.endswith('_pct') else ''))+'</td>' for k in keys)+'</tr>' for r in rows)
        return '<div class="scroll"><table><thead><tr>'+head+'</tr></thead><tbody>'+body+'</tbody></table></div>'
    journal_sorted=sorted(journal,key=lambda x:abs(x['recorded_pnl_usd']),reverse=True)
    top=summary.get('largest_abs_pnl_contribution_pct')
    blocks=[('<h2>Recorded PnL concentration (eligible matched population)</h2><p>Shows which tickers dominate the observed journal PnL. Absolute contribution uses sum of absolute ticker net PnL; it does not measure capital allocation or common market exposure.</p>',journal_sorted,['ticker','trades','recorded_pnl_usd','net_pnl_share_pct','abs_pnl_contribution_pct'],['Ticker','Trades','Recorded PnL $','% of net total','% of absolute ticker PnL'])]
    solo_sort=sorted(solos,key=lambda x:float(x.get('mpo_minus_full_passive_pp') or -1e12),reverse=True)
    blocks.append(('<h2>Individual ticker: MPO vs hold and random</h2><p>Each row is a separate fixed-capital scenario over that ticker’s own matched-trade dates. Do not add these returns together; dates, exposure, and cash interest differ by ticker.</p>',solo_sort,['ticker','eligible_trades','mpo_total_return_pct','full_passive_return_pct','mpo_minus_full_passive_pp','matched_passive_return_pct','mpo_sharpe','random_return_percentile_pct','random_at_or_better'],['Ticker','Trades','MPO return %','Buy-and-hold %','MPO − B&H pp','Exposure matched %','MPO Sharpe','Random rank %','Random ≥ MPO']))
    leave_sort=sorted(leave,key=lambda x:abs(x.get('delta_mpo_return_vs_full_pp') or 0),reverse=True)
    blocks.append(('<h2>Leave-one-ticker-out: who changes the conclusion?</h2><p>Rebuild the portfolio and Monte Carlo without each named ticker. A large improvement after removal is a warning that the ticker hurts the result. A large decline suggests it helps. Dates may shift; check <b>Same dates</b> before attributing the entire change to that ticker.</p>',leave_sort,['ticker','eligible_trades','same_dates_as_full','mpo_total_return_pct','delta_mpo_return_vs_full_pp','mpo_sharpe','delta_sharpe_vs_full','random_return_percentile_pct','delta_random_percentile_vs_full_pp','mpo_minus_full_passive_pp'],['Removed ticker','Remaining trades','Same dates','MPO return %','Change pp','Sharpe','Sharpe change','Random rank %','Rank change pp','MPO−B&H pp']))
    content=''.join('<section>'+title+render_table(rows,keys,labels)+'</section>' for title,rows,keys,labels in blocks)
    result=f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ECP / MPO Ticker Bias and Concentration</title><style>body{{margin:0;background:#f5f7fb;color:#182437;font:14px/1.55 system-ui,sans-serif}}header{{background:#142642;color:white;padding:22px max(20px,calc((100vw - 1240px)/2))}}main{{max-width:1240px;padding:22px;margin:auto}}section{{background:white;border:1px solid #e1e7ef;padding:20px;border-radius:10px;margin:16px 0}}h1{{margin:0}}h2{{font-size:19px}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;font-size:12px}}th,td{{text-align:right;padding:9px 11px;border-bottom:1px solid #e4e9f1;white-space:nowrap}}th:first-child,td:first-child{{text-align:left}}th{{background:#f5f7fb}}p{{color:#536276}}.warning{{padding:15px;background:#fff6e8;border-left:3px solid #bb7a16}}a{{color:#2355be}}</style></head><body><header><h1>Individual ticker and concentration audit</h1><div>V1.7 sensitivity supplement · Hypothetical capital · No broker NAV verification</div></header><main><p><a href="research_report.html">← Main research dashboard</a></p><section><h2>Key research facts</h2><p>{summary['covered_tickers']} ticker(s), {summary['eligible_trades']} eligible trades, {summary['simulations']} random draws per scenario. The largest name represents {fmt(top)}% of absolute ticker-net-PnL contribution.</p><div class="warning">Do not call a ticker a signal-driver solely because it dominates buy-and-hold: volatile appreciation, changing coverage dates, idle cash interest, and basket selection can drive differences. All single-name and leave-one-out comparisons are scenario studies. No full-book out-of-sample claim follows from these tests.</div></section>'''+content+'''<section><h2>Methods and limitations</h2><p><b>Single ticker:</b> rerun daily five-minute random scenarios and buy-and-hold using only that ticker’s eligible trades, holding original share counts and a common nominal research capital. <b>Leave one out:</b> rerun the full daily simulation excluding one ticker, preserving all other recorded positions and randomized five-minute fills. Same number of draws and configuration; random sequences change after removing a ticker, so rank deltas contain Monte Carlo noise. Full-window dates may shift. <b>Concentration:</b> uses recorded matched-trade journal PnL, not account NAV. Stocks and ETFs with common exposures are correlated, so ticker deletion does not eliminate sector or factor concentration. Includes synthetic cash income; prices can exclude dividends; execution time parity, account FX, and corporate actions remain unverified.</p><p>Output data: <code>ticker_single_name.csv</code>, <code>ticker_leave_one_out.csv</code>, <code>ticker_concentration.csv</code>, <code>ticker_bias_summary.json</code>.</p></section></main></body></html>'''
    output.write_text(result,encoding='utf-8')


def execute(trades, price_dir, out, simulations=2000, seed=11, window=2, capital=1e6,cash_rate=.042,slippage_bps=5.,commission=2., spy_file=None, qqq_file=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    market,failures,_=build_market(trades,price_dir)
    eligible,excluded=eligible_trades(trades,market,window)
    if not eligible:raise ValueError('No valid market-matched trades for ticker sensitivity')
    spy=resolve_index('SPY',price_dir,spy_file);qqq=resolve_index('QQQ',price_dir,qqq_file)
    def run(subset,sceneseed):
        try:return run_scope(subset,market,simulations,sceneseed,window,capital,cash_rate,slippage_bps,commission,spy,qqq)[0]
        except Exception as ex:return {'status':'blocked','reason':f'{type(ex).__name__}: {ex}'}
    full=run(eligible,seed)
    if full.get('status')!='calculated_research_scenario':raise ValueError(f'Cannot run full baseline: {full}')
    tickers=sorted(set(t['ticker'] for t in eligible));solos=[];leave=[];journal=[]
    for t in tickers:
        sub=[x for x in eligible if x['ticker']==t]
        other=[x for x in eligible if x['ticker']!=t]
        solos.append(flatten(t,'only','all',run(sub,seed),full))
        leave.append(flatten(t,'exclude','all',run(other,seed),full) if other else {'ticker':t,'scenario':'exclude','status':'blocked','reason':'No tickers remain'})
        pnl=sum(x['journal_pnl'] for x in sub)
        journal.append({'ticker':t,'trades':len(sub),'recorded_pnl_usd':round(pnl,2)})
    net=sum(j['recorded_pnl_usd'] for j in journal);gross_abs=sum(abs(j['recorded_pnl_usd']) for j in journal)
    for j in journal:
        j['net_pnl_share_pct']=round(100*j['recorded_pnl_usd']/net,2) if abs(net)>1e-10 else None
        j['abs_pnl_contribution_pct']=round(100*abs(j['recorded_pnl_usd'])/gross_abs,2) if gross_abs>0 else None
    summary={'covered_tickers':len(tickers),'eligible_trades':len(eligible),'simulations':simulations,'full_baseline':flatten('ALL','all','all',full,full),
             'largest_abs_pnl_contribution_pct':max((j['abs_pnl_contribution_pct'] or 0 for j in journal),default=0),
             'data_failure_count':len(failures),'excluded_count':len(excluded),
             'method':'individual ticker and leave-one-out scenario reruns; not broker NAV; scenarios can have different dates'}
    pd.DataFrame(solos).to_csv(out/'ticker_single_name.csv',index=False)
    pd.DataFrame(leave).to_csv(out/'ticker_leave_one_out.csv',index=False)
    pd.DataFrame(journal).to_csv(out/'ticker_concentration.csv',index=False)
    (out/'ticker_bias_summary.json').write_text(json.dumps(summary,indent=2,default=str),encoding='utf-8')
    make_html(summary,solos,leave,journal,out/'ticker_bias_report.html')
    return summary


def main():
    from research_v1 import load_journal
    p=argparse.ArgumentParser(description='MPO individual ticker and leave-one-out bias report')
    p.add_argument('--journal',required=True);p.add_argument('--prices-dir',default='data/prices');p.add_argument('--out',default='results')
    p.add_argument('--simulations',type=int,default=2000);p.add_argument('--seed',type=int,default=11);p.add_argument('--window-days',type=int,default=2)
    p.add_argument('--capital-usd',type=float,default=1000000);p.add_argument('--cash-rate',type=float,default=.042)
    p.add_argument('--slippage-bps',type=float,default=5);p.add_argument('--commission-per-order',type=float,default=2)
    p.add_argument('--spy-file');p.add_argument('--qqq-file')
    o=p.parse_args();trades,_=load_journal(Path(o.journal))
    z=execute(trades,o.prices_dir,o.out,o.simulations,o.seed,o.window_days,o.capital_usd,o.cash_rate,o.slippage_bps,o.commission_per_order,o.spy_file,o.qqq_file)
    print(json.dumps(z,indent=2));print('Report:',Path(o.out)/'ticker_bias_report.html')
if __name__=='__main__':main()
