import csv
from pathlib import Path
from statistics import NormalDist
import tempfile
import unittest
from workbench.core.run_unit import assess_backend

class MCReplayTests(unittest.TestCase):
    def test_nearby_wrong_summary_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);batch=root/'sim'/'0';batch.mkdir(parents=True)
            with (batch/'samples.csv').open('w',newline='') as f:
                w=csv.DictWriter(f,fieldnames=['status','value']);w.writeheader()
                w.writerows([dict(status='ok',value=v) for v in [1.,0.,0.,0.]])
            request=dict(algorithm='MC',budget=4,backend='analytic',model=dict(threshold=NormalDist().inv_cdf(.75),failure_direction='greater'))
            result=dict(samples_used=4,charged_calls=4,status='ok',failure_probability=.26,standard_error=.01)
            checks,_=assess_backend(request,root,result)
            states={c['id']:c['status'] for c in checks}
            self.assertEqual(states['statistics.known_answer'],'pass')
            self.assertEqual(states['statistics.mc_replay'],'fail')
            result['failure_probability']=.25
            checks,_=assess_backend(request,root,result)
            self.assertEqual({c['id']:c['status'] for c in checks}['statistics.mc_replay'],'pass')
            result['charged_calls']=0
            checks,_=assess_backend(request,root,result)
            self.assertEqual({c['id']:c['status'] for c in checks}['budget.recorded_cost'],'fail')
if __name__=='__main__':unittest.main()
