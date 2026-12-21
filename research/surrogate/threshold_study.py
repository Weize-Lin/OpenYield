"""Frozen-v3 threshold experiment. Production algorithms unchanged; no solver."""
import os
_threads=os.environ.get('OPENYIELD_NUM_THREADS','1')
os.environ.update(OMP_NUM_THREADS=_threads,OPENBLAS_NUM_THREADS=_threads,MKL_NUM_THREADS=_threads,CUDA_VISIBLE_DEVICES='')
from pathlib import Path
import sys,json,csv,time,contextlib,subprocess,hashlib,shutil
import numpy as np,joblib
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R))
from research.surrogate import predict as P
from research.surrogate.common import MEANS,file_sha,write_json,load_json,wilson
from yield_estimation.evaluation.common import IndependentProcess
from yield_estimation.evaluation.algorithm_config import current_profile
from yield_estimation.model_lib.MC import MC
S=Path(os.environ.get('OPENYIELD_SURROGATE_DATA',R/'outputs/snm_surrogate_dataset'))
BASE=S/'model_v3/fixed_response_method_checks';O=Path(os.environ.get('OPENYIELD_STUDY_OUTPUT',R/'outputs/threshold_study_v3_20261217'))
SEEDS=list(range(2026112801,2026112805));NAMES=['mc','mnis','ais','acs','hscs'];SHA='9b358d5af4a969047232d1ff3c14fb490647631486609955d90a6f2fb9ce1ab6'
def csvout(path,rows):
 if not rows:return
 with Path(path).open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
original_make=P.make_algorithm
def make(name,seed,settings,bench):
 a=original_make(name,seed,{} if name=='mnis' else settings,bench)
 a.paper_settings=settings
 return a
P.make_algorithm=make
def mc(model,seed,t,d):
 d.mkdir(parents=True,exist_ok=False);b=P.PredictionBench(model,d,10000,SHA);target=IndependentProcess(np.array(MEANS),.05,seed)
 a=MC(target,b,np.array(MEANS),18,1,initial_num=64,sample_num=64,seed=seed,IS_bound_on=False,target=(0,0),use_legacy_bounds=False,operation='hold_snm')
 a.indicator=lambda y:np.asarray(y)<t;b.algorithm=a;a.phase='estimation';start=time.perf_counter();prev=Path.cwd()
 try:
  os.chdir(d)
  with (d/'console.log').open('w') as f,contextlib.redirect_stdout(f):a.start_estimate(10000,fixed_budget=True)
 finally:os.chdir(prev)
 n=k=0;curve=[]
 for call in b.calls:
  y=np.load(d/f'prediction_{call["batch"]:05d}.npz')['snm_v'];n+=len(y);k+=int((y<t).sum());curve.append(dict(charged_draws=n,formal_draws=n,pfail=k/n))
 csvout(d/'paper_estimates.csv',curve);write_json(d/'prediction_calls.json',b.calls)
 s=dict(algorithm='mc',seed=seed,status='complete',estimate=k/n,formal_samples=n,algorithm_parameter_queries=n,phase_queries={'estimation':n},largest_contribution_fraction=1/k if k else None,wall_seconds=time.perf_counter()-start,model_sha256=SHA,xyce_processes=0)
 write_json(d/'run_summary.json',s);return s
def prepare():
 O.mkdir(parents=True,exist_ok=False)
 assert file_sha(BASE/'fixed_model.joblib')==SHA
 model=joblib.load(BASE/'fixed_model.joblib');x=np.load(S/'data_export/dataset/parameters.npy');y=np.load(S/'data_export/dataset/snm_v.npy');assert len(y)==100000 and np.isfinite(y).all()
 thresholds=dict(A=.32765,B=float(np.quantile(y,.01,method='linear')),C=float(np.quantile(y,.001,method='linear')))
 profiles={n:current_profile(dict(id=n,algorithm=n,parameters={},configuration_name='最终配置'),10000) for n in NAMES}
 files=[R/'yield_estimation/model_lib'/f'{n.upper()}.py' for n in NAMES]+[R/'yield_estimation/model_lib/paper_common.py',R/'yield_estimation/evaluation/algorithm_config.py']
 plan=dict(thresholds_v=thresholds,profiles=profiles,seeds=SEEDS,budget=10000,quantile='numpy linear on 100000 real MC SNM; strict <',source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip(),core_hashes={str(f.relative_to(R)):file_sha(f) for f in files},runner_sha=file_sha(__file__),model_sha=SHA,real_data_sha=file_sha(S/'data_export/dataset/snm_v.npy'),reference_seed=2026120803,reference_batch=8192,xyce=0)
 write_json(O/'plan.json',plan);yp=model.predict(x)/1000;refs=[];rng=IndependentProcess(np.array(MEANS),.05,2026120803);pred=[]
 for first in range(0,1000000,8192):pred.append(model.predict(rng.sample(min(8192,1000000-first)))/1000)
 pred=np.concatenate(pred);np.save(O/'million_model_snm_v.npy',pred);assert int((pred<thresholds['A']).sum())==147922
 fresh=np.load(S/'model_v3/fresh_mc_test.npz');write_json(O/'fresh_keys.json',{k:list(fresh[k].shape) for k in fresh.files})
 for g,t in thresholds.items():
  kr=int((y<t).sum());kp=int((pred<t).sum());refs.append(dict(group=g,threshold_mv=t*1000,real_failures=kr,real_n=len(y),real_p=kr/len(y),real_ci=wilson(kr,len(y)),model_failures=kp,model_n=len(pred),model_p=kp/len(pred),model_ci=wilson(kp,len(pred))))
 boundary=[]
 for scope,xx,yy in [('十万MC（含开发数据，描述性）',x,y)]:
  pp=model.predict(xx)/1000
  for g,t in thresholds.items():
   for w in [.1,.5,1.]:
    mask=abs(yy-t)<=w/1000;e=abs(pp[mask]-yy[mask])*1000
    boundary.append(dict(scope=scope,group=g,halfwidth_mv=w,n=int(mask.sum()),mae_mv=float(e.mean()) if len(e) else None,p95_mv=float(np.quantile(e,.95)) if len(e) else None,false_success=int(((yy<t)&(pp>=t)&mask).sum()),false_failure=int(((yy>=t)&(pp<t)&mask).sum())))
 keys=fresh.files;xx=fresh[next(k for k in keys if fresh[k].ndim==2 and fresh[k].shape[1]==18)];yy=fresh[next(k for k in keys if fresh[k].ndim==1 and np.issubdtype(fresh[k].dtype,np.floating))];pp=model.predict(xx)/1000
 for g,t in thresholds.items():
  for w in [.1,.5,1.]:
   m=abs(yy-t)<=w/1000;e=abs(pp[m]-yy[m])*1000;boundary.append(dict(scope='已有独立MC测试集',group=g,halfwidth_mv=w,n=int(m.sum()),mae_mv=float(e.mean()) if len(e) else None,p95_mv=float(np.quantile(e,.95)) if len(e) else None,false_success=int(((yy<t)&(pp>=t)&m).sum()),false_failure=int(((yy>=t)&(pp<t)&m).sum())))
 write_json(O/'references.json',refs);csvout(O/'references.csv',refs);csvout(O/'boundary_errors.csv',boundary);print('FROZEN',refs,flush=True)
 return plan,model
def main():
 plan,model=prepare() if not (O/'plan.json').exists() else (load_json(O/'plan.json'),joblib.load(BASE/'fixed_model.joblib'))
 for f,h in plan['core_hashes'].items():assert file_sha(R/f)==h
 for g,t in plan['thresholds_v'].items():
  P.THRESHOLD_V=t
  for name in NAMES:
   for seed in SEEDS:
    d=O/'runs'/g/name/str(seed)
    if (d/'run_summary.json').exists():continue
    reuse=None
    if g=='A' and name in ['mc','hscs']:reuse=BASE/'runs'/name/str(seed)
    if g=='A' and name in ['ais','acs']:reuse=R/f'outputs/{"ais_r_mixture_v3_20261209" if name=="ais" else "acs_balanced_mixture_v3_20261210"}/runs'/str(seed)
    if reuse and (reuse/'run_summary.json').exists():
     s=load_json(reuse/'run_summary.json');assert s['model_sha256']==SHA and s['algorithm_parameter_queries']<=10000
     # Preserve and point to complete historical records, not retagged samples.
     if name in ['ais','acs']:
      cfg=load_json(reuse/'run_config.json')['profile']['paper_settings'];actual=plan['profiles'][name]['paper_settings'];assert all(actual[k]==v for k,v in cfg.items())
     if name=='hscs':
      cfgfile=reuse/'run_config.json'
      cfg=(load_json(cfgfile)['profile'] if cfgfile.exists() else next(p for p in load_json(S.parent/'frozen_plan/algorithm_queries.json')['estimators'] if p['algorithm']==name))['paper_settings']
      assert all(plan['profiles'][name]['paper_settings'][k]==v for k,v in cfg.items())
     d.mkdir(parents=True);write_json(d/'reuse.json',dict(directory=str(reuse),summary_sha=file_sha(reuse/'run_summary.json'),threshold_v=t));write_json(d/'run_summary.json',s)
    else:
     d.parent.mkdir(parents=True,exist_ok=True)
     s=mc(model,seed,t,d) if name=='mc' else P.run_one(model,SHA,plan['profiles'][name],seed,10000,d)
    print(g,name,seed,s['status'],s['estimate'],flush=True)
 print('ALL_TASKS_SAVED',flush=True)
if __name__=='__main__':main()
