import os,tempfile,json,subprocess,hashlib,sys
from pathlib import Path
import joblib,numpy as np
root=Path(__file__).resolve().parents[2];sys.path.insert(0,str(root))
from yield_estimation.evaluation.check_learning_estimators import AnalyticModel
from research.surrogate.common import file_sha,write_json
# Isolated known-response fixture, not v3 or real circuit measurements.
with tempfile.TemporaryDirectory() as tmp:
 tmp=Path(tmp);data=tmp/'data';artifact=data/'model_v3/fixed_response_method_checks/fixed_model.joblib';artifact.parent.mkdir(parents=True);joblib.dump(AnalyticModel('single'),artifact)
 os.environ['OPENYIELD_SURROGATE_DATA']=str(data)
 import torch,sklearn,scipy,importlib.metadata
 from research.learning_estimators import benchmark as B
 from research.surrogate import threshold_study as T
 T.BASE=artifact.parent
 from yield_estimation.evaluation.algorithm_config import current_profile
 deps=dict(python=sys.version,numpy=np.__version__,scipy=scipy.__version__,sklearn=sklearn.__version__,torch=torch.__version__,nflows=importlib.metadata.version('nflows'))
 tasks=[dict(id=f'{n}_{seed}',algorithm=n,seed=seed,threshold_v=.32765,budget=200,action='new',profile=current_profile(dict(id=n,algorithm=n,parameters={}),200),relative_output=f'runs/{n}_{seed}') for n in ('efial','opt') for seed in (17,18)]
 for label,slots in (('serial',1),('parallel',2)):
  d=tmp/label;d.mkdir();plan=dict(tasks=tasks,core_hashes={},source='software-fixture',source_modified=False,dependencies=deps,model_sha=file_sha(artifact),resources=dict(concurrency=slots,threads_per_worker=2,min_start_free_bytes=0,min_running_free_bytes=0,max_output_bytes=100000000,total_timeout_seconds=120,task_timeout_seconds=30,task_kill_grace_seconds=2,experiment_kill_grace_seconds=4))
  write_json(d/'plan.json',plan);write_json(d/'task_status.json',[dict(id=t['id'],state='not_started') for t in tasks]);B.run(d,file_sha(d/'plan.json'))
  statuses=json.loads((d/'task_status.json').read_text());assert all(t['state']=='complete' for t in statuses),statuses
  from unittest.mock import patch
  with patch('subprocess.Popen',side_effect=AssertionError('Completed task rerun')):B.run(d,file_sha(d/'plan.json'))
 for t in tasks:
  a=tmp/'serial'/t['relative_output'];b=tmp/'parallel'/t['relative_output']
  assert len(np.load(b/'queries.npz')['parameters'])==200
  import csv
  assert all(int(v['query_cost'])==200 for v in csv.DictReader((tmp/'parallel/task_results.csv').open()))
  for name in ('queries.npz','contributions.npz'):
   x=np.load(a/name);y=np.load(b/name)
   for key in x.files:np.testing.assert_array_equal(x[key],y[key])
  row=json.loads((b/'run_summary.json').read_text());assert row['submitted']==200 if 'submitted' in row else row.get('cost',200)==200
  threads=row['execution_threads'];assert threads['torch']==threads['interop']==2 and all(v['threads']<=2 for v in threads['native']),threads
 print('PARALLEL_EXACT_INPUT_DENSITY_CONTRIBUTION_PARITY_4_TASKS_OK; 1600 analytic fixture queries total; completed tasks not rerun')

 # Scheduler-only cases: no real processes and no waiting.
 from research.learning_estimators import process_pool as Q
 d=tmp/'states';d.mkdir();plan['resources']['concurrency']=2;plan['resources']['task_timeout_seconds']=0
 write_json(d/'plan.json',plan)
 def reset():write_json(d/'task_status.json',[dict(id=t['id'],state='not_started') for t in tasks])
 class Fake:
  pid=99999999;returncode=None
  def poll(self):return None
 def stop(p,grace):p.returncode=-15
 reset()
 with patch.object(Q.subprocess,'Popen',side_effect=lambda *a,**kw:Fake()),patch.object(Q,'stop_group',side_effect=stop),patch.object(Q.time,'sleep'):Q.run(d,file_sha(d/'plan.json'),B.verify,root)
 assert all(x['state']=='task_timeout' for x in json.loads((d/'task_status.json').read_text()))
 d=tmp/'cancel';d.mkdir();reset();plan['resources']['task_timeout_seconds']=30;write_json(d/'plan.json',plan)
 with patch.object(Q.subprocess,'Popen',side_effect=[Fake(),KeyboardInterrupt()]),patch.object(Q,'stop_group',side_effect=stop):Q.run(d,file_sha(d/'plan.json'),B.verify,root)
 assert [x['state'] for x in json.loads((d/'task_status.json').read_text())]==['cancelled','cancelled','not_started_after_cancel','not_started_after_cancel']
 d=tmp/'expired';d.mkdir();reset();write_json(d/'plan.json',plan);write_json(d/'execution_clock.json',dict(deadline_epoch=0))
 with patch.object(Q.subprocess,'Popen',side_effect=AssertionError('Expired suite started work')):Q.run(d,file_sha(d/'plan.json'),B.verify,root)
 assert all(x['state']=='not_started_after_suite_timeout' for x in json.loads((d/'task_status.json').read_text()))
 print('POOL_TIMEOUT_CANCEL_PENDING_AND_SHARED_DEADLINE_OK')
