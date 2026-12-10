import json,math,unittest
from unittest.mock import patch
import numpy as np
from scipy.special import logsumexp
from scipy.stats import norm
import test_paper_methods as baseline
MEANS=baseline.MEANS
from yield_estimation.evaluation.run import IndependentProcess
from yield_estimation.model_lib.paper_common import balanced_failure_pool,WeightedQuotaGaussianProposal
from yield_estimation.model_lib.paper_settings import normalize_paper_settings

class ACSBalancedTests(unittest.TestCase):
    setUp=baseline.RestoredMethodTests.setUp
    run_case=baseline.RestoredMethodTests.run_case
    def test_unbalanced_clusters_caps_history_and_sampling(self):
        t=IndependentProcess(MEANS,.05,17);rng=np.random.default_rng(1)
        z=rng.normal(size=(25,18));z[0]*=.01
        x=t.means+t.sigma*z
        def clusters(points,*args):
            return dict(labels=np.r_[np.zeros(20,dtype=int),np.ones(len(points)-20,dtype=int)],starts_executed=5,chosen_start=0)
        with patch('yield_estimation.model_lib.paper_common.spherical_clusters',side_effect=clusters):
            p,w,g,info=balanced_failure_pool(t,x[:21],np.vstack([x[21:],x[:2]]),8,16,5,rng)
        np.testing.assert_allclose(np.bincount(g,weights=w),[.5,.5],atol=1e-14)
        self.assertEqual(len(p),21);self.assertEqual(info['candidate_count'],25)
        self.assertLessEqual(max(info['retained_per_cluster']),16)
        self.assertGreater(info['retained_old'],0);self.assertFalse(info['old_contributions_recounted'])
        prop=WeightedQuotaGaussianProposal(t,(p-t.means)/t.sigma,w,512,128)
        # Exact RNG reconstruction checks actual nonuniform choice, not equal per-kernel quota.
        expected=np.random.default_rng(77).choice(len(w),512,p=w)
        draws=prop.sample(640,np.random.default_rng(77))
        np.testing.assert_array_equal(prop.last_component_labels[:512]-1,expected)
        self.assertEqual(prop.last_target_mask.sum(),128)
        lf=norm.logpdf(draws,loc=t.means,scale=t.sigma).sum(1)-norm.logcdf(t.means[1::3]/t.sigma[1::3]).sum()
        lf[(draws[:,1::3]<=0).any(1)]=-np.inf
        terms=[norm.logpdf(draws,loc=c,scale=t.sigma).sum(1)+math.log(v)+math.log(.8) for c,v in zip(p,w)]
        lg=logsumexp(np.vstack([*terms,lf+math.log(.2)]),axis=0)
        np.testing.assert_allclose(prop.log_pdf(draws),lg,atol=3e-12,rtol=0)
        self.assertLessEqual(np.exp(lf-lg).max(),5+1e-12)
        # An empty new batch keeps historical points rather than losing the proposal.
        retained,_,_,meta=balanced_failure_pool(t,p,np.empty((0,18)),8,16,5,rng)
        self.assertGreater(len(retained),0);self.assertEqual(meta['selected_new'],0)

    def test_production_two_rounds_density_denominator_and_budget(self):
        settings=dict(method='balanced_mixture',centers=128,formal_batch=640)
        a,b,t=self.run_case('acs',budget=2560,settings=settings)
        self.assertEqual(a.phase_samples,dict(initialization=1152,recheck=128,estimation=1280))
        total=0
        for rec in a.estimation_records:
            s=json.loads(rec['proposal_json']);x=rec['samples'];centers=t.means+t.sigma*np.array(s['centers_z'])
            self.assertEqual(s['covariance_z'],'identity');self.assertEqual(rec['from_target'].sum(),128)
            lf=norm.logpdf(x,loc=t.means,scale=t.sigma).sum(1)-norm.logcdf(t.means[1::3]/t.sigma[1::3]).sum()
            lf[(x[:,1::3]<=0).any(1)]=-np.inf
            lg=logsumexp(np.vstack([*[norm.logpdf(x,loc=c,scale=t.sigma).sum(1)+math.log(w)+math.log(.8) for c,w in zip(centers,s['weights'])],lf+math.log(.2)]),axis=0)
            np.testing.assert_allclose(rec['log_g'],lg,atol=3e-12,rtol=0)
            total+=np.sum(np.exp(lf-lg)*rec['indicator'])
        self.assertAlmostEqual(a.last_estimate['pfail'],total/1280,places=12)
        self.assertEqual(a.last_estimate['formal_samples'],1280)
        trace=a.paper_runtime.trace
        for e in trace:
            if e['event']=='balanced_sampling':
                self.assertEqual(sum(e['gaussian_per_cluster']),512)
                np.testing.assert_allclose(e['cluster_mass'],np.ones(e['cluster_count'])/e['cluster_count'],atol=1e-14)
        aa,bb,tt=self.run_case('acs',budget=2559,settings=settings)
        self.assertEqual(aa.last_estimate['formal_samples'],640)
        self.assertEqual(aa.submitted_samples,1920)
        with self.assertRaises(ValueError):normalize_paper_settings('acs',dict(settings,formal_batch=512))
