import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from scipy.stats import norm
from workbench.core.physical_probe_audit import audit

class PhysicalReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)/'input';(self.root/'experiment').mkdir(parents=True)
        self.summaries=[];entries=[]
        for algorithm in ('acs','hscs'):
            for rule in ('discovery_order','nearest_standardized'):
                for seed in (2026112801,2026112802):
                    name=algorithm+'_'+rule;rel=f'{name}/seed_{seed}/{algorithm}';p=self.root/'experiment'/rel;p.mkdir(parents=True)
                    summary=dict(nominal_parameters=[.4],relative_std=.05,threshold_mv=327.65,diagnostics={'estimation_draws_evaluated':1},pfail_estimate=1.,phase_samples={'estimation':1})
                    (p/'run_summary.json').write_text(json.dumps(summary));self.summaries.append(p/'run_summary.json')
                    candidate=dict(id='s1',parameters=[.4],measurement=.3,failed=True,standardized_radius=0.)
                    (p/'initialization.json').write_text(json.dumps(dict(candidates=[candidate],selection={'selected_ids':['s1']})))
                    logp=np.asarray(norm.logpdf([.4],.4,.02))
                    np.savez(p/'estimation_0000.npz',status='evaluated',samples=np.asarray([[.4]]),log_f=logp,log_g=logp,delays=np.asarray([.3]),indicator=np.asarray([True]),proposal_json=json.dumps({'kind':'gaussian','means':[.4],'covariance':[[.0004]]}))
                    entries.append(dict(estimator_id=name,algorithm=algorithm,seed=seed,run=rel,status='budget_stopped',xyce_submitted=1,xyce_returned=1))
        (self.root/'experiment/experiment_summary.json').write_text(json.dumps({'trials':entries}))
    def test_known_contribution_replayed(self):
        before=self.summaries[0].read_bytes();r=audit(self.root,Path(self.temp.name)/'audit')
        self.assertEqual(r['overall'],'pass');self.assertEqual(r['formal'],8);self.assertEqual(r['new_solver_calls'],0)
        self.assertEqual(before,self.summaries[0].read_bytes())
    def test_wrong_formal_denominator_fails(self):
        p=self.summaries[0];s=json.loads(p.read_text());s['diagnostics']['estimation_draws_evaluated']=2;p.write_text(json.dumps(s))
        r=audit(self.root,Path(self.temp.name)/'audit');self.assertEqual(r['overall'],'fail')
    def test_wrong_estimate_fails(self):
        p=self.summaries[0];s=json.loads(p.read_text());s['pfail_estimate']=.99;p.write_text(json.dumps(s))
        self.assertEqual(audit(self.root,Path(self.temp.name)/'audit')['overall'],'fail')
    def test_reject_output_inside_input(self):
        with self.assertRaises(ValueError):audit(self.root,self.root/'audit')
if __name__=='__main__':unittest.main()
