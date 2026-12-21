import sys,types,importlib.util,json,contextlib,io,time
from pathlib import Path
import numpy as np
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R))
import tempfile,subprocess,argparse
parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
# Only the five source modules needed by the comparison; no checkout or merge.
reference=tempfile.TemporaryDirectory();S=Path(reference.name)
for name in ('estimators.py','distributions.py','simulation.py','results.py','facade.py'):
    data=subprocess.check_output(['git','show','8b3fe9b41f14d4e60754a20771bdb8f06e7c1b86:yield_estimation/unified/'+name],cwd=R)
    (S/name).write_bytes(data)
pkg=types.ModuleType('_senior_reference');pkg.__path__=[str(S)];sys.modules[pkg.__name__]=pkg
spec=importlib.util.spec_from_file_location('_senior_reference.estimators',S/'estimators.py');D=importlib.util.module_from_spec(spec);sys.modules[spec.name]=D;spec.loader.exec_module(D)
from _senior_reference.simulation import BudgetLedger,SimulationBatch
from yield_estimation.evaluation.common import IndependentProcess
from yield_estimation.evaluation.algorithm_config import current_profile
from research.surrogate.common import MEANS
from research.surrogate.predict import run_one
mu=np.array(MEANS);sig=.05*abs(mu)
class Oracle:
 def predict(self,x):return np.where((np.asarray(x)-mu)[:,0]/sig[0]>2,300.,350.)
class Target:
 def __init__(self,zspace=False):self.t=IndependentProcess(mu,.05,0);self.mean=np.zeros(18) if zspace else mu;self.covariance=np.eye(18) if zspace else np.diag(sig**2);self.z=zspace
 def sample(self,n,rng):
  old=self.t.rng;self.t.rng=rng
  try:x=self.t.sample(n);return (x-mu)/sig if self.z else x
  finally:self.t.rng=old
 def log_pdf(self,x):return self.t.log_pdf(mu+sig*x)+np.log(sig).sum() if self.z else self.t.log_pdf(x)
class Runner:
 def __init__(self,n,zspace=False):self.ledger=BudgetLedger(n);self.x=[];self.z=zspace
 def run_mc_simulation(self,**kw):
  x=kw['vars'];self.x.append(x.copy());self.ledger.charge(len(x));vals=Oracle().predict(mu+sig*x if self.z else x)/1000
  return SimulationBatch(vals,tuple('ok' for _ in x),tuple(None for _ in x),len(x),len(x),0,kw['run_name'])
report=[];root=args.output.resolve();root.mkdir(parents=True,exist_ok=True)
for name in ('efial','fusis'):
 params={'pilot_batch_size':100}
 if name=='efial':params['max_anchor_history']=256
 if name=='fusis':params['validation_fraction']=0.
 profile=current_profile(dict(id=name,algorithm=name,parameters=params),1000);out=root/name
 if not out.exists():run_one(Oracle(),'analytic18D',profile,2026112801,1000,out)
 runner=Runner(1000,zspace=name=='fusis');cfg=profile['paper_settings'].copy();cfg['defensive_ratio']=cfg.get('target_fraction',.1)
 a=getattr(D,name.upper())(runner=runner,distribution=Target(name=='fusis'),threshold=.32765,seed=2026112801,failure_direction='less',operation='hold_snm',**cfg)
 def finish(**kw):return np.concatenate(kw['contribution_parts'])
 a._finish=finish
 with contextlib.redirect_stdout(io.StringIO()):oldc=a._estimate(1000)
 pp=sorted(out.glob('prediction_*.npz'));newx=np.vstack([np.load(p)['parameters'] for p in pp]);oldx=np.vstack(runner.x);newz=(newx-mu)/sig;oldz=oldx if name=='fusis' else (oldx-mu)/sig
 records=[np.load(p) for p in sorted(out.glob('estimation_*.npz'))];newc=np.concatenate([z['indicator']*np.exp(z['log_f']-z['log_g']) for z in records])
 diff=float(abs(newz-oldz).max());cdiff=float(abs(newc-oldc).max());assert np.allclose(newz,oldz,rtol=1e-8,atol=1e-8),(name,diff)
 assert np.allclose(newc,oldc,rtol=1e-6,atol=1e-8),(name,cdiff)
 report.append(dict(algorithm=name,rows=len(newx),charged_old=runner.ledger.charged_calls,max_z_difference=diff,max_contribution_difference=cdiff,compatibility_parameters=params,compared='all pilot/formal inputs and contributions; source clipping not used as expected answer'))
# Exact source library initialization is preserved as an explicit compatibility option.
from yield_estimation.model_lib.OPT import _NFlowsProposal
import torch
torch.set_num_threads(1);x=np.random.default_rng(55).normal(size=(60,18));x[:,0]+=2;cfg=dict(num_flow_steps=2,hidden_features=36,num_hidden_layers=2,n_train_epochs=2,flow_lr=1e-4,flow_initialization='library')
old=D._NFlowsProposal(x,123,cfg);new=_NFlowsProposal(x,123,cfg);o=old.sample(24,np.random.default_rng(91));n=new.sample(24,np.random.default_rng(91));assert np.array_equal(o,n);assert np.array_equal(old.log_pdf(o),new.log_pdf(n));report.append(dict(algorithm='opt',scope='learned MAF library initialization and sampler/density primitive',rows=24,identical_samples=True,identical_log_density=True,default_identity_initialization_is_intentional_difference=True))
(root/'source_parity.json').write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
