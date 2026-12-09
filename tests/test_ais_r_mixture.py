import json, math, unittest
import numpy as np
from scipy.special import logsumexp
from scipy.stats import norm
from test_paper_methods import RestoredMethodTests
from yield_estimation.model_lib.paper_common import systematic_resample
from yield_estimation.model_lib.paper_settings import normalize_paper_settings

class AISMixtureTests(unittest.TestCase):
    setUp = RestoredMethodTests.setUp
    run_case = RestoredMethodTests.run_case
    # Select only these methods when invoking this suite; inherited baselines run separately.
    def test_mixture_production_quota_density_update_and_denominator(self):
        settings=dict(method='r_mixture',centers=128,sphere_batch=128,formal_batch=640,
                      gaussian_per_center=4,target_per_round=128,gaussian_std_scale=.5)
        a,b,t=self.run_case('ais',budget=2560,settings=settings)
        self.assertEqual(len(a.estimation_records),2)
        self.assertEqual(a.phase_samples,dict(initialization=1152,recheck=128,estimation=1280))
        all_contributions=[]
        for r in a.estimation_records:
            snap=json.loads(r['proposal_json']);centers=np.array(snap['centers_z'])
            np.testing.assert_array_equal(snap['covariance_z'],np.eye(18)*.25)
            self.assertEqual(snap['samples_per_kernel'],4);self.assertEqual(snap['target_samples'],128)
            self.assertEqual(int(r['from_target'].sum()),128)
            x=r['samples'];lf=norm.logpdf(x,loc=t.means,scale=t.sigma).sum(axis=1)
            lf-=norm.logcdf(t.means[1::3]/t.sigma[1::3]).sum()
            lf[(x[:,1::3]<=0).any(axis=1)]=-np.inf
            terms=[norm.logpdf(x,loc=t.means+t.sigma*c,scale=t.sigma*.5).sum(axis=1)-math.log(128)+math.log(.8) for c in centers]
            expected=logsumexp(np.vstack([*terms,lf+math.log(.2)]),axis=0)
            np.testing.assert_allclose(r['log_g'],expected,atol=3e-12,rtol=0)
            self.assertLessEqual(float(np.max(r['log_f']-r['log_g'])),math.log(5)+1e-12)
            all_contributions.extend(np.exp(lf-expected)*r['indicator'])
        formal=[r for r in a.paper_runtime.trace if r['event']=='formal']
        for r in formal:self.assertEqual(r['component_counts'],[128]+[4]*128)
        self.assertEqual(a.last_estimate['formal_samples'],1280)
        self.assertAlmostEqual(a.last_estimate['pfail'],math.fsum(all_contributions)/1280,places=12)
        updates=[r for r in a.paper_runtime.trace if r['event']=='mixture_diagnostics']
        self.assertEqual(len(updates),2);self.assertTrue(all(r['unique_centers']<=128 for r in updates))
        c,d,u=self.run_case('ais',budget=2559,settings=settings)
        self.assertEqual(c.phase_samples['estimation'],640)
        self.assertEqual(c.last_estimate['formal_samples'],640)
        self.assertEqual(c.submitted_samples,1920)

    def test_systematic_positions_and_variant_configuration(self):
        class Fixed:
            def random(self):return .5
        np.testing.assert_array_equal(systematic_resample([.1,.2,.7],10,Fixed()),[0,1,1,2,2,2,2,2,2,2])
        config=dict(method='r_mixture',centers=128,formal_batch=640)
        self.assertEqual(normalize_paper_settings('ais',config)['gaussian_std_scale'],.5)
        with self.assertRaises(ValueError):normalize_paper_settings('ais',dict(config,formal_batch=512))
        with self.assertRaises(ValueError):normalize_paper_settings('ais',dict(config,gaussian_std_scale=0))
        with self.assertRaises(ValueError):normalize_paper_settings('ais',dict(centers=128,formal_batch=640))
