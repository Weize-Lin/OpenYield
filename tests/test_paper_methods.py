"""Public CPU checks through the production algorithm start_estimate methods.

Only circuit measurement is replaced. No Xyce process, supplied good centers,
extra target mixture, or replacement of algorithm initialization/update loops.
"""
import contextlib
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np
from scipy.special import logsumexp
from scipy.stats import multivariate_normal, norm, chi2

from yield_estimation.evaluation.run import IndependentProcess
from yield_estimation.evaluation.research_settings import normalize_estimator
from yield_estimation.evaluation.research import InitializationInsufficient
from yield_estimation.evaluation.experiment import normalize_experiment,child_configs
from yield_estimation.evaluation import adaptive_run,mnis_run
from yield_estimation.model_lib.MNIS import MNIS
from yield_estimation.model_lib.AIS import AIS
from yield_estimation.model_lib.ACS import ACS
from yield_estimation.model_lib.HSCS import HSCS
from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
from yield_estimation.model_lib.paper_common import (
    GaussianProposal, configure_paper_run, cone_directions, spherical_clusters,
)
from yield_estimation.model_lib.paper_settings import normalize_paper_settings


MEANS=np.array([.4106,.045,-.13,.4106,.045,-.13,.4106,.045,-.13,
                -.3842,.02,-.126,.4106,.045,-.13,-.3842,.02,-.126])


class AnalyticBench:
    def __init__(self, target, radius=4.75):
        self.target,self.radius=target,radius
        self.calls=[]
    def run_mc_simulation(self,**kwargs):
        x=np.asarray(kwargs['vars'])
        z=(x-self.target.means)/self.target.sigma
        failed=np.linalg.norm(z,axis=1)>self.radius
        self.calls.append(dict(operation=kwargs['operation'],target=(kwargs['target_row'],kwargs['target_col']),
                               count=len(x),samples=x.copy(),failed=failed.copy()))
        return np.where(failed,.30,.36).reshape(-1,1),None,None,None


@contextlib.contextmanager
def working_directory(path):
    previous=Path.cwd();os.chdir(path)
    try:yield
    finally:os.chdir(previous)


def make_algorithm(name,seed=2026112801,settings=None,bench_class=AnalyticBench):
    target=IndependentProcess(MEANS.copy(),.05,seed)
    bench=bench_class(target)
    bounds=np.vstack([MEANS+8*target.sigma,MEANS-8*target.sigma])
    if name=='mnis':
        algorithm=MNIS(bench,target,18,MEANS,.01,1,128,64,10,.24,1,seed,
                       IS_bound_on=False,target=(0,0),operation='hold_snm',initialization_bounds=bounds)
    elif name=='ais':
        algorithm=AIS(target,bench,1,False,18,initial_failed_data_num=32,sample_num_each_sphere=128,
                      seed=seed,initialization_bounds=bounds)
    elif name=='acs':
        algorithm=ACS(bench,18,1,False,target,1.,32,128,32,10,seed,initialization_bounds=bounds)
    else:
        algorithm=HSCS(target,bench,MEANS,18,initial_failed_data_num=32,sample_num_each_sphere=128,
                       seed=seed,IS_bound_on=False,num_rows=1,num_cols=1,initialization_bounds=bounds)
    algorithm.operation='hold_snm';algorithm.read_target=(0,0)
    algorithm.indicator=lambda y:np.asarray(y)<.32765
    configure_paper_run(algorithm,normalize_paper_settings(name,dict({'search_rule':'failed_candidates','candidate_count':256} if name=='mnis' else {},**(settings or {}))))
    return algorithm,bench,target


def execute(name,folder,budget=1536,seed=2026112801,settings=None,bench_class=AnalyticBench):
    algorithm,bench,target=make_algorithm(name,seed,settings,bench_class)
    with working_directory(folder),patch('subprocess.Popen',side_effect=AssertionError('No external processes in CPU tests')):
        try:algorithm.start_estimate(budget,strict_budget=True)
        except (AlgorithmBudgetReached,InitializationInsufficient):pass
    return algorithm,bench,target


class RestoredMethodTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)

    def run_case(self,name,**kwargs):
        folder=self.root/(name+str(len(list(self.root.iterdir()))));folder.mkdir()
        return execute(name,folder,**kwargs)

    def test_normalized_settings_keep_existing_mode_and_own_method_batches(self):
        for name in ('mnis','ais','acs','hscs'):
            profile=normalize_estimator(dict(id=name,algorithm=name,mode='variant',paper_settings={}),Path.cwd(),4096)
            self.assertEqual(profile['mode'],'variant')
            self.assertEqual(normalize_estimator(profile,Path.cwd(),4096),profile)
            self.assertNotIn('initialization',profile)
        with self.assertRaises(ValueError):
            normalize_estimator(dict(id='x',algorithm='ais',mode='reference',paper_settings={}),Path.cwd(),4096)
        with self.assertRaises(ValueError):
            normalize_estimator(dict(id='x',algorithm='ais',mode='variant',paper_settings={},proposal={}),Path.cwd(),4096)

    def test_gaussian_and_exact_target_mixture_density_independently(self):
        target=IndependentProcess(MEANS.copy(),.05,3)
        centers=np.array([[.1]*18,[-.2]*18])
        proposal=GaussianProposal(target,centers,[.3,.7],.1)
        x=proposal.sample(83,np.random.default_rng(11))
        target_terms=norm.logpdf(x,loc=MEANS,scale=target.sigma)
        target_terms[:,1::3]-=norm.logcdf(MEANS[1::3]/target.sigma[1::3])
        target_log=target_terms.sum(axis=1)
        target_log[(x[:,1::3]<=0).any(axis=1)]=-np.inf
        kernels=[multivariate_normal.logpdf(x,mean=MEANS+target.sigma*c,cov=np.diag(target.sigma**2))
                 +math.log(w)+math.log(.9) for c,w in zip(centers,[.3,.7])]
        expected=logsumexp(np.vstack([target_log+math.log(.1),*kernels]),axis=0)
        np.testing.assert_allclose(proposal.log_pdf(x),expected,atol=3e-12,rtol=0)
        self.assertTrue(np.all(target_log-proposal.log_pdf(x)<=math.log(10)+1e-12))

    def test_cone_sampling_has_requested_radius_and_selected_direction(self):
        rng=np.random.default_rng(7);axis=np.eye(18)[0]
        d=cone_directions(200,axis,.7,rng)
        np.testing.assert_allclose(np.linalg.norm(d,axis=1),1.,atol=1e-14)
        self.assertTrue((d@axis>=.7-1e-14).all())
        for radius in (1.,2.5,4.):
            np.testing.assert_allclose(np.linalg.norm(radius*d,axis=1),radius,atol=1e-13)

    def test_spherical_clustering_really_runs_all_starts(self):
        points=np.vstack([np.eye(18)[0]*2,-np.eye(18)[0]*3,np.eye(18)[0]*4,-np.eye(18)[0]*5])
        got=spherical_clusters(points,np.array([0.,-1.,-2.,-3.]),2,5,np.random.default_rng(17))
        self.assertEqual(got['starts_executed'],5)
        self.assertEqual(len(np.unique(got['labels'])),2)
        self.assertEqual(got['labels'][0],got['labels'][2])
        self.assertEqual(got['labels'][1],got['labels'][3])

    def test_mnis_uses_all_candidates_and_independent_minimum_norm(self):
        a,b,t=self.run_case('mnis',budget=400,settings={'candidate_count':256})
        init=a.paper_runtime.trace
        physical=b.calls[0]['samples'];failed=b.calls[0]['failed']
        chosen=np.flatnonzero(failed)[np.linalg.norm((physical[failed]-MEANS)/t.sigma,axis=1).argmin()]
        center=next(r for r in init if r['event']=='center')
        self.assertEqual(center['candidate'],chosen)
        self.assertEqual(b.calls[0]['count'],256)
        np.testing.assert_array_equal(b.calls[1]['samples'],physical[[chosen]])
        self.assertEqual(a.phase_samples['estimation'],128)
        self.assertEqual(a.submitted_samples,385)

    def test_ais_two_rounds_change_centers_and_use_each_kernel(self):
        a,b,t=self.run_case('ais',budget=1600)
        records=a.estimation_records
        self.assertGreaterEqual(len(records),2)
        proposals=[json.loads(r['proposal_json']) for r in records]
        self.assertFalse(np.array_equal(proposals[0]['centers_z'],proposals[1]['centers_z']))
        formal=[r for r in a.paper_runtime.trace if r['event']=='formal']
        for batch in formal:self.assertEqual(batch['component_counts'],[1]*32)
        updates=[r for r in a.paper_runtime.trace if r['event']=='resampling']
        self.assertTrue(updates[0]['actual_center_change'])
        self.assertFalse(updates[0]['old_contributions_recounted'])

    def test_acs_groups_density_weights_and_keeps_old_contributions_once(self):
        a,b,t=self.run_case('acs',budget=1600)
        groups=[r for r in a.paper_runtime.trace if r['event']=='clustering']
        self.assertGreaterEqual(len(groups),2)
        for group in groups:self.assertEqual(group['starts_executed'],5)
        proposal=json.loads(a.estimation_records[0]['proposal_json'])
        x=MEANS+t.sigma*np.array(proposal['centers_z'])
        expected=norm.logpdf(x,loc=MEANS,scale=t.sigma).sum(axis=1)
        expected=np.exp(expected-logsumexp(expected))
        np.testing.assert_allclose(proposal['weights'],expected,atol=1e-13)
        first=a.estimation_records[0]
        expected=first['samples'][first['support'] & first['indicator']]
        second=json.loads(a.estimation_records[1]['proposal_json'])
        np.testing.assert_array_equal(MEANS+t.sigma*np.array(second['centers_z']),expected)
        self.assertTrue(all(not x['old_centers_retained'] for x in a.paper_runtime.trace if x['event']=='pool_update'))

    def test_all_methods_independent_density_contributions_and_cost(self):
        for name in ('mnis','ais','acs','hscs'):
            with self.subTest(name=name):
                a,b,t=self.run_case(name,budget=4096)
                self.assertGreater(len(a.estimation_records),0)
                independent=[]
                for r in a.estimation_records:
                    p=json.loads(r['proposal_json']);terms=[]
                    for c,w in zip(p['centers_z'],p['weights']):
                        terms.append(multivariate_normal.logpdf(r['samples'],mean=MEANS+t.sigma*c,cov=np.diag(t.sigma**2))
                                     +math.log(w)+math.log1p(-p['target_fraction']))
                    lf=norm.logpdf(r['samples'],loc=MEANS,scale=t.sigma)
                    lf[:,1::3]-=norm.logcdf(MEANS[1::3]/t.sigma[1::3])
                    lf=lf.sum(axis=1);lf[~r['support']]=-np.inf
                    if p['target_fraction']:terms.append(lf+math.log(p['target_fraction']))
                    lg=logsumexp(np.vstack(terms),axis=0)
                    np.testing.assert_allclose(r['log_f'],lf,atol=3e-12,rtol=0)
                    np.testing.assert_allclose(r['log_g'],lg,atol=4e-12,rtol=0)
                    independent.extend(np.where(r['indicator'],lf-lg,-np.inf))
                formal=sum(len(r['samples']) for r in a.estimation_records)
                expected=float(np.exp(logsumexp(independent)-math.log(formal)))
                self.assertAlmostEqual(a.last_estimate['pfail'],expected,places=12)
                self.assertEqual(a.last_estimate['formal_samples'],formal)
                self.assertEqual(sum(a.phase_samples.values()),a.submitted_samples)
                self.assertLessEqual(a.submitted_samples,4096)
                self.assertEqual(sum(c['count'] for c in b.calls),a.returned_samples)
                self.assertTrue(all(c['operation']=='hold_snm' and c['target']==(0,0) for c in b.calls))

    def test_exact_and_rejected_next_whole_batch(self):
        for budget in (385,386):
            a,b,t=self.run_case('mnis',budget=budget)
            self.assertEqual(a.submitted_samples,385)
            self.assertEqual(sum(len(r['samples']) for r in a.estimation_records),128)
            self.assertTrue(all(r['status']=='evaluated' for r in a.estimation_records))
            self.assertEqual(a.paper_runtime.trace[-1]['event'],'stop')

    def test_insufficient_initialization_is_not_zero_estimate(self):
        class NoFailures(AnalyticBench):
            def __init__(self,target):super().__init__(target,radius=1e6)
        for name in ('mnis','ais','acs','hscs'):
            a,b,t=self.run_case(name,budget=2048,bench_class=NoFailures,
                               settings={} if name=='mnis' else {'radii':[1.,2.]})
            self.assertIsNone(a.last_estimate)
            self.assertFalse(a.estimation_records)

    def test_solver_error_retains_submitted_inputs_and_unresolved_batch(self):
        class Broken(AnalyticBench):
            def run_mc_simulation(self,**kwargs):raise RuntimeError('analytic solver fixture failure')
        folder=self.root/'broken';folder.mkdir()
        a,b,t=make_algorithm('mnis',bench_class=Broken)
        with working_directory(folder),self.assertRaisesRegex(RuntimeError,'analytic solver fixture failure'):
            a.start_estimate(2048,strict_budget=True)
        self.assertEqual(a.submitted_samples,256)
        self.assertEqual(a.request_records[0]['status'],'unresolved')
        self.assertTrue((folder/'paper_request_0000.npz').exists())
        self.assertIsNone(a.last_estimate)

    def test_hscs_uses_own_cluster_upper_bound_and_real_cone_geometry(self):
        a,b,t=self.run_case('hscs',budget=4096)
        searches=[r for r in a.paper_runtime.trace if r['event']=='cone_search']
        self.assertGreater(len(searches),0)
        for search in searches:
            z=np.array(search['samples_z']);axis=a.centroids[search['cluster']]
            np.testing.assert_allclose(np.linalg.norm(z,axis=1),search['radius'],atol=1e-12)
            self.assertTrue(((z@axis)/search['radius']>=search['minimum_cosine']-1e-12).all())
        for record in a.estimation_records:
            p=json.loads(record['proposal_json'])
            self.assertEqual(p['target_component'],'exact_configured_target')
            self.assertTrue((record['log_f']-record['log_g']<=math.log(10)+1e-12).all())

    def test_hscs_production_known_answer_in_actual_18d_units(self):
        # No configured good center. Real hyperspherical initialization, grouping,
        # cone search, recheck and original HSCS alpha=.1 all remain active.
        estimates=[];counts=[]
        truth=float(chi2.sf(4.75**2,18))
        truncation_bound=6*norm.cdf(-20)/(1-6*norm.cdf(-20))
        self.assertLess(truncation_bound,1e-85)
        for seed in range(2026112801,2026112806):
            a,b,t=self.run_case('hscs',budget=4096,seed=seed)
            self.assertIsNotNone(a.last_estimate)
            estimates.append(a.last_estimate['pfail'])
            counts.append(a.last_estimate['formal_samples'])
        # Independent bounded-contribution error scale: 0<=I*f/g<=10.
        # This checks this known-answer case, not global algorithm accuracy.
        bound=5*math.sqrt(sum(10*truth/n for n in counts))/len(estimates)
        self.assertLess(abs(np.mean(estimates)-truth),bound)
        print('KNOWN_ANSWER_18D',json.dumps(dict(truth=truth,positive_u0_truth_error_bound=truncation_bound,
              seeds=list(range(2026112801,2026112806)),estimates=estimates,mean=float(np.mean(estimates)),
              absolute_error=float(abs(np.mean(estimates)-truth)),comparison_bound=bound)))

    def test_calibrated_mnis_pilots_select_minimum_of_actual_reasonable_shifts(self):
        class OneSide(AnalyticBench):
            def run_mc_simulation(self,**kwargs):
                x=np.asarray(kwargs['vars']);failed=(x[:,0]-MEANS[0])/self.target.sigma[0]>1.5
                self.calls.append(dict(count=len(x),samples=x.copy(),failed=failed.copy()))
                return np.where(failed,.30,.36),None,None,None
        settings=dict(search_rule='calibrated_shifts',candidate_count=32)
        a,b,t=self.run_case('mnis',budget=4096,settings=settings,bench_class=OneSide)
        calibrations=[x for x in a.paper_runtime.trace if x['event']=='shift_calibration']
        self.assertEqual(len(calibrations),32)
        self.assertEqual(a.phase_samples['initialization'],3200)
        eligible=[]
        for i,(event,call) in enumerate(zip(calibrations,b.calls)):
            self.assertEqual(call['count'],100)
            rate=float(((call['samples'][:,0]-MEANS[0])/t.sigma[0]>1.5).mean())
            self.assertEqual(event['pilot_failure_fraction'],rate)
            self.assertEqual(event['reasonable'],.4<=rate<=.6)
            if .4<=rate<=.6:eligible.append(event)
        self.assertTrue(eligible)
        chosen=min(eligible,key=lambda x:np.linalg.norm(x['shift_z']))
        center=next(x for x in a.paper_runtime.trace if x['event']=='center')
        self.assertEqual(center['candidate'],chosen['candidate'])
        self.assertEqual(a.last_estimate['formal_samples'],832)
        self.assertEqual(a.submitted_samples,4033)
        self.assertEqual(a.paper_runtime.basis,'Dolecek2008_III_calibrated_minimum_norm')
        self.assertEqual(a.phase_samples['recheck'],1)

    def test_calibration_without_reasonable_shift_is_no_estimate(self):
        class AllPass(AnalyticBench):
            def __init__(self,target):super().__init__(target,radius=1e6)
        a,b,t=self.run_case('mnis',budget=4096,settings=dict(search_rule='calibrated_shifts',candidate_count=32),bench_class=AllPass)
        self.assertIsNone(a.last_estimate)
        self.assertEqual(a.submitted_samples,3200)
        self.assertEqual(a.paper_runtime.trace[-1]['reason'],'no_shift_passed_probability_half_calibration')

    def test_zero_target_formal_rows_count_without_circuit_labels(self):
        from yield_estimation.model_lib.paper_common import PaperRuntime
        a,b,t=make_algorithm('mnis')
        center=np.zeros((1,18));center[0,1]=-25.
        with working_directory(self.root):
            runtime=PaperRuntime(a,100,'mnis',a.paper_settings,'CPU support test')
            record=runtime.formal(GaussianProposal(t,center),64)
        unsupported=~record['support']
        self.assertGreater(int(unsupported.sum()),60)
        self.assertTrue(np.isnan(record['delays'][unsupported]).all())
        self.assertTrue((record['log_f'][unsupported]==-np.inf).all())
        self.assertEqual(a.last_estimate['formal_samples'],64)
        self.assertEqual(a.returned_samples,int(record['support'].sum()))
        self.assertEqual(a.zero_target_samples,int(unsupported.sum()))

    def test_hscs_axis_recheck_pass_is_preserved_without_stopping(self):
        from yield_estimation.model_lib.paper_common import PaperRuntime
        class AllPass(AnalyticBench):
            def __init__(self,target):super().__init__(target,radius=1e6)
        a,b,t=make_algorithm('hscs',bench_class=AllPass)
        with working_directory(self.root):
            runtime=PaperRuntime(a,100,'hscs',a.paper_settings,'CPU recheck test')
            runtime.recheck(MEANS[None,:],require_failure=False)
        event=runtime.trace[-1]
        self.assertEqual(event['failed'],[False])
        self.assertEqual(a.phase_samples['recheck'],1)
        self.assertEqual(a.request_records[0]['status'],'returned')

    def test_public_configuration_real_factories_and_runner(self):
        for label,name in [('mnis-candidates','mnis'),('mnis-calibrated','mnis'),('ais','ais'),('acs','acs'),('hscs','hscs')]:
            with self.subTest(name=name):
                envelope=normalize_experiment(dict(schema_version=1,
                    experiment=dict(case='sram_6t_hold_snm',corner='TT',vdd=1.,temperature_c=27.,
                                    relative_std=.05,u0_positive=True,batch_size=32,threshold_mv=327.65,
                                    circuit=dict(array=[1,1,False],target=[0,0])),
                    budget_per_algorithm=8192,seeds=[2026112801],
                    estimators=[dict(id=name,algorithm=name,mode='variant',paper_settings=({'search_rule':'failed_candidates','candidate_count':256} if label=='mnis-candidates' else {}))]))
                (profile,seed,config),=child_configs(envelope)
                runner=mnis_run if name=='mnis' else adaptive_run
                original=runner.build_evaluation_case
                calls=[]
                def replace_only_measurements(*args):
                    means,target,bench=original(*args)
                    def measure(*,operation,target_row,target_col,mc_runs,vars,**kwargs):
                        z=(vars-means)/target.sigma
                        failed=(z[:,0]>1.5) if label=='mnis-calibrated' else (np.linalg.norm(z,axis=1)>4.75)
                        calls.append(dict(count=mc_runs,operation=operation,target=(target_row,target_col)))
                        return np.where(failed,.30,.36)
                    bench.run_mc_simulation=measure
                    return means,target,bench
                folder=self.root/('runner-'+label)
                with patch.object(runner,'shutil',SimpleNamespace(which=lambda _: 'analytic-measurements')), \
                     patch.object(runner,'source_revision',return_value=('CPU-measurement-fixture',False)), \
                     patch.object(runner,'xyce_fingerprint',return_value={'solver_evidence':'CPU fixture; no solver'}), \
                     patch.object(runner,'build_evaluation_case',side_effect=replace_only_measurements), \
                     patch('subprocess.Popen',side_effect=AssertionError('No external process')), \
                     contextlib.redirect_stdout(__import__('io').StringIO()):
                    options={} if name=='mnis' else dict(algorithm_name=name)
                    code=runner.run(config,folder,initial_batch=profile['initial_batch'],
                                    initial_failures=profile['initial_failures'],estimation_batch=profile['estimation_batch'],**options)
                summary=json.loads((folder/'run_summary.json').read_text())
                self.assertEqual(code,0,(name,summary.get('detail')))
                self.assertIn('method_basis',summary)
                if label=='mnis-calibrated':
                    self.assertEqual(summary['method_basis'],'Dolecek2008_III_calibrated_minimum_norm')
                    self.assertEqual(summary['phase_samples']['initialization'],3200)
                    self.assertEqual(summary['diagnostics']['estimation_draws_evaluated'],4928)
                self.assertGreater(summary['diagnostics']['estimation_draws_evaluated'],0)
                self.assertEqual(summary['simulator_submitted_samples'],sum(c['count'] for c in calls))
                self.assertEqual(summary['simulator_returned_samples'],sum(c['count'] for c in calls))
                self.assertTrue(all(c['operation']=='hold_snm' and c['target']==(0,0) for c in calls))
                self.assertEqual(summary['research_cost']['initialization_outcome'],'selected')
                self.assertTrue((folder/'initialization.json').is_file())
                self.assertTrue((folder/'estimation_draws.csv').is_file())


if __name__=='__main__':unittest.main(verbosity=2)
