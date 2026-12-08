import unittest
import tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from monte_carlo import synthetic_bars, simulate, ecp_closed_summary, load_bars

class SimulatorTests(unittest.TestCase):
    def test_synthetic_ohlc_and_reproducibility(self):
        a=synthetic_bars(1,60,123)
        b=synthetic_bars(1,60,123)
        pd.testing.assert_frame_equal(a,b)
        self.assertTrue((a.high>=a[['open','close','low']].max(axis=1)).all())
        self.assertTrue((a.low<=a[['open','close']].min(axis=1)).all())

    def test_seeded_results(self):
        df=synthetic_bars(1,60,123)
        p={x:df[x].to_numpy(dtype=float) for x in ['open','high','low','close']}
        a=simulate(p,1,.02,20,20,52,2,2,.01)
        b=simulate(p,1,.02,20,20,52,2,2,.01)
        self.assertEqual(a,b)
        self.assertGreater(a['trades'],0)

    def test_contract_cost_on_flat_market(self):
        n=100
        p={k:np.full(n,100.0) for k in ['open','high','low','close']}
        r=simulate(p,42,1.0,20,20,5,2,0,.01,10000)
        self.assertLess(r['net_pnl_usd'],0)
        self.assertGreater(r['trades'],0)

    def test_one_hour_session_aggregation(self):
        ts=pd.date_range('2025-01-02 09:30',periods=78,freq='5min',tz='America/New_York')
        with tempfile.TemporaryDirectory() as tmp:
            fp=Path(tmp)/'in.csv'
            pd.DataFrame({'timestamp':ts.astype(str),'open':100,'high':101,'low':99,'close':100,'volume':1}).to_csv(fp,index=False)
            d=load_bars(fp,5,60)
            self.assertEqual(len(d),7)
            self.assertEqual(d.volume.tolist(),[12,12,12,12,12,12,6])

if __name__=='__main__': unittest.main()
