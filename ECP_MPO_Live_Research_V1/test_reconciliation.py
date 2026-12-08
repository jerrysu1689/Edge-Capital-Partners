import unittest
from research_v1 import build_reconciliation

class ReconciliationTests(unittest.TestCase):
    def test_exact_percentile_does_not_mean_matched(self):
        mc={'scopes':{'all':{'eligible_trades':979,'simulations':2000,
            'reference_pnl_percentile':100.0,'random_runs_at_or_above_reference':0},
            'post':{'eligible_trades':244,'simulations':2000,
            'reference_pnl_percentile':95.2,'random_runs_at_or_above_reference':96}}}
        res=build_reconciliation(mc,2)
        self.assertEqual(len(res),2)
        self.assertEqual(res[0]['status'],'not_comparable')
        self.assertEqual(res[0]['our_trades'],979)
        self.assertEqual(res[0]['jerry_trades'],1016)
        self.assertEqual(res[1]['delta_pp'],8.2)
        self.assertEqual(res[1]['exceedances'],96)

    def test_missing_scope_is_blocked(self):
        r=build_reconciliation({'scopes':{}},2)
        self.assertTrue(all(x['status']=='blocked' for x in r))

if __name__=='__main__': unittest.main()
