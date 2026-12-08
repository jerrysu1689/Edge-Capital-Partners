"""Multiple-comparison adjustment for per-ticker benchmark results."""
from __future__ import annotations
import numpy as np
import pandas as pd


def benjamini_hochberg(p_values):
    p=np.asarray(p_values,float)
    result=np.full(len(p),np.nan)
    mask=np.isfinite(p)&(p>=0)&(p<=1)
    v=p[mask]
    if not len(v):return result
    order=np.argsort(v);ordered=v[order];m=len(v)
    adjusted=ordered*m/np.arange(1,m+1)
    adjusted=np.minimum.accumulate(adjusted[::-1])[::-1]
    restored=np.empty(m);restored[order]=np.minimum(1,adjusted)
    result[mask]=restored
    return result


def per_ticker_fdr(records):
    d=pd.DataFrame(records)
    if d.empty:return d
    if 'monte_carlo_upper_tail_p' not in d:return pd.DataFrame()
    out=[]
    for period,g in d.groupby('period',sort=True):
        g=g.copy()
        g['bh_q_value']=benjamini_hochberg(g.monte_carlo_upper_tail_p.values)
        g['fdr_5pct_pass']=(g.bh_q_value<=.05)
        g['fdr_note']='Exploratory, conditional on selected live tickers and simulation assumptions; BH adjustment is not a forward-testing substitute.'
        out.append(g)
    return pd.concat(out,ignore_index=True)
