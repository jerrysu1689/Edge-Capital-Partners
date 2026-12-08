import json, tempfile
import numpy as np
import pandas as pd
from pathlib import Path
from research_v1 import excel_date, vix_tags, mc_matched_entry_day

def test_date():
    assert str(excel_date(45566).date())=='2024-10-01'

def test_prior_vix():
    v=pd.DataFrame({'close':[10,20,30],'change_5d':[np.nan,-.1,.5],'rank_252':[np.nan,np.nan,np.nan],'log_close':np.log([10,20,30])},index=pd.to_datetime(['2026-01-02','2026-01-05','2026-01-06']))
    trades=pd.DataFrame({'entry':[pd.Timestamp('2026-01-06')],'exit':[pd.Timestamp('2026-01-06')],'ret':[.01]})
    tag=vix_tags(trades,v)
    assert tag.vix_prior.iloc[0]==20, 'Must not use entry-date VIX close'
    assert tag.vix_regime.iloc[0]=='20+ · falling'

def test_seed_reproducible():
    days=pd.bdate_range('2026-01-01',periods=15)
    bars=pd.DataFrame({'day':days,'open':100+np.arange(15),'close':101+np.arange(15)})
    trades=pd.DataFrame({'entry':[days[5]],'exit':[days[7]],'shares':[10], 'pnl':[20], 'ret':[.02], 'cost':[1000]})
    a,x=mc_matched_entry_day(trades,bars,100,2,11)
    b,y=mc_matched_entry_day(trades,bars,100,2,11)
    assert x==y
    pd.testing.assert_frame_equal(a,b)

if __name__=='__main__':
    test_date();test_prior_vix();test_seed_reproducible();print('3 V1 tests passed')
