"""Checks ticker discovery, duplicate resolution, combined PnL, and OOS separation."""
import tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from research_v1 import discover_price_files, run_multi_ticker_mc


def test_two_tickers():
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        dates=pd.bdate_range('2026-07-15', periods=30)
        # Two synthetic symbols, only as a deterministic software test.
        for symbol,px in [('AAOI',10),('SPY',100)]:
            data=pd.DataFrame({'datetime_utc':(dates+pd.Timedelta(hours=14,minutes=30)).strftime('%Y-%m-%dT%H:%M:%SZ'),
                   'open':px+np.arange(len(dates))*.1,'high':px+np.arange(len(dates))*.1+1,
                   'low':px+np.arange(len(dates))*.1-1,'close':px+np.arange(len(dates))*.1+.5})
            data.to_csv(folder/f'{symbol}_5_mins_RTH1_20260101_20261201.csv',index=False)
        # A duplicate should be ignored in favor of canonical dated series.
        (folder/'SPY_5min_RTH1.csv').write_text('this,is,not,valid\n')
        files,duplicates=discover_price_files(folder)
        assert set(files)=={'AAOI','SPY'} and len(duplicates)==1
        rows=[]
        for symbol,shares in [('AAOI',10),('SPY',5)]:
            for e,x in [(4,6),(18,20)]:
                rows.append({'ticker':symbol,'entry':dates[e],'exit':dates[x],
                             'shares':shares,'pnl':25.,'ret':.02,'cost':1000.})
        trades=pd.DataFrame(rows)
        result,runs=run_multi_ticker_mc(trades,folder,100,11,5,2,'ALL',method='legacy_session')
        assert result['simulated_tickers']==2
        assert result['scopes']['all']['eligible_trades']==4
        assert result['scopes']['all']['covered_tickers']==2
        assert set(runs)=={'all','pre','post'}
        assert len(runs['all'])==100
        assert result['scopes']['all']['journal_reference_pnl']==100
        assert result['scopes']['all']['reference_eligible_pnl'] != 100
        assert result['scopes']['all']['random_runs_at_or_above_reference'] >= 0
        assert result['scopes']['post']['eligible_trades']==2
        result2,runs2=run_multi_ticker_mc(trades,folder,100,11,5,2,'ALL',method='legacy_session')
        pd.testing.assert_frame_equal(runs['all'],runs2['all'])
        only,_=run_multi_ticker_mc(trades,folder,100,11,5,2,'AAOI',method='legacy_session')
        assert only['simulated_tickers']==1
        print('Multi-ticker discovery, deterministic combined MC and OOS tests passed')

if __name__=='__main__':test_two_tickers()
