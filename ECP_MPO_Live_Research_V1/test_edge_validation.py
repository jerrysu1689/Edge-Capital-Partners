"""Standalone regression checks for V1.7 daily accounting and random benchmarks."""
from pathlib import Path
import tempfile
import numpy as np
import pandas as pd
from edge_validation import daily_returns, calculate_metrics, wilson_interval, hac_alpha, run_research


def test_zero_exposure_earns_cash():
    daily=np.zeros((2,10));exposure=np.zeros((2,10))
    ret,end=daily_returns(daily,exposure,100_000,.042)
    assert np.allclose(ret,.042/252)
    assert np.allclose(end,100_000*(1+.042/252)**10)


def test_trade_carries_costs():
    from edge_validation import _add_position_events
    days=pd.bdate_range('2026-01-05',periods=4)
    source={'close':np.array([101.,105.,106.,110.]), 'last':np.arange(4)}
    pnl=np.zeros((1,4));exposure=np.zeros((1,4))
    _add_position_events(pnl,exposure,np.arange(4),source,np.array([0]),np.array([2]),np.array([100.]),np.array([110.]),10.,5.,2.)
    expected=10*(110-100)-(.0005*100*10+2)-(.0005*110*10+2)
    assert abs(float(pnl.sum())-expected)<1e-7
    assert exposure[0,2]==0


def test_same_day_exits():
    from edge_validation import _add_position_events
    m={'close':np.array([99.,101.]),'last':np.arange(2)}
    pnl=np.zeros((1,2));exposure=np.zeros((1,2))
    _add_position_events(pnl,exposure,np.arange(2),m,np.array([0]),np.array([0]),np.array([100.]),np.array([105.]),10,0,2)
    assert pnl[0,0]==46
    assert float(exposure.sum())==0


def test_independent_risk_metrics():
    r=np.array([.02,-.01,.03,-.025,.01])
    z=calculate_metrics(r,.042)
    assert z['max_drawdown_pct']<0
    assert z['observations']==5
    assert z['sharpe'] is not None
    assert wilson_interval(0,2000)[1]<1
    assert hac_alpha(r,np.array([.012,-.014,.009,-.023,.002]))[0] is not None


def test_reproducibility_and_fixture():
    from research_v1 import load_journal
    folder=Path(__file__).parent
    workbook=folder/'ECP Live Trades (1).xlsx'
    price_dir=folder/'data/prices'
    if not workbook.exists() or not any(price_dir.glob('*.csv')):return
    journal,_=load_journal(workbook)
    with tempfile.TemporaryDirectory() as a,tempfile.TemporaryDirectory() as b:
        x=run_research(journal,price_dir,60,11,2,100_000,.042,5,2,'AAOI',out=a)
        y=run_research(journal,price_dir,60,11,2,100_000,.042,5,2,'AAOI',out=b)
        assert x==y
        assert x['scopes']['all']['eligible_trades']==85
        assert x['scopes']['all']['random_comparison']['total_return_pct']['valid_runs']==60
        assert 'metrics' in x['scopes']['all']['benchmarks']['same_stock_equal_weight']
        assert 'equity_chart' in x['scopes']['all']
        assert (Path(a)/'edge_daily_all.csv').exists()
        assert (Path(a)/'edge_decision_matrix.csv').exists()

from stat_validation import benjamini_hochberg

def test_bh_adjustment():
    q=benjamini_hochberg([.01,.03,.2,np.nan])
    assert np.allclose(q[:3],[.03,.045,.2])
    assert np.isnan(q[3])

if __name__=='__main__':
    for n,fn in list(globals().items()):
        if n.startswith('test_') and callable(fn):fn();print('PASS',n)

