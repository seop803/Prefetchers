"""Regression checks for the counter-definition errors found in the audit."""
import tempfile
import unittest
from pathlib import Path
from summarize_results import ROOT, parse, render


class ResultTests(unittest.TestCase):
    def test_lbm_uses_demand_not_total_misses(self):
        row = parse(ROOT/'results/raw/bop/bop_470.lbm.txt')
        self.assertEqual(row['misses']['cpu0_L2C'], 4_980_018)
        self.assertAlmostEqual(row['accuracy'], 747635/1182634)
        self.assertAlmostEqual(row['misses']['cpu0_L2C']*1000/row['instructions'], 24.900089751)

    def test_negative_coverage_and_missing_timeliness_survive(self):
        self.assertIn('-5.26%', render())
        row = parse(ROOT/'results/raw/stride_basic/stride_basic_470.lbm.txt')
        self.assertIsNone(row['timeliness'])

    def test_inconsistent_counter_is_rejected(self):
        source = ROOT/'results/raw/bop/bop_470.lbm.txt'
        text = source.read_text().replace('DEMAND MISS (LOAD+RFO):    4980018', 'DEMAND MISS (LOAD+RFO):    4980019')
        self.assertNotEqual(text, source.read_text())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'bad.txt'
            path.write_text(text)
            with self.assertRaisesRegex(ValueError, 'Inconsistent demand counters'):
                parse(path)


if __name__ == '__main__':
    unittest.main()
