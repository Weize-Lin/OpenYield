"""Offline extension contracts; no solver or permanent example registration."""
import json,sys,tempfile,unittest,contextlib,io
from pathlib import Path
from unittest.mock import patch
import numpy as np
from .algorithm_registry import ALGORITHMS,catalog
from .algorithm_config import current_profile
from .experiment import normalize_experiment,child_configs
from .common import IndependentProcess
from . import adaptive_run
from research.surrogate.common import MEANS
class RegistryChecks(unittest.TestCase):
    def test_catalog_defaults_and_named_profiles(self):
        c=catalog();self.assertEqual(len(c),8)
        for item in c:
            p=current_profile(dict(id=item['id'],algorithm=item['id'],parameters={}),2000)
            self.assertEqual(item['defaults'],p['parameters']);self.assertEqual(set(item['defaults']),set(item['parameters']))
    def test_example_through_public_execution(self):
        root=Path(__file__).resolve().parents[2];sys.path.insert(0,str(root/'tests/fixtures'));self.addCleanup(lambda:sys.path.remove(str(root/'tests/fixtures')))
        with patch.dict(ALGORITHMS,example=dict(module='extension_example',runner='importance',learned=False,pilot_contributes=False)):
            self.assertIn('example',[v['id'] for v in catalog()])
            cfg=json.loads((root/'docs/research/algorithm_configuration/comparison.json').read_text());cfg['seeds']=[1];cfg['budget_per_algorithm']=cfg['max_algorithm_draws']=8;cfg['estimators']=[dict(id='example',algorithm='example',configuration_name='外部示例',parameters={'batch_size':3})]
            normalized=normalize_experiment(cfg);self.assertEqual(normalize_experiment(normalized),normalized);profile,seed,child=next(child_configs(normalized))
            class Recorder:
                def __init__(self,*args):self.submitted=self.returned=self.margin_failures=self.functional_failures=self.timing_failures=0;self.evidence_recording_errors=[]
                def run_mc_simulation(self,**kw):
                    n=kw['mc_runs'];self.submitted+=n;self.returned+=n;self.margin_failures+=n;return np.full((n,1),.3),None,None,None
            def build(config,options,output,summary):
                t=IndependentProcess(np.array(MEANS),.05,1);summary.update(resolved_circuit=options,model_sha256='software',driver_sizes={},timing={},interconnect={},equivalent={},bitcell_parameter_order=list(range(18)));return t.means,t,None
            with tempfile.TemporaryDirectory() as tmp,patch.object(adaptive_run,'build_evaluation_case',side_effect=build),patch.object(adaptive_run,'RecordedAccessTestbench',Recorder),patch.object(adaptive_run.shutil,'which',return_value='/fixture/Xyce'),patch.object(adaptive_run,'xyce_fingerprint',return_value={'xyce_version':'software'}),contextlib.redirect_stdout(io.StringIO()):
                out=Path(tmp)/'run';code=adaptive_run.run(child,out,algorithm_name='example');row=json.loads((out/'run_summary.json').read_text());self.assertEqual(code,0,row.get('detail'));self.assertEqual(row['pfail_estimate'],1.);self.assertEqual(row['algorithm_requested_samples'],8);self.assertTrue((out/'convergence.csv').exists());self.assertEqual(row['phase_samples'],{'estimation':8})
        self.assertNotIn('example',ALGORITHMS)
    def test_fresh_process_execution_and_offline_analysis(self):
        import subprocess,os
        root=Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp);config=json.loads((root/'docs/research/algorithm_configuration/comparison.json').read_text())
            config.update(seeds=[101,102],budget_per_algorithm=8,max_algorithm_draws=8)
            config['estimators']=[dict(id='a',algorithm='example',parameters={'batch_size':3}),dict(id='b',algorithm='example',parameters={'batch_size':4})]
            path=tmp/'config.json';path.write_text(json.dumps(config))
            # Prepend the test-only software fixture without losing runtime dependencies.
            bootstrap = str(root / 'tests/fixtures/registry_bootstrap')
            search = os.pathsep.join(filter(None, (bootstrap, os.environ.get('PYTHONPATH'))))
            env=dict(os.environ,PYTHONPATH=search,OPENYIELD_EXTENSION_AUDIT=str(tmp/'children.jsonl'))
            commands=[
                [sys.executable,'-B','-m','yield_estimation.evaluation.experiment','--config',str(path),'--output-dir',str(tmp/'run')],
                [sys.executable,'-B','-m','yield_estimation.evaluation.analyze_results','--manifest',str(tmp/'run/analysis_manifest.json'),'--output-dir',str(tmp/'analysis')]]
            for i,command in enumerate(commands):
                with (tmp/f'process{i}.log').open('w') as out:
                    p=subprocess.run(command,cwd=root,env=env,stdout=out,stderr=subprocess.STDOUT,timeout=90)
                self.assertEqual(p.returncode,0,(tmp/f'process{i}.log').read_text()[-3000:])
            trials=json.loads((tmp/'run/experiment_summary.json').read_text())['trials']
            self.assertEqual(len(trials),4);self.assertEqual(sum(t['charged_draws'] for t in trials),32)
            self.assertTrue(all(t['estimated_pfail'] is not None for t in trials))
            self.assertTrue((tmp/'analysis/methods.csv').exists())
            for p in (tmp/'run').rglob('run_summary.json'):
                self.assertEqual(json.loads(p.read_text())['backend'],'software_fixture')
            self.assertNotIn('example',ALGORITHMS)
if __name__=='__main__':unittest.main()
