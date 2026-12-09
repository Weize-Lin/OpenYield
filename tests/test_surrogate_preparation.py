"""CPU-only contracts. Synthetic examples are not real circuit observations."""
import contextlib,csv,json,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np

from yield_estimation.evaluation.surrogate.common import MEANS,input_sha,write_json,load_json
from yield_estimation.evaluation.surrogate.dataset import freeze,assemble
from yield_estimation.evaluation.surrogate.model import metrics,fit_models
from yield_estimation.evaluation.surrogate.predict import PredictionBench,make_algorithm
from yield_estimation.evaluation.surrogate.collect import archive_batch
from yield_estimation.evaluation.surrogate import collect
from yield_estimation.evaluation.surrogate.common import verify_files,file_sha
from yield_estimation.evaluation.run import IndependentProcess
from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
from yield_estimation.evaluation.research import InitializationInsufficient


class SmoothDummy:
    """A continuous known-answer response, in mV; no lookup of saved answers."""
    def predict(self,x):return 330.+(np.asarray(x)[:,0]-.4106)*200


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)

    def test_fixed_input_schedule_and_disjoint_split(self):
        reused=self.root/'old';reused.mkdir();x=np.array(MEANS).reshape(1,18);np.save(reused/'parameters.npy',x)
        (reused/'records.jsonl').write_text(json.dumps(dict(id='old-1',eligible=True,duplicate_of=None,
            parameter_sha256=input_sha(x[0]),snm_v=.33))+'\n')
        out=self.root/'plan';p=freeze(reused,out)
        self.assertEqual(p['new_rows'],99999)
        with (out/'splits.csv').open() as f:rows=list(csv.DictReader(f))
        self.assertEqual({s:sum(r['split']==s for r in rows) for s in p['split_counts']},p['split_counts'])
        self.assertEqual(rows[0]['split'],'train');self.assertEqual(len({r['input_sha256'] for r in rows}),100000)
        actual=np.load(out/'new_inputs.npy');rng=IndependentProcess(np.array(MEANS),.05,p['seed'])
        np.testing.assert_array_equal(actual[:128],rng.sample(128));np.testing.assert_array_equal(actual[128:256],rng.sample(128))
        # Restart reads stored rows; no call to rng.sample or dependence on current batch offset.
        np.testing.assert_array_equal(np.load(out/'new_inputs.npy',mmap_mode='r')[128:256],actual[128:256])
        collection=self.root/'results';collection.mkdir();compact=self.root/'compact';assemble(out,collection,compact)
        yy=np.load(compact/'snm_v.npy');self.assertEqual(yy[0],.33);self.assertTrue(np.isnan(yy[1:]).all())

    def test_direction_of_false_labels_and_paired_bias(self):
        r=metrics(np.array([.30,.35,.32,.36]),np.array([.34,.31,.30,.36]))
        self.assertEqual(r['false_success'],1);self.assertEqual(r['false_failure'],1)
        self.assertEqual(r['prevalence_difference'],0);self.assertEqual(r['discordance_count'],2)
        self.assertEqual(r['n'],4)

    def test_continuous_queries_count_rows_and_preserve_new_inputs(self):
        bench=PredictionBench(SmoothDummy(),self.root,3,'synthetic-model')
        x=np.tile(MEANS,(2,1));x[1,0]+=.00123
        with patch('subprocess.Popen',side_effect=AssertionError('No solver')):
            result=bench.run_mc_simulation(operation='hold_snm',target_row=0,target_col=0,mc_runs=2,vars=x)
        self.assertAlmostEqual(result[0][1,0]-result[0][0,0],.000246)
        self.assertEqual(bench.requested,2);self.assertEqual(bench.computed,2)
        np.testing.assert_array_equal(np.load(self.root/'prediction_00000.npz')['parameters'],x)
        with self.assertRaises(ValueError):bench.run_mc_simulation(operation='hold_snm',target_row=0,target_col=0,mc_runs=2,vars=x)

    def test_four_real_algorithm_paths_use_prediction_only(self):
        for name in ('mnis','ais','acs','hscs'):
            folder=self.root/name;folder.mkdir();bench=PredictionBench(SmoothDummy(),folder,256,'synthetic-model')
            settings=(dict(candidate_count=4,calibration_trials=8,calibration_lower=.01,calibration_upper=.99,formal_batch=8)
                if name=='mnis' else dict(centers=4,sphere_batch=8,radii=[1.,2.,3.],formal_batch=4 if name!='hscs' else 8))
            if name=='hscs':settings.update(search_batch=4)
            a=make_algorithm(name,2026112801,settings,bench);cwd=Path.cwd()
            try:
                os.chdir(folder)
                with patch('subprocess.Popen',side_effect=AssertionError('No solver')),open(os.devnull,'w') as log,contextlib.redirect_stdout(log):
                    try:a.start_estimate(256,strict_budget=True)
                    except (AlgorithmBudgetReached,InitializationInsufficient):pass
            finally:os.chdir(cwd)
            self.assertLessEqual(a.submitted_samples,256)
            self.assertEqual(bench.computed,a.returned_samples)
            self.assertEqual(a.submitted_samples,sum(a.phase_samples.values()))
            self.assertTrue((folder/'paper_trace.jsonl').is_file())
            self.assertTrue(all(r['xyce_processes']==0 for r in bench.calls))

    def test_verified_archive_keeps_raw_and_unfamiliar_files(self):
        raw=self.root/'raw';raw.mkdir();(raw/'unknown.native').write_bytes(b'original\x00bytes')
        archive_batch(self.root)
        self.assertTrue((raw/'unknown.native').exists());m=load_json(self.root/'archive_manifest.json')
        self.assertIn('unknown.native',m['files']);self.assertTrue(m['raw_staging_retained'])

    def test_changed_frozen_input_is_detected(self):
        p=self.root/'input.npy';p.write_bytes(b'frozen')
        m={'input.npy':file_sha(p)};verify_files(self.root,m)
        p.write_bytes(b'changed')
        with self.assertRaises(ValueError):verify_files(self.root,m)

    def test_acceptance_preserves_zero_estimate_and_false_success(self):
        report=metrics(np.array([.30,.31,.35,.36]),np.array([.34,.34,.35,.36]))
        self.assertEqual(report['predicted_failure_fraction'],0.)
        self.assertEqual(report['false_success'],2)
        self.assertLess(report['prevalence_difference'],0)

    def test_two_model_families_fit_without_final_test_labels(self):
        import joblib
        data=self.root/'data';data.mkdir();rng=np.random.default_rng(24)
        x=np.array(MEANS)+rng.normal(size=(160,18))*np.abs(MEANS)*.05
        y=.33+.2*(x[:,0]-.4106);y[140:]=np.nan  # Final-test labels are deliberately absent.
        np.save(data/'parameters.npy',x);np.save(data/'snm_v.npy',y)
        with (data/'splits.csv').open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['id','input_sha256','split'])
            for i,v in enumerate(x):w.writerow([str(i),input_sha(v),'train' if i<100 else 'validation' if i<140 else 'test'])
        write_json(data/'dataset.json',dict(files={p.name:file_sha(p) for p in data.iterdir()},historical_reference={'used_for_fit':False,'overlap_inputs':0}))
        policy=self.root/'policy.json';write_json(policy,dict(training_seeds=[0],release_training_seed=0))
        out=self.root/'development';fit_models(data,out,policy);d=load_json(out/'development.json')
        self.assertTrue(d['historical_1422_of_10000_is_independent_of_fitting'])
        self.assertIn('model.py',d['training_source_files'])
        self.assertFalse(d['final_test_scored']);self.assertEqual({r['family'] for r in d['candidates']},{'tree','mlp'})
        scaler=joblib.load(out/'mlp_0.joblib').named_steps['standardscaler']
        np.testing.assert_allclose(scaler.mean_,x[:100].mean(axis=0))

    def test_coverage_training_scales_targets_from_training_rows_only(self):
        import joblib
        data=self.root/'data';data.mkdir();rng=np.random.default_rng(823)
        x=np.array(MEANS)+rng.normal(size=(160,18))*np.abs(MEANS)*.05
        y=.33+.2*(x[:,0]-.4106);y[140:]=np.nan
        np.save(data/'parameters.npy',x);np.save(data/'snm_v.npy',y)
        with (data/'splits.csv').open('w',newline='') as f:
            w=csv.writer(f);w.writerow(['id','input_sha256','split'])
            for i,v in enumerate(x):w.writerow([str(i),input_sha(v),'train' if i<100 else 'validation' if i<140 else 'test'])
        write_json(data/'dataset.json',dict(files={p.name:file_sha(p) for p in data.iterdir()}))
        coverage=self.root/'coverage';coverage.mkdir()
        tx=np.array(MEANS)+rng.normal(size=(6,18))*np.abs(MEANS)*.1
        ty=.33+.2*(tx[:,0]-.4106);qx=tx+.0001;qy=ty+.00002
        train_x=np.vstack([x[:100],tx,tx]);train_y=np.r_[y[:100],ty,ty]
        np.savez(coverage/'development.npz',train_x=train_x,train_y=train_y,
            mc_validation_x=x[100:140],mc_validation_y=y[100:140],query_validation_x=qx,query_validation_y=qy)
        write_json(coverage/'frozen_development_plan.json',dict(files={'development.npz':file_sha(coverage/'development.npz')}))
        policy=self.root/'policy.json';write_json(policy,dict(training_seeds=[0],release_training_seed=0))
        out=self.root/'development';fit_models(data,out,policy,coverage)
        model=joblib.load(out/'mlp_0.joblib')
        self.assertFalse(model.regressor_.named_steps['mlpregressor'].early_stopping)
        np.testing.assert_allclose(model.transformer_.mean_,[train_y.mean()*1000])
        np.testing.assert_allclose(model.regressor_.named_steps['standardscaler'].mean_,train_x.mean(axis=0))
        report=load_json(out/'development.json');self.assertEqual(report['training_rows'],112);self.assertEqual(report['training_unique_inputs'],106)
        self.assertFalse(report['final_test_scored']);self.assertIsNone(report['selected']['query_validation']['real_failure_interval'])

    def test_coverage_model_cannot_reuse_v1_final_test(self):
        from yield_estimation.evaluation.surrogate.model import accept
        dev=self.root/'dev';dev.mkdir();write_json(dev/'development.json',{'coverage_plan_sha256':'frozen-coverage'})
        policy=self.root/'policy.json';write_json(policy,{})
        with patch('yield_estimation.evaluation.surrogate.model.dataset',return_value=(None,None,None,{})):
            with self.assertRaisesRegex(ValueError,'v1 test split has already been consumed'):
                accept(self.root,dev,policy,self.root/'query.json',self.root/'out')

    def test_conditional_query_audit_keeps_errors_without_iid_intervals(self):
        import joblib
        from yield_estimation.evaluation.surrogate.analysis import audit
        artifact=self.root/'dummy.joblib';joblib.dump(SmoothDummy(),artifact)
        x=np.tile(MEANS,(2,1));x[1,1]+=1e-8
        y=np.array([.30,.35]);regions=self.root/'regions.npz'
        np.savez(regions,parameters=x,snm_v=y,algorithm=np.array(['mnis']*2),phase=np.array(['estimation']*2))
        manifest=self.root/'regions.json';write_json(manifest,dict(npz_sha256=file_sha(regions),
            use='independent_acceptance',evidence={'synthetic_fixture':'not real circuit data'}))
        policy=self.root/'policy.json';write_json(policy,dict(required_query_regions={'mnis':['estimation']},
            query_region_limits={'mae_mv':1.,'p95_mv':2.,'p99_mv':3.,'max_observed_flip_fraction':.02},minimum_query_region_rows=2))
        out=self.root/'audit.json'
        with patch('yield_estimation.evaluation.surrogate.model.dataset',return_value=(x,y,np.array(['test']*2),{})):
            audit(artifact,regions,manifest,self.root,policy,out)
        result=load_json(out);m=result['groups'][0]['metrics']
        self.assertAlmostEqual(m['mae_mv'],25.)
        self.assertEqual(m['false_success'],1);self.assertEqual(m['predicted_failure_fraction'],0.)
        for key in ('false_success_rate_ci','false_failure_rate_ci','prevalence_difference_ci_normal',
                    'discordance_fraction_ci','real_failure_interval'):
            self.assertIsNone(m[key])
        self.assertFalse(result['passed'])

    def test_controller_resume_skips_completed_and_started_batches(self):
        plan=self.root/'plan';plan.mkdir();out=self.root/'out';(out/'batches').mkdir(parents=True)
        (plan/'approval.json').write_text('{"files":{}}')
        write_json(plan/'resources.json',dict(total_seconds=100,total_grace_seconds=1,batch_seconds=10,
            batch_grace_seconds=1,min_running_free_bytes=0,max_output_allocated_bytes=10**9))
        write_json(plan/'data_plan.json',dict(batches=[dict(id=i,first=i,count=1) for i in range(3)]))
        sha=file_sha(plan/'approval.json')
        write_json(out/'state.json',dict(approval_sha256=sha,charged_runtime_seconds=10,
            batches={'0':dict(state='measured'),'1':dict(state='running')}))
        launched=[]
        def fake_launch(command,**kwargs):
            index=int(command[-1]);launched.append(index)
            write_json(out/'batches'/f'{index:05d}'/'result.json',dict(state='measurement_error',submitted=1,returned=0))
            return SimpleNamespace(pid=123456,poll=lambda:1)
        with patch.object(collect,'preflight',return_value={'source':'synthetic'}),patch.object(collect.subprocess,'Popen',side_effect=fake_launch):
            collect.run(plan,out,Path('/synthetic/Xyce'),sha)
        self.assertEqual(launched,[2]);s=load_json(out/'state.json')
        self.assertEqual(s['batches']['1']['state'],'interrupted_requires_review')
        self.assertEqual(s['batches']['2']['state'],'measurement_error');self.assertEqual(s['not_started_batches'],[])

    def test_total_time_limit_leaves_unstarted_records(self):
        plan=self.root/'plan';plan.mkdir();out=self.root/'out'
        (plan/'approval.json').write_text('{"files":{}}')
        write_json(plan/'resources.json',dict(total_seconds=0,total_grace_seconds=1,batch_seconds=10,
            batch_grace_seconds=1,min_running_free_bytes=0,max_output_allocated_bytes=10**9))
        write_json(plan/'data_plan.json',dict(batches=[dict(id=0,first=0,count=1)]))
        with patch.object(collect,'preflight',return_value={'source':'synthetic'}),patch.object(collect.subprocess,'Popen',side_effect=AssertionError('Do not start')):
            collect.run(plan,out,Path('/synthetic/Xyce'),file_sha(plan/'approval.json'))
        state=load_json(out/'state.json');self.assertEqual(state['state'],'time_limit');self.assertEqual(state['not_started_batches'],[0])

if __name__=='__main__':unittest.main()
