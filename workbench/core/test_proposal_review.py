import copy
import unittest
from workbench.core.proposal_review import digest,review
class ProposalTests(unittest.TestCase):
    def setUp(self):
        self.base=dict(circuit={'cell':'6T'},process={'std':.05},failure_rule={'threshold_mv':327.65},budget=256,seeds=[1,2],reference='frozen')
        self.p=dict(schema_version=1,baseline_sha256=digest(self.base),evaluation=copy.deepcopy(self.base),check_ids=['density'],changed_paths=['yield_estimation/model_lib/AIS.py'],hypothesis='Check proposal densities',required_tests=['known-answer'])
        self.checks=[dict(id='density',status='insufficient')]
    def test_ready_never_adopts(self):
        r=review(self.p,self.base,self.checks)
        self.assertEqual(r['overall'],'ready_for_retest');self.assertFalse(r['code_applied']);self.assertFalse(r['adopted'])
    def test_unknown_evidence_rejected(self):
        self.p['check_ids']=['invented'];self.assertEqual(review(self.p,self.base,self.checks)['overall'],'rejected')
    def test_frozen_fields(self):
        for key in self.base:
            p=copy.deepcopy(self.p);p['evaluation'][key]='changed'
            self.assertEqual(review(p,self.base,self.checks)['overall'],'rejected')
    def test_paths(self):
        for path in ['candidate/../../tran_models/card.py','/tmp/AIS.py','tran_models/card.py','sram_compiler/config.py','candidate\\x.py']:
            self.p['changed_paths']=[path];self.assertEqual(review(self.p,self.base,self.checks)['overall'],'rejected')
    def test_invalid_and_no_tests(self):
        self.p['schema_version']=True
        with self.assertRaises(ValueError):review(self.p,self.base,self.checks)
        self.p['schema_version']=1;self.p['required_tests']=[]
        self.assertEqual(review(self.p,self.base,self.checks)['overall'],'rejected')
if __name__=='__main__':unittest.main()
