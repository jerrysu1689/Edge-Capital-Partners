import unittest
import numpy as np
import pandas as pd
from mc_five_minute import simulate

class FiveMinTests(unittest.TestCase):
    def setUp(self):
        times=pd.to_datetime(['2026-01-05 09:30','2026-01-05 09:35','2026-01-06 09:30','2026-01-06 09:35','2026-01-07 09:30','2026-01-07 09:35']).tz_localize('America/New_York')
        self.bars=pd.DataFrame({'time':times,'day':times.tz_localize(None).normalize(),'open':[10.,11.,12.,13.,14.,15.],'high':[11]*6,'low':[9]*6,'close':[10.5,11.5,12.5,13.5,14.5,15.5]})
        self.trades=pd.DataFrame([{'entry':pd.Timestamp('2026-01-05'),'exit':pd.Timestamp('2026-01-06'),'shares':5.,'cost':50.,'pnl':4.,'ret':0.08}])
    def test_seeded_reproducibility(self):
        a,m=simulate(self.trades,self.bars,200,1,11)
        b,k=simulate(self.trades,self.bars,200,1,11)
        np.testing.assert_array_equal(a.random_pnl,b.random_pnl)
        self.assertEqual(m['reference_eligible_pnl'],4)
        self.assertEqual(m['eligible_trades'],1)
        self.assertEqual(m['random_runs_at_or_above_reference'],int((a.random_pnl>=4).sum()))
    def test_skip_unavailable_exit(self):
        t=self.trades.copy();t['exit']=pd.Timestamp('2026-01-08')
        a,m=simulate(t,self.bars,10,1,11)
        self.assertIsNone(a)
        self.assertEqual(m['skipped']['exit_session_missing'],1)
if __name__=='__main__':unittest.main()
