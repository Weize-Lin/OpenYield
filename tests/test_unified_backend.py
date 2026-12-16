import json,hashlib,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np,joblib,sklearn,scipy
from sklearn.dummy import DummyRegressor
from yield_estimation.evaluation import run,experiment
from yield_estimation.evaluation.backends import normalize_backend
from yield_estimation.evaluation.analyze_results import cost_evidence
from test_paper_methods import MEANS

class UnifiedBackendTests(unittest.TestCase):
    def test_all_five_use_same_registered_model_and_no_solver(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);artifact=root/'fixture.joblib'
            model=DummyRegressor(strategy='constant',constant=300).fit(np.zeros((2,18)),[300,300]);joblib.dump(model,artifact)
            raw=json.loads(Path('docs/research/algorithm_configuration/comparison.json').read_text())
            raw['seeds']=[2026112801];raw['budget_per_algorithm']=raw['max_algorithm_draws']=2048
            raw.pop('storage',None)
            base=experiment.normalize_experiment(raw)
            e=base['experiment']
            binding={k:e[k] for k in ['corner','vdd','temperature_c','relative_std','u0_positive']};binding['circuit']=e['circuit']
            record=dict(artifact='fixture.joblib',sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),experiment=binding,
                means=MEANS.tolist(),output_unit='mV',parameter_order=['p'+str(i) for i in range(18)],
                driver_sizes={'fixture':1},timing={'fixture':1},interconnect={'fixture':1},equivalent={'fixture':1},
                dependencies=dict(numpy=np.__version__,sklearn=sklearn.__version__,scipy=scipy.__version__))
            registry=root/'registry.json';registry.write_text(json.dumps(dict(models={'fixture':record})))
            with patch.dict(os.environ,OPENYIELD_MODEL_REGISTRY=str(registry)),patch.object(run.shutil,'which',side_effect=AssertionError('No Xyce allowed')):
                raw['backend']=dict(kind='predicted_snm',model_id='fixture')
                normalized=experiment.normalize_experiment(raw)
                for profile,seed,child in experiment.child_configs(normalized):
                    name=profile['algorithm'];out=root/name
                    code=(run.run_evaluation(child,out) if name=='mc' else run.run_importance(child,out,
                         profile['initial_batch'],profile['initial_failures'],profile['estimation_batch'],name))
                    self.assertEqual(code,0)
                    summary=json.loads((out/'run_summary.json').read_text())
                    import csv
                    points=list(csv.DictReader((out/'convergence.csv').open()))
                    self.assertTrue(points)
                    self.assertLessEqual(int(points[-1]['total_parameter_queries']),summary.get('algorithm_requested_samples',summary['model_requested_rows']))
                    self.assertEqual(summary['backend'],'predicted_snm')
                    self.assertEqual(summary['xyce_processes'],0)
                    self.assertEqual(summary['simulator_submitted_samples'],0)
                    self.assertGreater(summary['model_requested_rows'],0)
                    self.assertEqual(summary['model_requested_rows'],summary['model_returned_rows'])
                    for row in summary['research_cost']['phases'].values():
                        self.assertEqual(row['xyce_submitted'],0);self.assertEqual(row['xyce_returned'],0)
                    if name=='mc':self.assertEqual(cost_evidence(summary)['formal_draws'],2048)
                scheduled=dict(normalized,estimators=normalized['estimators'][:1],layout='runs_v2',budget_per_algorithm=2,max_algorithm_draws=2)
                result=experiment.run_experiment(scheduled,root/'scheduled')
                trial=result['trials'][0]
                self.assertEqual(trial['run'],'runs/mc/mc/seed_2026112801/data')
                actual=json.loads((root/'scheduled'/trial['run']/'run_summary.json').read_text())
                self.assertEqual(actual['model_returned_rows'],2)
                self.assertTrue((root/'scheduled/convergence.csv').is_file())
                self.assertEqual(actual['simulator_submitted_samples'],0)
                from yield_estimation.evaluation.analyze_results import analyze
                report=analyze(root/'scheduled/analysis_manifest.json',root/'reanalyzed')
                self.assertEqual(report['groups'][0]['checks']['total_runs'],1)
                self.assertEqual(report['groups'][0]['checks']['plan_mismatch'],0)
                from yield_estimation.evaluation.analyze_results import plot_convergence
                image=plot_convergence(root/'scheduled',root/'reanalyzed')
                self.assertTrue(image.read_bytes().startswith(b'\x89PNG'))
                registry.write_text(json.dumps(dict(models={'fixture':dict(record,output_unit='V')})))
                with self.assertRaisesRegex(ValueError,'registration changed'):normalize_backend(normalized['backend'])

    def test_task_commands_use_single_runtime(self):
        for name in ['mc','mnis','ais','acs','hscs']:
            command=experiment.task_command(Path('c'),Path('o'),name,{})
            self.assertIn('yield_estimation.evaluation.run',command)
            self.assertNotIn('yield_estimation.evaluation.adaptive_run',command)

    def test_model_scope_separates_units_and_preserves_raw_finite_predictions(self):
        from yield_estimation.evaluation.backends import ModelMeasurements
        from yield_estimation.evaluation.analyze_results import target_evidence
        class Raw:
            def predict(self,x):return np.full(len(x),-12.5)
        bench=ModelMeasurements(Raw(),2,'mV')
        np.testing.assert_array_equal(bench.run_mc_simulation(operation='hold_snm',target_row=0,target_col=0,mc_runs=2,vars=np.ones((2,18))),[-.0125,-.0125])
        self.assertEqual(bench.negative_outputs,2)
        a,_=target_evidence(dict(backend='predicted_snm',prediction_spec_sha256='a'))
        b,_=target_evidence(dict(backend='predicted_snm',prediction_spec_sha256='b'))
        self.assertNotEqual(a,b)

    def test_two_ais_profiles_four_shared_seeds_keep_distinct_runs(self):
        """Named configurations use independent paths through the public scheduler."""
        import csv
        from yield_estimation.evaluation.analyze_results import analyze
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);artifact=root/'fixture.joblib'
            joblib.dump(DummyRegressor(strategy='constant',constant=300).fit(np.zeros((2,18)),[300,300]),artifact)
            raw=json.loads(Path('docs/research/algorithm_configuration/comparison.json').read_text())
            raw.update(seeds=list(range(2026112801,2026112805)),budget_per_algorithm=1024,max_algorithm_draws=1024,
                estimators=[dict(id='ais-a',algorithm='ais',configuration_name='配置A',parameters={'gaussian_std_scale':.5}),
                            dict(id='ais-b',algorithm='ais',configuration_name='配置B',parameters={'gaussian_std_scale':.75})])
            raw['execution']=dict(task_timeout_seconds=30,experiment_timeout_seconds=120,
                task_kill_grace_seconds=2,experiment_kill_grace_seconds=3,order='seed_major')
            e=experiment.normalize_experiment(raw)['experiment']
            binding={k:e[k] for k in ['corner','vdd','temperature_c','relative_std','u0_positive']};binding['circuit']=e['circuit']
            entry=dict(artifact='fixture.joblib',sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),experiment=binding,
                means=MEANS.tolist(),output_unit='mV',parameter_order=['p'+str(i) for i in range(18)],
                driver_sizes={'fixture':1},timing={'fixture':1},interconnect={'fixture':1},equivalent={'fixture':1},
                dependencies=dict(numpy=np.__version__,sklearn=sklearn.__version__,scipy=scipy.__version__))
            registry=root/'registry.json';registry.write_text(json.dumps(dict(models={'fixture':entry})))
            raw['backend']=dict(kind='predicted_snm',model_id='fixture')
            with patch.dict(os.environ,OPENYIELD_MODEL_REGISTRY=str(registry)):
                result=experiment.run_experiment(raw,root/'execution')
            trials=result['trials'];self.assertEqual(len(trials),8)
            self.assertEqual(len({r['run'] for r in trials}),8)
            for trial in trials:
                self.assertEqual(trial['exit_code'],0)
                self.assertEqual(trial['run'],f"runs/{trial['estimator_id']}/ais/seed_{trial['seed']}/data")
                folder=root/'execution'/trial['run'];summary=json.loads((folder/'run_summary.json').read_text())
                scale=.5 if trial['estimator_id']=='ais-a' else .75
                self.assertEqual(summary['resolved_parameters']['gaussian_std_scale'],scale)
                self.assertEqual(summary['seed'],trial['seed']);self.assertEqual(summary['xyce_processes'],0)
                self.assertEqual(summary['simulator_submitted_samples'],0)
                self.assertLessEqual(summary['algorithm_requested_samples'],1024)
                self.assertTrue((folder/'convergence.csv').is_file())
            report=analyze(root/'execution/analysis_manifest.json',root/'analysis')
            self.assertEqual(report['groups'][0]['checks']['total_runs'],8)
            self.assertEqual(report['groups'][0]['checks']['plan_mismatch'],0,
                [(r['estimator'],r['plan_target_differences']) for r in report['groups'][0]['runs']])
            self.assertEqual(len(report['groups'][0]['methods']),2)
            with (root/'execution/convergence.csv').open() as stream:
                points=list(csv.DictReader(stream))
            self.assertEqual({(p['estimator_id'],int(p['seed'])) for p in points},
                             {(p,s) for p in ['ais-a','ais-b'] for s in raw['seeds']})
