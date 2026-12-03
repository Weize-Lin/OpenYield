import copy
import unittest
from workbench.core.physical_selection_probe import make_plan
class SelectionPlanTests(unittest.TestCase):
    def test_only_selector_changes_within_each_pair(self):
        p=make_plan();self.assertEqual(p['budget_per_algorithm'],32);self.assertEqual(len(p['seeds'])*len(p['estimators'])*32,256)
        for i in [0,2]:
            a,b=copy.deepcopy(p['estimators'][i]),copy.deepcopy(p['estimators'][i+1])
            self.assertNotEqual(a['initial_pool']['rule'],b['initial_pool']['rule'])
            for x in [a,b]:x.pop('id');x['initial_pool'].pop('rule')
            self.assertEqual(a,b)
    def test_original_physical_task_kept(self):
        p=make_plan();self.assertEqual(p['experiment']['threshold_mv'],327.65);self.assertEqual(p['experiment']['relative_std'],.05)
        self.assertEqual(p['experiment']['circuit']['operation'],'hold_snm')
if __name__=='__main__':unittest.main()
