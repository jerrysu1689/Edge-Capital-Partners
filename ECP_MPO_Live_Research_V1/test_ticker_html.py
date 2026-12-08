"""Regression: ticker report must not wrap individual HTML characters as sections."""
import tempfile
import unittest
from pathlib import Path
from html.parser import HTMLParser
from ticker_sensitivity import make_html

class StructuralParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.sections=0; self.tables=0; self.rows=0; self.headings=[]; self._in_h2=False
    def handle_starttag(self, tag, attrs):
        if tag=='section': self.sections+=1
        if tag=='table': self.tables+=1
        if tag=='tr': self.rows+=1
        if tag=='h2': self._in_h2=True; self.headings.append('')
    def handle_endtag(self, tag):
        if tag=='h2': self._in_h2=False
    def handle_data(self, data):
        if self._in_h2: self.headings[-1]+=data

class TickerHTMLTests(unittest.TestCase):
    def test_tables_are_not_split_into_character_sections(self):
        summary={'covered_tickers':2,'eligible_trades':5,'simulations':20,'largest_abs_pnl_contribution_pct':55.}
        solo=[{'ticker':'AAOI','eligible_trades':3,'mpo_total_return_pct':2.,'full_passive_return_pct':5.,'mpo_minus_full_passive_pp':-3.}]
        leave=[{'ticker':'AAOI','eligible_trades':2,'same_dates_as_full':True,'mpo_total_return_pct':3.}]
        journal=[{'ticker':'AAOI','trades':3,'recorded_pnl_usd':123,'net_pnl_share_pct':60,'abs_pnl_contribution_pct':55.}]
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'ticker_bias_report.html'
            make_html(summary,solo,leave,journal,p)
            doc=p.read_text()
        parser=StructuralParser();parser.feed(doc)
        self.assertEqual(parser.sections,5)
        self.assertEqual(parser.tables,3)
        self.assertEqual(parser.rows,6) # 1 header + 1 data for each of 3 tables
        self.assertIn('Individual ticker: MPO vs hold and random',parser.headings)
        self.assertIn('Leave-one-ticker-out: who changes the conclusion?',parser.headings)
        self.assertIn('AAOI',doc)

if __name__=='__main__': unittest.main()
