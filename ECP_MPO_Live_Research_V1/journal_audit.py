"""Independent row-level journal audit; no trade rows silently discarded.
Runs alongside research_v1.py. Does not overwrite baseline or historical trading data.
"""
from __future__ import annotations
import argparse, json, html
from pathlib import Path
import pandas as pd
import numpy as np
from openpyxl import load_workbook

CUTOFF=pd.Timestamp('2026-08-01')

def val(x):
    try:return float(x)
    except (TypeError,ValueError):return np.nan

def dt(x):
    if hasattr(x,'year'):
        try:return pd.Timestamp(x).normalize()
        except Exception:return pd.NaT
    v=val(x)
    if np.isfinite(v) and 40000<v<60000:return (pd.Timestamp('1899-12-30')+pd.Timedelta(days=v)).normalize()
    return pd.NaT

def classify(journal):
    wb=load_workbook(journal,read_only=True,data_only=True)
    sh=next(s for s in wb.worksheets if s.title.startswith('Trading Strategy'))
    rows=[]
    for rowid,row in enumerate(sh.iter_rows(min_row=21,max_row=sh.max_row,min_col=1,max_col=19,values_only=True),21):
        ticker=str(row[3]).strip().upper() if row[3] is not None else ''
        if not ticker or ticker in ('NONE','NAN'):continue
        yr=val(row[0]); main=np.isfinite(yr) and 2020<=yr<=2035
        en=dt(row[1]);ex=dt(row[2]);openpx=val(row[4]);closepx=val(row[5]);shares=val(row[6]);cost=val(row[7]);pnl=val(row[9]);ret=val(row[8]);
        if not main: status='excluded_outside_year_coded_main_table'
        elif pd.isna(en) or not np.isfinite(openpx) or not np.isfinite(shares) or openpx<=0 or shares<=0:status='invalid_entry_or_position'
        elif pd.isna(ex) or not np.isfinite(closepx):status='open_or_missing_exit'
        elif ex<en:status='exit_before_entry'
        elif not np.isfinite(pnl):status='missing_recorded_pnl'
        else:status='included_closed'
        # Claude's load.py keeps any non-null ticker and TD, irrespective of Year or closed status.
        claude_raw= bool(not pd.isna(en) and ticker and ticker!='NAN')
        rows.append({'excel_row':rowid,'ticker':ticker,'year':yr if np.isfinite(yr) else None,
            'entry':en.date().isoformat() if pd.notna(en) else '', 'exit':ex.date().isoformat() if pd.notna(ex) else '',
            'entry_price':openpx,'exit_price':closepx,'shares':shares,'cost':cost,'pnl':pnl,'journal_return':ret,
            'period':'post' if pd.notna(en) and en>=CUTOFF else 'pre' if pd.notna(en) else 'undated',
            'parser_status':status,'claude_load_py_raw_filter':claude_raw,
            'note':'Raw Claude load.py filter alone is NOT final B11 inclusion. S.pkl/t2.pkl are required to reproduce its exact 1,016 IDs.'})
    return pd.DataFrame(rows),sh.title

def write_audit(journal, out, price_dir=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    df,sheet=classify(journal)
    df.to_csv(out/'journal_row_audit.csv',index=False)
    statuses=df.groupby(['period','parser_status']).size().reset_index(name='count')
    statuses.to_csv(out/'journal_exclusion_reasons.csv',index=False)
    summary={'source':str(journal),'sheet':sheet,'total_ticker_rows':len(df),
             'current_parser_closed':int((df.parser_status=='included_closed').sum()),
             'main_open':int((df.parser_status=='open_or_missing_exit').sum()),
             'main_bad_dates':int((df.parser_status=='exit_before_entry').sum()),
             'main_invalid_other':int(df.parser_status.isin(['invalid_entry_or_position','missing_recorded_pnl']).sum()),
             'outside_main':int((df.parser_status=='excluded_outside_year_coded_main_table').sum()),
             'closed_before_aug':int(((df.parser_status=='included_closed') & (df.period=='pre')).sum()),
             'closed_since_aug':int(((df.parser_status=='included_closed') & (df.period=='post')).sum()),
             'claude_raw_filter_rows':int(df.claude_load_py_raw_filter.sum()),
             'jerry_brief_closed_target':2824,'jerry_b11_target':1016,'jerry_b11_post_target':281}
    summary['closed_count_difference_vs_brief']=summary['current_parser_closed']-2824
    summary['warning']='Jerry/Claude original baseline trade IDs (S.pkl and t2.pkl) are not supplied. Exact identity of his 1,016 selected trades is not recoverable from an aggregate count.'
    if price_dir:
        # Mirror current V1.4 price eligibility: no silent assumption about unprovided CSVs.
        from research_v1 import discover_price_files,read_ibkr_csv
        files,duplicates=discover_price_files(price_dir)
        df['price_status']='excluded_journal'
        df.loc[df.parser_status=='included_closed','price_status']='ticker_csv_missing'
        df['modeled_reference_pnl']=np.nan
        for symbol, p in files.items():
            mask=(df.ticker==symbol)&(df.parser_status=='included_closed')
            if not mask.any():continue
            try:bars,_=read_ibkr_csv(p)
            except Exception as e:
                df.loc[mask,'price_status']='unreadable_price_csv';continue
            idx=pd.DatetimeIndex(sorted(bars.day.unique()))
            first=bars.groupby('day').open.first().to_numpy();last=bars.groupby('day').close.last().to_numpy()
            for row in df[mask].itertuples():
                en=pd.Timestamp(row.entry);ex=pd.Timestamp(row.exit)
                a=idx.get_indexer([en])[0];b=idx.get_indexer([ex])[0]
                reason='mc_eligible'
                if a<0:reason='entry_session_missing'
                elif b<0:reason='exit_session_missing'
                else:
                    hold=b-a
                    choices=np.arange(max(0,a-2),min(len(idx)-hold,a+3))
                    if not len(choices):reason='no_random_window'
                df.at[row.Index,'price_status']=reason
                if reason=='mc_eligible':
                    df.at[row.Index,'modeled_reference_pnl']=row.shares*((last[b]*(1-0.0005))-(first[a]*(1+0.0005)))-4
        df.to_csv(out/'journal_row_audit.csv',index=False)
        px=df[df.parser_status=='included_closed'].groupby(['period','price_status']).size().reset_index(name='count')
        px.to_csv(out/'monte_carlo_exclusion_reasons.csv',index=False)
        eligible=df.price_status=='mc_eligible'
        summary['mc_eligible']=int(eligible.sum())
        summary['mc_eligible_post']=int((eligible&(df.period=='post')).sum())
        summary['price_ticker_count']=len(files)
        summary['jerry_b11_eligible_count_gap']=summary['mc_eligible']-1016
        summary['jerry_b11_post_count_gap']=summary['mc_eligible_post']-281
        pnl=df[eligible].copy();pnl['pnl_difference']=pnl.modeled_reference_pnl-pnl.pnl
        pnl.sort_values('pnl_difference',key=lambda x:x.abs(),ascending=False).head(100).to_csv(out/'top_100_pnl_differences.csv',index=False)
        summary['modeled_vs_journal_pnl_gap']=round(float(pnl.pnl_difference.sum()),2)
        summary['modeled_vs_journal_post_pnl_gap']=round(float(pnl.loc[pnl.period=='post','pnl_difference'].sum()),2)
        summary['duplicate_price_files_ignored']=duplicates
    (out/'journal_audit_summary.json').write_text(json.dumps(summary,indent=2,default=str),encoding='utf-8')
    kpis=''.join(f'<div class="metric"><small>{html.escape(str(k).replace("_"," "))}</small><strong>{html.escape(str(v))}</strong></div>' for k,v in summary.items() if k in ['current_parser_closed','main_open','main_bad_dates','outside_main','closed_since_aug','claude_raw_filter_rows','mc_eligible','mc_eligible_post','jerry_b11_eligible_count_gap','jerry_b11_post_count_gap'])
    table=html.escape(statuses.to_string(index=False));
    notes='''<p><b>How we counted:</b> Current research V1.4 accepts rows with a valid Year 2020–2035, ticker, entry/exit dates and prices, positive shares, recorded PnL, and exit date on/after entry. This audit also lists rows it rejects.</p><p><b>Claude reference:</b> the supplied <code>load.py</code> reads the sheet without requiring Year, then downstream scripts load <code>S.pkl</code> and <code>t2.pkl</code>. Those derived files were not supplied. Therefore this report shows selection differences but cannot identify the precise 1,016 Claude trade IDs.</p><p><b>Monte Carlo:</b> eligible rows need both exact trading sessions in IBKR prices and a valid ±2-day matched window. A count difference alone does not prove which historical trades Claude included.</p>'''
    page=f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ECP | Journal Audit</title><style>body{{font:15px/1.65 system-ui,sans-serif;background:#f5f7fb;color:#18304a;margin:0}}main{{max-width:1100px;margin:auto;padding:30px}}header{{background:#142642;color:#fff;padding:26px}}h1{{margin:0}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px}}.metric,section{{background:white;border:1px solid #e0e7f0;padding:18px;border-radius:12px}}small{{display:block;color:#64748b}}strong{{display:block;font-size:26px}}pre{{overflow:auto;background:#f1f5f9;padding:16px}}a{{color:#2355be}}.warn{{background:#fff8e5;padding:16px;border-radius:9px}}</style><header><h1>Journal and Monte Carlo population audit</h1><div>Evidence-based reconciliation — original Excel row numbers retained</div></header><main><section><h2>What was included and excluded?</h2><div class="cards">{kpis}</div></section><section><h2>Exclusion reasons by period</h2><pre>{table}</pre><p>Download <a href="journal_row_audit.csv">journal_row_audit.csv</a> for every ticker row and exact workbook line. <a href="journal_exclusion_reasons.csv">Grouped exclusions</a>. <a href="monte_carlo_exclusion_reasons.csv">Price eligibility (when available)</a>.</p></section><section><h2>Method and limitations</h2>{notes}<div class="warn"><b>Unresolved:</b> the 2,824 and 1,016 reference counts require Jerry's original dataset selection or its derived trade IDs for a one-to-one match. We will not force these counts to agree.</div></section></main></html>'''
    (out/'journal_audit.html').write_text(page,encoding='utf-8')
    return summary

def main():
    p=argparse.ArgumentParser();p.add_argument('--journal',required=True);p.add_argument('--prices-dir');p.add_argument('--out',default='results');o=p.parse_args()
    print(json.dumps(write_audit(o.journal,o.out,o.prices_dir),indent=2,default=str))
if __name__=='__main__':main()
