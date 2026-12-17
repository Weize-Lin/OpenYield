"""Continuous SNM backend. Uses the existing four sourced algorithms unchanged."""
import argparse,contextlib,csv,json,math,os,time
from pathlib import Path
import joblib
import numpy as np
from scipy.special import logsumexp
from .common import MEANS,THRESHOLD_V,file_sha,load_json,write_json,verify_files,wilson


def freeze_model(artifact,acceptance,policy,output):
    import shutil,sklearn,scipy
    acceptance=Path(acceptance);report=load_json(acceptance)
    if not report.get('passed') or file_sha(artifact)!=report['model_sha256'] or file_sha(policy)!=report['policy_sha256']:
        raise ValueError('Cannot freeze a model without matching passed independent acceptance')
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    shutil.copy2(artifact,output/'model.joblib');shutil.copy2(acceptance,output/'acceptance.json');shutil.copy2(policy,output/'policy.json')
    write_json(output/'model.json',dict(backend='predicted_snm',files={p.name:file_sha(p) for p in output.iterdir()},
        means=MEANS,relative_std=.05,u0_positive=True,input_order='6 device roles x [vth0,u0,voff], as dataset',
        model_output_unit='mV',backend_output_unit='V',threshold_v=THRESHOLD_V,
        preprocessing='inside frozen sklearn pipeline; never clipped or replaced by nearest neighbour',
        dependencies={'sklearn':sklearn.__version__,'numpy':np.__version__,'scipy':scipy.__version__},
        acceptance_scope=report['scope']))


class PredictionBench:
    def __init__(self,model,output,budget,model_hash):
        self.model,self.output,self.budget,self.model_hash=model,Path(output),budget,model_hash
        self.requested=self.computed=0;self.seconds=0.;self.calls=[];self.algorithm=None

    def run_mc_simulation(self,*,operation,target_row,target_col,mc_runs,vars):
        x=np.asarray(vars,dtype=float)
        if operation!='hold_snm' or (target_row,target_col)!=(0,0) or x.shape!=(mc_runs,18):
            raise ValueError('Frozen prediction scope is 1x1 6T Hold SNM at [0,0]')
        if not np.isfinite(x).all() or self.requested+mc_runs>self.budget:raise ValueError('Invalid query or budget exceeded')
        self.requested+=mc_runs
        started=time.perf_counter();values=np.asarray(self.model.predict(x),dtype=float).ravel()/1000
        self.seconds+=time.perf_counter()-started;self.computed+=mc_runs
        if len(values)!=mc_runs or not np.isfinite(values).all():raise ValueError('Model produced unusable SNM')
        phase=getattr(self.algorithm,'phase','unknown')
        index=len(self.calls);np.savez_compressed(self.output/f'prediction_{index:05d}.npz',parameters=x,snm_v=values)
        self.calls.append(dict(batch=index,phase=phase,rows=mc_runs,source='prediction',model_sha256=self.model_hash,xyce_processes=0))
        return values.reshape(-1,1),None,None,None


def make_algorithm(name,seed,settings,bench):
    from yield_estimation.evaluation.common import IndependentProcess
    from yield_estimation.model_lib.paper_common import configure_paper_run
    from yield_estimation.model_lib.paper_settings import normalize_paper_settings
    from yield_estimation.model_lib.MNIS import MNIS
    from yield_estimation.model_lib.AIS import AIS
    from yield_estimation.model_lib.ACS import ACS
    from yield_estimation.model_lib.HSCS import HSCS
    means=np.asarray(MEANS);target=IndependentProcess(means,.05,seed)
    bounds=np.vstack([means+8*target.sigma,means-8*target.sigma])
    if name in ('efial','fusis','opt'):
        from importlib import import_module
        cls=getattr(import_module('yield_estimation.model_lib.'+name.upper()),name.upper())
        a=cls(target,bench,seed=seed,operation='hold_snm')
        a.paper_settings=settings;a.indicator=lambda y:np.asarray(y)<THRESHOLD_V;bench.algorithm=a
        return a
    if name=='mnis':a=MNIS(bench,target,18,means,.01,1,32,64,10,.24,1,seed,IS_bound_on=False,
        target=(0,0),operation='hold_snm',initialization_bounds=bounds,proposal_variance=target.sigma**2)
    elif name=='ais':a=AIS(target,bench,1,False,18,initial_failed_data_num=32,sample_num_each_sphere=128,
        seed=seed,initialization_bounds=bounds)
    elif name=='acs':a=ACS(bench,18,1,False,target,1.,32,128,32,10,seed,initialization_bounds=bounds)
    elif name=='hscs':a=HSCS(target,bench,means,18,initial_failed_data_num=32,sample_num_each_sphere=128,
        seed=seed,IS_bound_on=False,num_rows=1,num_cols=1,initialization_bounds=bounds)
    else:raise ValueError('Choose MNIS, AIS, ACS or HSCS')
    a.operation='hold_snm';a.read_target=(0,0);a.indicator=lambda y:np.asarray(y)<THRESHOLD_V
    configure_paper_run(a,normalize_paper_settings(name,settings));bench.algorithm=a
    return a


def load_frozen(root):
    root=Path(root);manifest=load_json(root/'model.json');verify_files(root,manifest['files'])
    if not load_json(root/'acceptance.json')['passed']:raise ValueError('Model acceptance did not pass')
    import sklearn,scipy
    if manifest['dependencies']!={'sklearn':sklearn.__version__,'numpy':np.__version__,'scipy':scipy.__version__}:
        raise ValueError('Frozen prediction dependencies differ')
    return joblib.load(root/'model.joblib'),file_sha(root/'model.json')


def run_one(model,model_hash,profile,seed,budget,output):
    from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
    from yield_estimation.evaluation.research import InitializationInsufficient
    from yield_estimation.evaluation.common import source_revision
    source,dirty=source_revision()
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    bench=PredictionBench(model,output,budget,model_hash);a=make_algorithm(profile['algorithm'],seed,profile['paper_settings'],bench)
    started=time.perf_counter();status='complete';error=None;previous=Path.cwd()
    write_json(output/'run_config.json',dict(profile=profile,seed=seed,budget=budget,model_sha256=model_hash))
    try:
        os.chdir(output)
        with (output/'console.log').open('w') as log,contextlib.redirect_stdout(log):
            try:a.start_estimate(budget,strict_budget=True)
            except AlgorithmBudgetReached as exc:status='budget_exhausted';error=str(exc)
            except InitializationInsufficient as exc:status='no_estimate';error=str(exc)
            except Exception as exc:status='error';error=f'{type(exc).__name__}: {exc}'
    finally:os.chdir(previous)
    records=[r for r in getattr(a,'estimation_records',[]) if r['status']=='evaluated']
    formal=sum(len(r['samples']) for r in records);logs=[]
    for i,r in enumerate(records):
        np.savez_compressed(output/f'estimation_{i:05d}.npz',**r)
        logs.extend(np.where(r['indicator'],r['log_f']-r['log_g'],-np.inf).tolist())
    total=float(logsumexp(logs)) if logs else -np.inf
    estimate=(float(np.exp(total-math.log(formal))) if np.isfinite(total) else 0.) if formal else None
    largest=float(np.exp(np.max(logs)-total)) if np.isfinite(total) else None
    partial_estimate=estimate
    if profile['algorithm'] in ('efial','fusis','opt') and status=='error':estimate=None
    row=dict(partial_estimate=partial_estimate,algorithm=profile['algorithm'],seed=seed,status=status,error=error,estimate=estimate,
        algorithm_source_revision=source,algorithm_source_modified=dirty,
        backend='predicted_snm',model_sha256=model_hash,formal_samples=formal,
        algorithm_parameter_queries=getattr(a,'submitted_samples',0),model_requested_rows=bench.requested,
        actual_model_calculations=bench.computed,cache_enabled=False,xyce_processes=0,
        target_zero_queries=getattr(a,'zero_target_samples',0),phase_queries=getattr(a,'phase_samples',{}),
        algorithm_internal_model=getattr(a,'model_metrics',None),
        largest_contribution_fraction=largest,wall_seconds=time.perf_counter()-started,prediction_seconds=bench.seconds)
    write_json(output/'run_summary.json',row);write_json(output/'prediction_calls.json',bench.calls)
    return row


def model_reference(model_root,output,count=1000000,seed=2026120803):
    from yield_estimation.evaluation.common import IndependentProcess
    model,identity=load_frozen(model_root);rng=IndependentProcess(np.array(MEANS),.05,seed)
    failure=0;started=time.perf_counter()
    for first in range(0,count,8192):
        x=rng.sample(min(8192,count-first));failure+=int(np.sum(model.predict(x)/1000<THRESHOLD_V))
    write_json(output,dict(source='fixed_prediction_model_MC',model_sha256=identity,seed=seed,
        n=count,failures=failure,pfail=failure/count,interval95=wilson(failure,count),
        wall_seconds=time.perf_counter()-started,xyce_processes=0,batch_size=8192))


if __name__=='__main__':
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='action',required=True)
    f=sub.add_parser('freeze');f.add_argument('--artifact',type=Path,required=True);f.add_argument('--acceptance',type=Path,required=True);f.add_argument('--policy',type=Path,required=True);f.add_argument('--output',type=Path,required=True)
    r=sub.add_parser('run');r.add_argument('--model',type=Path,required=True);r.add_argument('--config',type=Path,required=True);r.add_argument('--output',type=Path,required=True)
    m=sub.add_parser('reference');m.add_argument('--model',type=Path,required=True);m.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    if a.action=='freeze':freeze_model(a.artifact,a.acceptance,a.policy,a.output)
    elif a.action=='reference':model_reference(a.model,a.output)
    else:
        config=load_json(a.config);model,h=load_frozen(a.model)
        verify_files(Path(__file__).resolve().parents[2],config['algorithm_file_hashes'])
        for seed in config['seeds']:
            for profile in config['estimators']:
                run_one(model,h,profile,seed,config['budget_per_algorithm'],a.output/profile['algorithm']/str(seed))
