"""Current five-file configuration and production MNIS statistical contracts."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from scipy.special import logsumexp
from scipy.stats import norm

from yield_estimation.evaluation.algorithm_config import normalize_parameters, execution_settings
from yield_estimation.evaluation.experiment import normalize_experiment, child_configs
from yield_estimation.evaluation.research_settings import normalize_estimator
from yield_estimation.evaluation.diagnostics import weight_summary
from test_paper_methods import make_algorithm, working_directory, MEANS, AnalyticBench
from yield_estimation.evaluation.common import IndependentProcess
from yield_estimation.evaluation import mnis_run, adaptive_run


class CurrentConfigurationTests(unittest.TestCase):
    def test_five_defaults_and_resolved_roundtrip(self):
        path=Path(__file__).resolve().parents[1]/'docs/research/algorithm_configuration/comparison.json'
        config=normalize_experiment(path)
        self.assertEqual(normalize_experiment(config),config)
        self.assertEqual([p['algorithm'] for p in config['estimators']],['mc','mnis','ais','acs','hscs'])
        for p in config['estimators']:
            self.assertEqual(p['configuration_name'],'默认配置')
            self.assertEqual(p['parameters'],normalize_parameters(p['algorithm'],{}))
        self.assertEqual(config['estimators'][2]['estimation_batch'],640)
        self.assertEqual(config['estimators'][3]['estimation_batch'],640)

    def test_forbidden_workflow_overrides_and_name(self):
        for name in ('mc','mnis','ais','acs','hscs'):
            for field in ('method','initialization','variation'):
                with self.assertRaises(ValueError):normalize_parameters(name,{field:'sphere'})
        p=normalize_estimator(dict(id='custom',algorithm='mnis',configuration_name='中心保留三成',
                                  parameters={'center_blend':.3}),Path.cwd(),10000)
        self.assertEqual(p['paper_settings']['center_blend'],.3)
        with self.assertRaises(ValueError):normalize_parameters('mnis',{'center_blend':1.2})
        with self.assertRaises(ValueError):normalize_parameters('ais',{'centers':True})
        changed=deepcopy(p);changed['paper_settings']['center_blend']=.8
        with self.assertRaisesRegex(ValueError,'conflicts'):normalize_estimator(changed,Path.cwd(),10000)

    def test_tiny_mnis_all_target_quota_rejected_during_validation(self):
        with self.assertRaisesRegex(ValueError,'Gaussian'):
            normalize_estimator(dict(id='tiny',algorithm='mnis',parameters={'target_fraction':.9}),Path.cwd(),2)
        self.assertEqual(normalize_estimator(dict(id='tiny',algorithm='mnis',parameters={}),Path.cwd(),2)['parameters']['target_fraction'],.2)

    def test_historical_explicit_settings_not_upgraded(self):
        for name in ('ais','acs','hscs','mnis'):
            raw=dict(id='old-'+name,algorithm=name,mode='variant',paper_settings={})
            value=normalize_estimator(raw,Path.cwd(),4096)
            self.assertNotIn('parameters',value)
            self.assertNotIn('configuration_name',value)
            self.assertEqual(normalize_estimator(value,Path.cwd(),4096),value)
            self.assertNotIn('method',value['paper_settings'])

    def test_mc_batch_is_per_configuration(self):
        path=Path(__file__).resolve().parents[1]/'docs/research/algorithm_configuration/comparison.json'
        raw=json.loads(path.read_text());raw['estimators']=raw['estimators'][:1]
        raw['estimators'][0]['parameters']={'batch_size':17}
        _,_,child=next(child_configs(normalize_experiment(raw)))
        self.assertEqual(child['batch_size'],17)

    def run_mnis(self, budget=500, settings=None, bench_class=AnalyticBench):
        a,b,t=make_algorithm('mnis',settings={'candidate_count':256},bench_class=bench_class)
        a.paper_settings=execution_settings('mnis',normalize_parameters('mnis',settings or {}))
        with tempfile.TemporaryDirectory() as d,working_directory(d),patch('subprocess.Popen',side_effect=AssertionError('No solver')):
            a.start_estimate(budget,strict_budget=True)
        return a,b,t

    def test_mnis_pilot_and_mixture_counted_once_independent_density(self):
        a,b,t=self.run_mnis()
        self.assertEqual(a.phase_samples,dict(initialization=200,estimation=300))
        self.assertEqual(sum(c['count'] for c in b.calls),500)
        self.assertTrue(a.estimate_ready)
        self.assertEqual(a.last_estimate['formal_samples'],300)
        self.assertEqual(a.last_estimate['contributing_samples'],500)
        records=a.estimation_records
        total=0
        for r in records:
            x=r['samples']
            lf=norm.logpdf(x,loc=t.means,scale=t.sigma).sum(1)-norm.logcdf(t.means[1::3]/t.sigma[1::3]).sum()
            if r['stage']=='pilot':
                lg=lf
            else:
                p=json.loads(r['proposal_json']); center=t.means+t.sigma*np.array(p['centers_z'])[0]
                lq=norm.logpdf(x,loc=center,scale=t.sigma).sum(1)
                lg=np.logaddexp(np.log(.8)+lq,np.log(.2)+lf)
            np.testing.assert_allclose(r['log_f'],lf,atol=3e-12,rtol=0)
            np.testing.assert_allclose(r['log_g'],lg,atol=3e-12,rtol=0)
            total+=np.sum(np.exp(lf-lg)*r['indicator'])
        self.assertAlmostEqual(a.last_estimate['pfail'],total/500,places=12)
        self.assertAlmostEqual(weight_summary(records)['log_domain_pfail'],total/500,places=12)

    def test_no_failure_uses_disclosed_fallback_and_full_budget(self):
        class Passing(AnalyticBench):
            def __init__(self,target):super().__init__(target,radius=100)
        a,_,_=self.run_mnis(budget=9,bench_class=Passing)
        event=next(e for e in a.paper_runtime.trace if e['event']=='center')
        self.assertEqual(event['selection_rule'],'worst_observed_pilot_no_failure')
        self.assertEqual(a.last_estimate['pfail'],0)
        self.assertEqual(a.submitted_samples,9)

    def test_interrupted_formal_quota_is_not_published(self):
        class Broken(AnalyticBench):
            def run_mc_simulation(self,**kw):
                if len(self.calls)==1:raise RuntimeError('saved failure fixture')
                return super().run_mc_simulation(**kw)
        a,b,t=make_algorithm('mnis',settings={'candidate_count':256},bench_class=Broken)
        a.paper_settings=execution_settings('mnis',normalize_parameters('mnis',{}))
        with tempfile.TemporaryDirectory() as d,working_directory(d):
            with self.assertRaises(RuntimeError):a.start_estimate(500,strict_budget=True)
        self.assertFalse(a.estimate_ready)
        self.assertIsNone(a.last_estimate)

    def test_current_profiles_through_public_run_summaries(self):
        """Real initialization/selection/update loops, substituting only circuit answers."""
        def build(config,options,output,summary):
            t=IndependentProcess(MEANS.copy(),.05,config['seed'])
            summary.update(resolved_circuit=options,model_sha256='analytic-fixture',driver_sizes={},
                           timing={},interconnect={},equivalent={},bitcell_parameter_order=list(range(18)))
            return MEANS.copy(),t,AnalyticBench(t)
        class Recorder:
            def __init__(self,bench,output,config):
                self.bench=bench
                self.submitted=self.returned=self.margin_failures=0
                self.functional_failures=self.timing_failures=0
                self.evidence_recording_errors=[]
            def run_mc_simulation(self,**kw):
                self.submitted+=kw['mc_runs'];result=self.bench.run_mc_simulation(**kw)
                self.returned+=len(result[0]);self.margin_failures+=int((result[0]<.32765).sum())
                return result
        template=Path(__file__).resolve().parents[1]/'docs/research/algorithm_configuration/comparison.json'
        raw=json.loads(template.read_text());raw['seeds']=[2026112801]
        raw['budget_per_algorithm']=raw['max_algorithm_draws']=3000
        normalized=normalize_experiment(raw)
        with tempfile.TemporaryDirectory() as directory:
            for profile,seed,child in child_configs(normalized):
                name=profile['algorithm']
                if name=='mc':continue
                module=mnis_run if name=='mnis' else adaptive_run
                output=Path(directory)/name
                with patch.object(module,'build_evaluation_case',side_effect=build), \
                     patch.object(module,'RecordedAccessTestbench',Recorder), \
                     patch.object(module.shutil,'which',return_value='/fixture/Xyce'), \
                     patch.object(module,'xyce_fingerprint',return_value={'xyce_version':'fixture'}), \
                     patch.object(module,'source_revision',return_value=('fixture',False)):
                    args={} if name=='mnis' else {'algorithm_name':name}
                    code=module.run(child,output,initial_batch=profile['initial_batch'],
                                    initial_failures=profile['initial_failures'],
                                    estimation_batch=profile['estimation_batch'],**args)
                self.assertEqual(code,0,name)
                summary=json.loads((output/'run_summary.json').read_text())
                self.assertIsNotNone(summary['pfail_estimate'],(name,summary.get('detail')))
                self.assertEqual(summary['display_name'],name.upper()+' · 默认配置')
                self.assertEqual(summary['resolved_parameters'],profile['parameters'])
                self.assertLessEqual(summary['algorithm_requested_samples'],3000)
                if name=='mnis':
                    self.assertEqual(summary['diagnostics']['pilot_draws_evaluated'],1200)
                    self.assertEqual(summary['diagnostics']['estimation_draws_evaluated'],1800)
                    self.assertEqual(summary['contributing_samples'],3000)
                    self.assertEqual(summary['target_mixture_draws'],360)

if __name__=='__main__':unittest.main()
