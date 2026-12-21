"""Public offline checks. Analytic answers are SOFTWARE fixtures, never circuit data."""
import contextlib,json,tempfile,unittest,math,hashlib
from pathlib import Path
R=Path(__file__).resolve().parents[2]
from unittest.mock import patch
import numpy as np
from scipy.stats import norm,truncnorm
from scipy.special import logsumexp
from research.surrogate.common import MEANS
from research.surrogate import predict as P
from .common import IndependentProcess
from .algorithm_config import current_profile
from yield_estimation.model_lib.paper_common import PaperRuntime

class AnalyticModel:
    def __init__(self,case):self.case=case;self.calls=0
    def predict(self,x):
        self.calls+=len(x);z=(x-np.asarray(MEANS))/(abs(np.asarray(MEANS))*.05)
        if self.case=='single':v=2-z[:,0]
        elif self.case=='multiple':v=2-abs(z[:,0])
        elif self.case=='nonlinear':v=9-z[:,0]**2-z[:,3]**2
        elif self.case=='rare':v=norm.isf(.001)-z[:,0]
        elif self.case=='zero':v=np.ones(len(x))
        else:v=-np.ones(len(x))
        return 327.65+10*v

def target_log(x,target):
    out=np.zeros(len(x))
    for j,(mu,sig) in enumerate(zip(target.means,target.sigma)):
        out+=(truncnorm.logpdf(x[:,j],-mu/sig,np.inf,loc=mu,scale=sig) if j%3==1 else norm.logpdf(x[:,j],loc=mu,scale=sig))
    return out

class LearningChecks(unittest.TestCase):
    def test_FUSIS_cache_is_execution_parameter_and_preserves_predictions(self):
        from yield_estimation.model_lib.FUSIS import _FailureProbabilitySurrogate,DEFAULT_PARAMETERS,normalize_parameters
        self.assertEqual(DEFAULT_PARAMETERS['svm_cache_mb'],200)
        with self.assertRaises(ValueError):normalize_parameters({'svm_cache_mb':0})
        x=np.random.default_rng(23).normal(size=(80,18));labels=x[:,0]+x[:,3]>0
        predictions=[]
        for cache in (200,8192):
            config=dict(DEFAULT_PARAMETERS,n_dnn_epochs=1,svm_cache_mb=cache)
            learner=_FailureProbabilitySurrogate(47,config);learner.fit(x,labels)
            self.assertEqual(learner._model.cache_size,cache)
            predictions.append(learner.predict_failure_probability(x))
        np.testing.assert_allclose(predictions[0],predictions[1],atol=1e-12,rtol=1e-12)

    def test_scaled_EFIAL_quota_and_independent_density(self):
        from yield_estimation.model_lib.EFIAL import _ScaledQuota
        t=IndependentProcess(np.asarray(MEANS),.05,77);q=_ScaledQuota(t,np.array([[1.]*18,[-1.]*18]),np.array([.3,.7]),512,128);q.std_scale=2.
        x=q.sample(640,np.random.default_rng(3));lf=target_log(x,t);z=(x-t.means)/t.sigma
        lq=logsumexp(np.stack([np.log(w)+norm.logpdf(z,loc=c,scale=2.).sum(axis=1)-np.log(t.sigma).sum() for w,c in zip(q.weights,q.centers_z)]),axis=0)
        expected=np.logaddexp(np.log(.8)+lq,np.log(.2)+lf)
        np.testing.assert_allclose(q.log_pdf(x),expected,atol=1e-10);self.assertEqual(int(q.last_target_mask.sum()),128);self.assertLessEqual(float(np.exp(lf-expected).max()),5+1e-12)
        residual=z[:512]-q.centers_z[q.last_component_labels[:512]-1];self.assertLess(abs(float(residual.var())-4),.3)

    def test_actual_nflows_density_and_physical_Jacobian(self):
        from yield_estimation.model_lib.OPT import _NFlowsProposal,_FlowMixture,DEFAULT_PARAMETERS
        t=IndependentProcess(np.asarray(MEANS),.05,3);s=dict(DEFAULT_PARAMETERS,n_train_epochs=1)
        flow=_NFlowsProposal(np.random.default_rng(5).normal(size=(20,18)),6,s)
        class Runtime:
            target=t;means=t.means;sigma=t.sigma
            def standardized(self,x):return (x-self.means)/self.sigma
            def physical(self,z):return self.means+self.sigma*z
        class Algorithm:model_metrics=dict(prediction_rows=0,prediction_seconds=0.)
        r=Runtime();r.algorithm=Algorithm();q=_FlowMixture(r,flow,.8);x=q.sample(50,np.random.default_rng(8))
        import torch
        with torch.no_grad():
            z=torch.tensor(r.standardized(x),dtype=torch.float32);base,jac=flow._flow._transform(z);lp=flow._flow._distribution.log_prob(base)+jac
        lq=lp.numpy().astype(float)-np.log(t.sigma).sum();lf=target_log(x,t)
        np.testing.assert_allclose(q.log_pdf(x),np.logaddexp(np.log(.8)+lf,np.log(.2)+lq),atol=1e-9);self.assertEqual(int(q.last_target_mask.sum()),40)

    def test_FUSIS_nominal_density_independent_formula_and_actual_chain_settings(self):
        from yield_estimation.model_lib.FUSIS import _MCMCProposal,DEFAULT_PARAMETERS
        from types import SimpleNamespace
        from scipy.special import expit
        t=IndependentProcess(np.asarray(MEANS),.05,43)
        class Runtime:
            target=t;sigma=t.sigma
            algorithm=SimpleNamespace(model_metrics=dict(prediction_rows=0,prediction_seconds=0.))
            def standardized(self,x):return (x-t.means)/t.sigma
        class SoftModel:
            backend='analytic_software_fixture';state_sha='fixture'
            def predict_failure_probability(self,z):return .2+.6*expit(z[:,0])
        r=Runtime();x=t.sample(8);labels=np.arange(8)%2==0;q=_MCMCProposal(r,SoftModel(),x,labels,.5,DEFAULT_PARAMETERS);samples=q.sample(128,np.random.default_rng(29));z=(samples-t.means)/t.sigma
        expected=target_log(samples,t)+np.log(.2+.6*expit(z[:,0]))-np.log(.5)
        np.testing.assert_allclose(q.log_pdf(samples),expected,atol=1e-11);snap=q.snapshot();self.assertEqual(snap['actual_burn_in'],128);self.assertEqual(snap['configured_burn_in'],100);self.assertEqual(snap['density_scope'],'nominal_stationary_target_not_exact_finite_chain_law')

    def test_zero_and_one_class_FUSIS_has_direct_target_weights(self):
        for case,expected in [('zero',0.),('one',1.)]:
            with tempfile.TemporaryDirectory() as tmp:
                model=AnalyticModel(case);p=current_profile(dict(id='f',algorithm='fusis',parameters={}),200)
                r=P.run_one(model,'software_analytic_fixture',p,41,200,Path(tmp)/'run')
                self.assertEqual(r['status'],'complete',r['error']);self.assertEqual(r['estimate'],expected);self.assertEqual(r['algorithm_parameter_queries'],200)
                for file in (Path(tmp)/'run').glob('estimation_*.npz'):
                    with np.load(file) as a:np.testing.assert_array_equal(a['log_f'],a['log_g'])

    def test_three_algorithms_execute_real_paths_on_known_18D_cases(self):
        answers=dict(single=float(norm.sf(2)),multiple=float(2*norm.sf(2)),nonlinear=math.exp(-4.5),rare=.001)
        root=Path(__file__).resolve().parents[2]/'outputs/new_estimators_software_20261217';root.mkdir(parents=True,exist_ok=True);report=[]
        for name in ['efial','fusis','opt']:
            for case,truth in answers.items():
                profile=current_profile(dict(id=name,algorithm=name,parameters={}),2000)
                sources={str(f.relative_to(R)):hashlib.sha256(f.read_bytes()).hexdigest() for f in [R/'yield_estimation/model_lib'/q for q in ('EFIAL.py','FUSIS.py','OPT.py','_learning_support.py','paper_common.py')]}
                execution_sha=hashlib.sha256(json.dumps(sources,sort_keys=True).encode()).hexdigest()
                d=root/(name+'_'+case+'_'+execution_sha[:8])
                if d.exists() and json.loads((d/'run_config.json').read_text())['profile']!=profile:
                    d=root/(name+'_'+case+'_'+hashlib.sha256(json.dumps(profile,sort_keys=True).encode()).hexdigest()[:8])
                if d.exists():
                    row=json.loads((d/'run_summary.json').read_text())
                else:
                    model=AnalyticModel(case);profile=current_profile(dict(id=name,algorithm=name,parameters={}),2000)
                    row=P.run_one(model,'software_analytic_fixture_18D',profile,2026112801,2000,d)
                    (d/'execution_sources.json').write_text(json.dumps(sources,indent=2))
                self.assertEqual(row['status'],'complete',row['error']);self.assertEqual(row['algorithm_parameter_queries'],2000);self.assertLessEqual(row['model_requested_rows'],2000)
                values=[]
                for file in sorted(d.glob('estimation_*.npz')):
                    with np.load(file) as record:values.extend((record['indicator']*np.exp(record['log_f']-record['log_g'])).tolist())
                self.assertAlmostEqual(float(np.mean(values)),row['estimate'],places=11)
                report.append(dict(algorithm=name,case=case,execution_source_sha256=execution_sha,relative_output=str(d.relative_to(R)),analytic_probability=truth,estimate=row['estimate'],absolute_error=abs(row['estimate']-truth),queries=row['algorithm_parameter_queries'],scope='finite-budget observation; not a universal accuracy or unbiasedness proof'))
        (root/'known_answers.json').write_text(json.dumps(report,indent=2))

    def test_public_execution_entry_and_failure_retention(self):
        from .experiment import normalize_experiment,child_configs
        from . import adaptive_run
        import io
        root=Path(__file__).resolve().parents[2]
        cfg=json.loads((root/'docs/research/algorithm_configuration/comparison.json').read_text());cfg['seeds']=[23];cfg['budget_per_algorithm']=cfg['max_algorithm_draws']=200
        cfg['estimators']=[dict(id=n,algorithm=n,parameters={},configuration_name='软件路径检查') for n in ('efial','fusis','opt')]
        calls=[]
        def build(config,options,output,summary):
            t=IndependentProcess(np.array(MEANS),.05,config['seed']);summary.update(resolved_circuit=options,model_sha256='analytic-fixture',driver_sizes={},timing={},interconnect={},equivalent={},bitcell_parameter_order=list(range(18)))
            class Bench:
                def run_mc_simulation(self,**kw):
                    calls.append(kw['mc_runs']);return np.full((kw['mc_runs'],1),.3),None,None,None
            return t.means,t,Bench()
        class Recorder:
            def __init__(self,bench,output,config):
                self.bench=bench;self.submitted=self.returned=self.margin_failures=self.functional_failures=self.timing_failures=0;self.evidence_recording_errors=[]
            def run_mc_simulation(self,**kw):
                self.submitted+=kw['mc_runs'];result=self.bench.run_mc_simulation(**kw);self.returned+=len(result[0]);self.margin_failures+=len(result[0]);return result
        with tempfile.TemporaryDirectory() as tmp:
            for profile,seed,child in child_configs(normalize_experiment(cfg)):
                with patch.object(adaptive_run,'build_evaluation_case',side_effect=build),patch.object(adaptive_run,'RecordedAccessTestbench',Recorder),patch.object(adaptive_run.shutil,'which',return_value='/fixture/Xyce'),patch.object(adaptive_run,'xyce_fingerprint',return_value={'xyce_version':'software-fixture'}),patch.object(adaptive_run,'source_revision',return_value=('fixture',False)),contextlib.redirect_stdout(io.StringIO()):
                    out=Path(tmp)/profile['id'];code=adaptive_run.run(child,out,algorithm_name=profile['algorithm'],initial_batch=profile['initial_batch'],initial_failures=profile['initial_failures'],estimation_batch=profile['estimation_batch'])
                row=json.loads((out/'run_summary.json').read_text());self.assertEqual(code,0,row.get('detail'));self.assertEqual(row['contributing_samples'],200);self.assertEqual(row['formal_samples'],120);self.assertEqual(row['diagnostics']['estimation_draws_evaluated'],120);self.assertIsNotNone(row['algorithm_internal_model']);self.assertTrue((out/'report.md').exists())
            # Training failure after a valid pilot must not become a successful official estimate.
            p=current_profile(dict(id='broken',algorithm='opt',parameters={}),200)
            with patch('yield_estimation.model_lib.OPT._NFlowsProposal',side_effect=RuntimeError('injected training failure')):
                row=P.run_one(AnalyticModel('one'),'software_fixture',p,23,200,Path(tmp)/'broken')
            self.assertEqual(row['status'],'error');self.assertIsNone(row['estimate']);self.assertEqual(row['partial_estimate'],1.)

    def test_historical_source_check_and_original_five_unchanged(self):
        from research.surrogate.common import verify_historical_sources,file_sha
        import subprocess
        root=Path(__file__).resolve().parents[2]
        baseline='5a46e39809c1415c5f88106e7730ec1ee9c3f3be'
        for name in ('MC','MNIS','AIS','ACS','HSCS','paper_common','paper_settings'):
            rel='yield_estimation/model_lib/'+name+'.py'
            data=subprocess.check_output(['git','show',baseline+':'+rel],cwd=root)
            self.assertEqual((root/rel).read_bytes().split(b'\n\n# Public configuration and construction hooks;')[0],data,rel)
        rel='yield_estimation/evaluation/algorithm_config.py';data=subprocess.check_output(['git','show',baseline+':'+rel],cwd=root)
        result=verify_historical_sources(root,{rel:hashlib.sha256(data).hexdigest()},baseline)
        self.assertIn('Git blob',result[rel])
        with self.assertRaises(ValueError):verify_historical_sources(root,{rel:'0'*64},baseline)

    def test_compact_training_failure_and_controller_states(self):
        from research.surrogate import threshold_expanded as E
        from research.learning_estimators import benchmark as B
        from research.surrogate.common import write_json,file_sha
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);p=current_profile(dict(id='broken',algorithm='opt',parameters={}),200)
            with patch('yield_estimation.model_lib.OPT._NFlowsProposal',side_effect=RuntimeError('injected model failure')):
                r=E.one(AnalyticModel('one'),p,23,.32765,tmp/'failed',200)
            self.assertEqual(r['status'],'error');self.assertIsNone(r['estimate']);self.assertEqual(r['partial_estimate'],1.)
            d=tmp/'controller';d.mkdir();tasks=[dict(id=n,action='new',relative_output='runs/'+n) for n in ('a','b','c')]
            plan=dict(tasks=tasks,resources=dict(min_start_free_bytes=0,min_running_free_bytes=0,max_output_bytes=10**8,total_timeout_seconds=10,task_timeout_seconds=10,task_kill_grace_seconds=1,experiment_kill_grace_seconds=1))
            write_json(d/'plan.json',plan);write_json(d/'task_status.json',[dict(id=n,state='not_started') for n in ('a','b','c')])
            with patch.object(B,'verify',return_value=plan),patch.object(B,'run_limited',side_effect=KeyboardInterrupt),contextlib.redirect_stdout(__import__('io').StringIO()):B.run(d,file_sha(d/'plan.json'))
            state=json.loads((d/'task_status.json').read_text());self.assertEqual([v['state'] for v in state],['cancelled','not_started_after_cancel','not_started_after_cancel'])
            clock=json.loads((d/'execution_clock.json').read_text())
            with patch.object(B,'verify',return_value=plan),patch.object(B,'run_limited',return_value=(124,'task_timeout')),contextlib.redirect_stdout(__import__('io').StringIO()):B.run(d,file_sha(d/'plan.json'))
            state=json.loads((d/'task_status.json').read_text());self.assertEqual([v['state'] for v in state],['cancelled','task_timeout','task_timeout'])
            self.assertEqual(json.loads((d/'execution_clock.json').read_text()),clock)
            clock['deadline_epoch']=0.;write_json(d/'execution_clock.json',clock)
            write_json(d/'task_status.json',[dict(id=n,state='not_started') for n in ('a','b','c')])
            with patch.object(B,'verify',return_value=plan),patch.object(B,'run_limited') as invoke,contextlib.redirect_stdout(__import__('io').StringIO()):B.run(d,file_sha(d/'plan.json'))
            invoke.assert_not_called()
            self.assertEqual([v['state'] for v in json.loads((d/'task_status.json').read_text())],['not_started_after_suite_timeout']*3)

    def test_multiple_configurations_use_existing_normalizer(self):
        from .experiment import normalize_experiment,child_configs
        root=Path(__file__).resolve().parents[2];cfg=json.loads((root/'docs/research/algorithm_configuration/comparison.json').read_text());cfg['budget_per_algorithm']=2000;cfg['max_algorithm_draws']=2000;cfg['seeds']=[17]
        cfg['estimators']=[dict(id='efial-a',algorithm='efial',parameters={'batch_size':100},configuration_name='配置甲'),dict(id='efial-b',algorithm='efial',parameters={'batch_size':200},configuration_name='配置乙')]
        normalized=normalize_experiment(cfg);children=list(child_configs(normalized));self.assertEqual(len(children),2);self.assertNotEqual(children[0][0]['paper_settings'],children[1][0]['paper_settings'])

if __name__=='__main__':unittest.main()
