#!/usr/bin/env python3
"""Audit every closed live-journal trade against v1.3 Monte Carlo eligibility and fill model.

Works with existing research_v1.py. Never modifies its simulation methodology.
"""
import argparse, html, json
from pathlib import Path
import numpy as np
import pandas as pd
from research_v1 import load_journal, discover_price_files, read_ibkr_csv

CUTOFF = pd.Timestamp('2026-08-01')

def fmt_money(v):
    return '—' if pd.isna(v) else f'${float(v):,.2f}'

def normalize_day(x):
    return np.datetime64(pd.Timestamp(x).normalize(), 'ns')

def audit(journal_path, price_dir, out_dir, window, slippage, commission):
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    journal, load_quality = load_journal(journal_path)
    files, duplicate_files = discover_price_files(price_dir)
    journal = journal.sort_values('row').copy()
    journal['period'] = np.where(journal.entry >= CUTOFF, 'post', 'pre')
    audits=[]; market_checks=[]
    for ticker, group in journal.groupby('ticker', sort=True):
        source = files.get(ticker)
        if source is None:
            for t in group.itertuples(index=False):
                audits.append(make_row(t, 'missing_price_csv', 'No matching intraday ticker CSV', None, None, window, slippage, commission))
            continue
        manifest = source.with_name(source.stem+'_manifest.json')
        try:
            bars, details = read_ibkr_csv(source, manifest if manifest.exists() else None)
            if details['manifest_status'] == 'ROW COUNT MISMATCH':
                raise ValueError('Manifest row count mismatch')
            days=np.array(sorted(pd.unique(bars.day)), dtype='datetime64[ns]')
            first=bars.groupby('day', sort=True)['open'].first().to_numpy(float)
            last=bars.groupby('day',sort=True)['close'].last().to_numpy(float)
            market_checks.append({'ticker':ticker,'file':str(source),'status':'loaded','bars':len(bars),'sessions':len(days),'first_session':str(pd.Timestamp(days[0]).date()),'last_session':str(pd.Timestamp(days[-1]).date()),'manifest_status':details['manifest_status']})
            for t in group.itertuples(index=False):
                ent,ex=normalize_day(t.entry),normalize_day(t.exit)
                ei=int(np.searchsorted(days,ent));xi=int(np.searchsorted(days,ex))
                if ei>=len(days) or days[ei]!=ent:
                    why='Entry day not present in ticker price sessions'
                    if ent<days[0]:why='Entry before price coverage begins'
                    elif ent>days[-1]:why='Entry after price coverage ends'
                    status='entry_not_available'
                elif xi>=len(days) or days[xi]!=ex:
                    why='Exit day not present in ticker price sessions'
                    if ex<days[0]:why='Exit before price coverage begins'
                    elif ex>days[-1]:why='Exit after price coverage ends'
                    status='exit_not_available'
                else:
                    hold=xi-ei
                    # This EXACTLY mirrors mc_matched_entry_day (upper stop is exclusive).
                    choices=np.arange(max(0,ei-window), min(len(days)-hold,ei+window+1))
                    if len(choices)==0:
                        status='no_window';why='No eligible matched entry session'
                    else:
                        status='eligible';why=''
                if status=='eligible':
                    modeled_entry=first[ei]*(1+slippage/10000)
                    modeled_exit=last[xi]*(1-slippage/10000)
                    p=float(t.shares)*(modeled_exit-modeled_entry)-2*commission
                    audit_row=make_row(t,status,why,p,{'entry':modeled_entry,'exit':modeled_exit,'hold':hold,'eligible_entry_days':len(choices)},window,slippage,commission)
                else:
                    audit_row=make_row(t,status,why,None,None,window,slippage,commission)
                audit_row['price_csv']=str(source)
                audits.append(audit_row)
        except Exception as err:
            market_checks.append({'ticker':ticker,'file':str(source),'status':'load_error','error':f'{type(err).__name__}: {err}'})
            for t in group.itertuples(index=False):
                audits.append(make_row(t,'price_load_error',f'{type(err).__name__}: {err}',None,None,window,slippage,commission))
    detail=pd.DataFrame(audits).sort_values('row').reset_index(drop=True)
    detail['absolute_pnl_gap']=detail['pnl_gap_usd'].abs()
    detail.to_csv(out_dir/'trade_by_trade_reconciliation.csv',index=False)
    pd.DataFrame(market_checks).to_csv(out_dir/'price_source_audit.csv',index=False)
    pd.DataFrame(duplicate_files).to_csv(out_dir/'duplicate_price_sources.csv',index=False)
    breakdown=detail.groupby(['period','status'],dropna=False).agg(trades=('row','size'),journal_pnl=('journal_pnl_usd','sum')).reset_index()
    breakdown.to_csv(out_dir/'eligibility_breakdown.csv',index=False)
    by_ticker=detail.groupby(['ticker','period']).agg(journal_trades=('row','size'),eligible_trades=('eligible','sum'),eligible_journal_pnl=('eligible_journal_pnl','sum'),modeled_pnl=('modeled_pnl_usd','sum'),pnl_gap=('pnl_gap_usd','sum'),abs_pnl_gap=('absolute_pnl_gap','sum')).reset_index()
    by_ticker['excluded_trades']=by_ticker.journal_trades-by_ticker.eligible_trades
    by_ticker=by_ticker.sort_values(['excluded_trades','abs_pnl_gap'],ascending=[False,False])
    by_ticker.to_csv(out_dir/'ticker_reconciliation.csv',index=False)
    top=detail[detail.eligible].sort_values('absolute_pnl_gap',ascending=False).head(100)
    top.to_csv(out_dir/'largest_pnl_discrepancies.csv',index=False)
    stats={}
    for period in ('all','pre','post'):
        sub=detail if period=='all' else detail[detail.period==period]
        used=sub[sub.eligible]
        stats[period]={'journal_closed_trades':int(len(sub)),'eligible_trades':int(len(used)), 'excluded_trades':int((~sub.eligible).sum()),'tickers_with_eligible':int(used.ticker.nunique()),'recorded_pnl_eligible_usd':round(float(used.journal_pnl_usd.sum()),2),'modeled_pnl_eligible_usd':round(float(used.modeled_pnl_usd.sum()),2),'model_minus_journal_pnl_usd':round(float(used.pnl_gap_usd.sum()),2)}
    reasons=detail[~detail.eligible].groupby(['period','status']).size().reset_index(name='count').to_dict('records')
    payload={'journal_file':str(journal_path),'journal_quality':load_quality,'price_folder':str(price_dir),'available_price_csvs':len(files),'monte_carlo_eligibility_window_days':window,'slippage_bps_per_side':slippage,'commission_usd_per_order':commission,'stats':stats,'excluded_reason_counts':reasons,'jerry_reference':{'eligible_all':1016,'eligible_post':281},'difference_vs_jerry':{'all_eligible':stats['all']['eligible_trades']-1016,'post_eligible':stats['post']['eligible_trades']-281},'limitation':'Cannot identify exactly which 37 trades Jerry included without his trade IDs/selection list and exact data versions. This audit exposes our exclusions and assumptions, not his selection.'}
    (out_dir/'reconciliation_summary.json').write_text(json.dumps(payload,indent=2,default=str))
    render_html(detail,by_ticker,breakdown,stats,payload,out_dir/'trade_reconciliation.html')
    return payload

def make_row(t,status,why,modeled,model,window,slippage,commission):
    entry=pd.Timestamp(t.entry);exit=pd.Timestamp(t.exit)
    pnl=float(t.pnl)
    return {'row':int(t.row),'ticker':str(t.ticker),'period':'post' if entry>=CUTOFF else 'pre', 'entry_date':entry.date().isoformat(),'exit_date':exit.date().isoformat(), 'journal_entry_price':float(t.entry_price),'journal_exit_price':float(t.exit_price), 'shares':float(t.shares),'journal_cost_usd':float(t.cost) if pd.notna(t.cost) else np.nan, 'journal_pnl_usd':pnl,'status':status,'reason':why,'eligible':status=='eligible','eligible_journal_pnl':pnl if status=='eligible' else 0.0,'modeled_entry_price':model['entry'] if model else np.nan,'modeled_exit_price':model['exit'] if model else np.nan,'holding_sessions':model['hold'] if model else np.nan,'candidate_entry_sessions':model['eligible_entry_days'] if model else 0,'modeled_pnl_usd':modeled if modeled is not None else np.nan,'pnl_gap_usd':modeled-pnl if modeled is not None else np.nan,'price_csv':'','window_days':window}

def table(df,columns,n=None):
    if n:df=df.head(n)
    headings=''.join('<th>'+html.escape(str(c))+'</th>' for c in columns)
    lines=[]
    for r in df[columns].itertuples(index=False,name=None):
        lines.append('<tr>'+''.join('<td>'+html.escape('' if pd.isna(v) else str(round(v,2) if isinstance(v,float) else v))+'</td>' for v in r)+'</tr>')
    return '<div class="scroll"><table><thead><tr>'+headings+'</tr></thead><tbody>'+''.join(lines)+'</tbody></table></div>'

def render_html(detail,by_ticker,breakdown,stats,payload,path):
    overall=stats['all'];post=stats['post']
    mismatch=overall['eligible_trades']-1016
    p_mismatch=post['eligible_trades']-281
    css='''body{font-family:Inter,-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;max-width:1200px;margin:32px auto;padding:0 24px;color:#182437;background:#f6f8fb}h1{font-size:29px;margin-bottom:8px}h2{font-size:19px}.sub{color:#607087}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(185px,1fr));gap:13px;margin:22px 0}.metric,.section{background:white;border:1px solid #e0e7f1;border-radius:12px;padding:19px;margin:14px 0}.metric b{font-size:25px;display:block;margin:6px 0}.metric small{color:#61728a}.scroll{overflow:auto;max-height:650px}table{border-collapse:collapse;width:100%;font-size:13px}td,th{padding:9px 11px;text-align:left;border-bottom:1px solid #e6ebf2;white-space:nowrap}th{background:#eff3f8;position:sticky;top:0}.note{line-height:1.6;color:#46556d}code{background:#eef1f6;padding:2px 4px;border-radius:4px}'''
    headline='<div class="cards">'+''.join(f'<div class="metric"><small>{lab}</small><b>{val}</b></div>' for lab,val in [('Closed journal trades',overall['journal_closed_trades']),('MC eligible trades',overall['eligible_trades']),('Excluded from MC',overall['excluded_trades']),('Eligible since Aug 1',post['eligible_trades']),('Difference vs Jerry all',f'{mismatch:+}'),('Difference vs Jerry post',f'{p_mismatch:+}')])+'</div>'
    sections=[('<h2>Eligibility by period and reason</h2>'+table(breakdown,['period','status','trades','journal_pnl'])),('<h2>Tickers with exclusions and PnL differences</h2>'+table(by_ticker,['ticker','period','journal_trades','eligible_trades','excluded_trades','eligible_journal_pnl','modeled_pnl','pnl_gap'])),('<h2>Top 50 modeled-versus-journal differences</h2>'+table(detail[detail.eligible].sort_values('absolute_pnl_gap',ascending=False),['row','ticker','period','entry_date','exit_date','shares','journal_pnl_usd','modeled_pnl_usd','pnl_gap_usd'],50)),('<h2>Excluded trade examples (first 100)</h2>'+table(detail[~detail.eligible],['row','ticker','period','entry_date','exit_date','status','reason'],100))]
    info='''<p class="note"><b>Eligibility:</b> Each closed journal row must have a corresponding ticker price file, exact observed entry session, exact observed exit session, and at least one alternative entry session in the selected ±N trading-day window. A closed trade not qualifying for Monte Carlo is still included in the journal performance data.</p><p class="note"><b>Execution parity:</b> The modeled reference buys at the first regular-session bar open, sells at the last bar close, applies slippage on each side and two per-order commissions. The recorded journal trade uses its own actual entry and exit prices and its recorded PnL. Differences can stem from fill timing, costs, splits and corporate actions, prices, and data versions.</p><p class="note"><b>Jerry's 37-trade gap:</b> A difference of 37 does not mean we have identified the 37 specific records. That requires Jerry's reference trade IDs or exact selection procedure; the table identifies our excluded trades and their reasons.</p>'''
    body='<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ECP Trade Reconciliation</title><style>'+css+'</style><body><h1>ECP | Trade-by-trade reconciliation</h1><div class="sub">Live journal · Monte Carlo eligibility & modeled-versus-recorded PnL · deterministic audit</div>'+headline+'<div class="section"><h2>How this report was calculated</h2>'+info+'</div>'+''.join('<div class="section">'+s+'</div>' for s in sections)+'</body></html>'
    path.write_text(body,encoding='utf-8')

def main():
    p=argparse.ArgumentParser(description='Reconcile live trades against matched-entry Monte Carlo eligibility')
    p.add_argument('--journal',required=True)
    p.add_argument('--prices-dir',default='data/prices')
    p.add_argument('--out',default='results')
    p.add_argument('--window-days',type=int,default=2)
    p.add_argument('--slippage-bps',type=float,default=5)
    p.add_argument('--commission-per-order',type=float,default=2)
    a=p.parse_args()
    result=audit(a.journal,a.prices_dir,a.out,a.window_days,a.slippage_bps,a.commission_per_order)
    print(json.dumps({'reconciliation_html':str(Path(a.out)/'trade_reconciliation.html'),'stats':result['stats'],'difference_vs_jerry':result['difference_vs_jerry']},indent=2))

if __name__=='__main__':main()
