import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from workbench.core.other_algorithms import run_mc_control
class ControlTests(unittest.TestCase):
    def test_saved_samples_reproduce_report(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'new';report=run_mc_control(p,[3,4],32)
            for row in report['rows']:
                with np.load(p/('seed'+str(row['seed'])+'.npz'),allow_pickle=False) as batch:
                    expected=batch['samples'][:,0]>1
                    self.assertTrue(np.array_equal(batch['indicator'],expected))
                    self.assertEqual(row['failures'],int(expected.sum()))
                    self.assertEqual(row['estimate'],float(expected.mean()))
            self.assertEqual(report['actual'],64)
            self.assertFalse(report['ranking_eligible'])
    def test_seed_reproducibility(self):
        with tempfile.TemporaryDirectory() as d:
            a=run_mc_control(Path(d)/'a',[7],16)
            b=run_mc_control(Path(d)/'b',[7],16)
            self.assertEqual(a['rows'],b['rows'])
    def test_bad_budget_and_duplicate_seed(self):
        with tempfile.TemporaryDirectory() as d:
            for budget,seeds in [(True,[0]),(1,[0]),(16,[0,0]),(16,[-1])]:
                with self.assertRaises(ValueError):run_mc_control(Path(d)/'new',seeds,budget)
    def test_existing_output_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a';run_mc_control(p,[0],16)
            before=(p/'report.json').read_bytes()
            with self.assertRaises(FileExistsError):run_mc_control(p,[0],16)
            self.assertEqual(before,(p/'report.json').read_bytes())
if __name__=='__main__':unittest.main()
