"""Large fixed-model comparison; production sampling and algorithms unchanged."""
import os
_threads=os.environ.get('OPENYIELD_NUM_THREADS','1')
os.environ.update(OMP_NUM_THREADS=_threads,OPENBLAS_NUM_THREADS=_threads,MKL_NUM_THREADS=_threads,CUDA_VISIBLE_DEVICES='')
from pathlib import Path
import contextlib,json,gzip,time,sys,subprocess,traceback,shutil
import numpy as np
import joblib
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R))
from research.surrogate import threshold_study as T
from research.surrogate.common import file_sha,load_json,write_json,MEANS
from yield_estimation.model_lib.paper_common import PaperRuntime,GaussianProposal
from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
from yield_estimation.evaluation.research import InitializationInsufficient
from yield_estimation.evaluation.algorithm_config import current_profile
from yield_estimation.evaluation.common import IndependentProcess
from yield_estimation.model_lib.MC import MC
O=Path(os.environ.get('OPENYIELD_EXPANDED_OUTPUT',R/'outputs/threshold_expanded_v3_20261217'));BUDGET=100000;SEEDS=list(range(2026112801,2026112821));CHECKS=[10000,20000,50000,100000]

class CompactBench:
    def __init__(self,model,budget):
        self.model,self.budget=model,budget;self.requested=self.computed=0;self.seconds=0.;self.algorithm=None;self.calls=[];self.x=[];self.y=[]
    def run_mc_simulation(self,*,operation,target_row,target_col,mc_runs,vars):
        x=np.asarray(vars,dtype=float)
        if operation!='hold_snm' or (target_row,target_col)!=(0,0) or x.shape!=(mc_runs,18) or not np.isfinite(x).all() or self.requested+mc_runs>self.budget:raise ValueError('Invalid fixed-model request')
        start=time.perf_counter();y=np.asarray(self.model.predict(x)).reshape(-1)/1000;self.seconds+=time.perf_counter()-start
        if len(y)!=mc_runs or not np.isfinite(y).all():raise ValueError('Invalid model answer')
        self.calls.append(dict(start=self.requested,stop=self.requested+mc_runs,phase=getattr(self.algorithm,'phase','unknown')))
        self.x.append(x.copy());self.y.append(y.copy());self.requested+=mc_runs;self.computed+=mc_runs
        return y[:,None],None,None,None
    def save(self,path):
        np.savez_compressed(path/'queries.npz',parameters=np.vstack(self.x) if self.x else np.empty((0,18)),snm_v=np.concatenate(self.y) if self.y else np.array([]))
        write_json(path/'query_index.json',self.calls)

@contextlib.contextmanager
def compact_recording(path):
    """Only consolidate recording; no random calls, measurements or budget changes."""
    old_save=np.savez_compressed;old_emit=PaperRuntime.emit
    def save(file,*args,**kwargs):
        if Path(file).name.startswith('paper_request_'):return
        return old_save(file,*args,**kwargs)
    with gzip.open(path/'paper_trace.jsonl.gz','wt',encoding='utf-8') as stream:
        def emit(runtime,event,**data):
            row=dict(event=event,**data);runtime.trace.append(row);stream.write(json.dumps(row,allow_nan=False)+'\n')
        np.savez_compressed=save;PaperRuntime.emit=emit
        try:yield
        finally:np.savez_compressed=old_save;PaperRuntime.emit=old_emit

def mnis_prefix(a,records,cost):
    """Pilot uses f; formal prefix uses actual observed Gaussian/target quotas."""
    pilot=[r for r in records if r.get('stage')=='pilot'];formal=[r for r in records if r.get('stage')!='pilot']
    ip=np.concatenate([r['indicator'] for r in pilot]);npilot=min(cost,len(ip));nf=min(max(0,cost-len(ip)),sum(len(r['samples']) for r in formal))
    contributions=ip[:npilot].astype(float)
    if nf:
        x=np.vstack([r['samples'] for r in formal])[:nf];lf=np.concatenate([r['log_f'] for r in formal])[:nf];ii=np.concatenate([r['indicator'] for r in formal])[:nf];ft=np.concatenate([r['from_target'] for r in formal])[:nf]
        snap=json.loads(formal[0]['proposal_json']);q=GaussianProposal(a.f_norm,snap['centers_z'],std_scale=snap.get('kernel_std_scale',1.));lq=q.log_pdf(x);alpha=float(ft.mean())
        lg=lq if alpha==0 else lf if alpha==1 else np.logaddexp(lq+np.log1p(-alpha),lf+np.log(alpha))
        contributions=np.r_[contributions,ii*np.exp(lf-lg)]
    return dict(cost=npilot+nf,estimate=float(contributions.mean()),pilot_samples=npilot,formal_samples=nf,formal_target_fraction=float(ft.mean()) if nf else None,max_contribution=float(contributions.max()/contributions.sum()) if contributions.sum() else None,scope='retrospective_actual_prefix_strata; not a separate budget-specific configuration')

def save_estimates(a,b,path):
    records=[r for r in getattr(a,'estimation_records',[]) if r['status']=='evaluated']
    if not records:return records,[],[]
    # Each supported formal/pilot sample maps to one existing model query, never duplicated parameters.
    pools={p:[i for i,c in enumerate(b.calls) if c['phase']==p] for p in {c['phase'] for c in b.calls}};used={p:0 for p in pools};index=[]
    for r in records:
        phase='initialization' if r.get('stage')=='pilot' else 'estimation';i=pools[phase][used[phase]];used[phase]+=1;sup=r['support'];assert np.array_equal(r['samples'][sup],b.x[i]);assert np.array_equal(r['delays'][sup],b.y[i])
        index.append(dict(query_batch=i,draws=len(sup),stage=r.get('stage','formal'),status=r['status'],proposal_json=r.get('proposal_json')))
    offsets=np.r_[0,np.cumsum([len(r['samples']) for r in records])]
    np.savez_compressed(path/'contributions.npz',offsets=offsets,log_f=np.concatenate([r['log_f'] for r in records]),log_g=np.concatenate([r['log_g'] for r in records]),indicator=np.concatenate([r['indicator'] for r in records]),support=np.concatenate([r['support'] for r in records]),from_target=np.concatenate([r.get('from_target',np.zeros(len(r['samples']),bool)) for r in records]))
    unsupported=[r['samples'][~r['support']] for r in records if not r['support'].all()]
    if unsupported:np.savez_compressed(path/'unsupported_inputs.npz',parameters=np.vstack(unsupported))
    with gzip.open(path/'contribution_index.json.gz','wt',encoding='utf-8') as f:json.dump(index,f)
    w=np.concatenate([np.exp(r['log_f']-r['log_g']) for r in records]);c=w*np.concatenate([r['indicator'] for r in records]);weights=dict(count=len(w),mean=float(w.mean()),p50=float(np.median(w)),p95=float(np.quantile(w,.95)),p99=float(np.quantile(w,.99)),max=float(w.max()),max_contribution=float(c.max()/c.sum()) if c.sum() else None)
    return records,c,weights

def one(model,profile,seed,threshold,path,budget=BUDGET,compact=True):
    path.mkdir(parents=True,exist_ok=False);start=time.perf_counter();name=profile['algorithm'];b=CompactBench(model,budget);a=None;error=None;status='complete';previous=Path.cwd();T.P.THRESHOLD_V=threshold
    if name=='mc':
        target=IndependentProcess(np.array(MEANS),.05,seed);a=MC(target,b,np.array(MEANS),18,1,initial_num=64,sample_num=64,seed=seed,IS_bound_on=False,target=(0,0),use_legacy_bounds=False,operation='hold_snm');a.phase='estimation'
    else:a=T.make(name,seed,profile['paper_settings'],b)
    a.indicator=lambda y:np.asarray(y)<threshold;b.algorithm=a
    write_json(path/'run_config.json',dict(profile=profile,seed=seed,budget=budget,threshold_v=threshold,model_sha=T.SHA,algorithm_hashes=load_json(O/'plan.json')['core_hashes'] if (O/'plan.json').exists() else {}))
    try:
        os.chdir(path)
        with (path/'console.log').open('w') as stream,contextlib.redirect_stdout(stream),compact_recording(path) if compact else contextlib.nullcontext():
            try:
                if name=='mc':a.start_estimate(budget,fixed_budget=True)
                else:a.start_estimate(budget,strict_budget=True)
            except AlgorithmBudgetReached as exc:status='budget_exhausted';error=str(exc)
            except InitializationInsufficient as exc:status='no_estimate';error=str(exc)
            except Exception as exc:status='error';error=f'{type(exc).__name__}: {exc}';traceback.print_exc(file=stream)
    finally:os.chdir(previous)
    b.save(path);records,c,weights=save_estimates(a,b,path);curve=[];checks=[]
    if name=='mc':
        yy=np.concatenate(b.y);cum=np.cumsum(yy<threshold);curve=[dict(cost=call['stop'],estimate=float(cum[call['stop']-1]/call['stop'])) for call in b.calls];n=len(yy);estimate=float(cum[-1]/n);weights=dict(count=n,mean=1.,p50=1.,p95=1.,p99=1.,max=1.,max_contribution=1/int(cum[-1]) if cum[-1] else None)
    elif records:
        estimate=float(np.mean(c))
        if name=='mnis':
            curve=[mnis_prefix(a,records,k) for k in range(1000,getattr(a,'submitted_samples',0)+1,1000)]
            assert np.isclose(curve[-1]['estimate'],estimate,rtol=1e-10,atol=1e-14)
            checks=[dict(requested_cost=k,**mnis_prefix(a,records,k)) for k in CHECKS if k<=getattr(a,'submitted_samples',0)]
        else:
            import csv
            curve=[dict(cost=int(v['charged_draws']),estimate=float(v['pfail'])) for v in csv.DictReader((path/'paper_estimates.csv').open()) if v['pfail'] not in ('','None')] if (path/'paper_estimates.csv').exists() else []
            if curve:assert np.isclose(curve[-1]['estimate'],estimate,rtol=1e-9,atol=1e-14)
    else:estimate=None
    if name!='mnis' or not checks:
        checks=[]
        for k in CHECKS:
            valid=[v for v in curve if v['cost']<=k];checks.append(dict(requested_cost=k,**(valid[-1] if valid else dict(cost=None,estimate=None))))
    partial_estimate=estimate
    if name in ('efial','fusis','opt') and status=='error':estimate=None
    initialization=load_json(path/'initialization.json') if (path/'initialization.json').exists() else {};phase=getattr(a,'phase_samples',{'estimation':b.requested})
    row=dict(partial_estimate=partial_estimate,algorithm=name,seed=seed,status=status,error=error,estimate=estimate,total_queries=getattr(a,'submitted_samples',b.requested),model_queries=b.requested,phase_queries=phase,contributing_samples=sum(len(r['samples']) for r in records) if records else (b.requested if name=='mc' else 0),formal_samples=sum(len(r['samples']) for r in records if r.get('stage')!='pilot') if records else (b.requested if name=='mc' else 0),initial_failed_candidates=initialization.get('found_failed_candidates'),weights=weights,seconds=time.perf_counter()-start,prediction_seconds=b.seconds,xyce=0,algorithm_internal_model=getattr(a,'model_metrics',None))
    # Preserve native initialization and trace content, compressed; original older experiments unchanged.
    for f in [path/'initialization.json',path/'paper_trace.jsonl']:
        if f.exists():
            with f.open('rb') as src,gzip.open(str(f)+'.gz','wb') as dst:shutil.copyfileobj(src,dst)
            f.unlink()
    T.csvout(path/'curve.csv', [{k:v[k] for k in ['cost','estimate']} for v in curve]);write_json(path/'checkpoints.json',checks);write_json(path/'run_summary.json',row)
    return row

def prepare():
    old=load_json(T.O/'plan.json');profiles={n:current_profile(dict(id=n,algorithm=n,parameters={'sphere_batch':1024} if n in ['ais','acs','hscs'] else {},configuration_name='十万预算扩大初始化'),BUDGET) for n in T.NAMES}
    core={f:file_sha(R/f) for f in old['core_hashes']};assert core==old['core_hashes'];assert file_sha(T.BASE/'fixed_model.joblib')==T.SHA

    if (O/'plan.json').exists():raise FileExistsError('Frozen plan exists; use run to resume, not prepare')
    O.mkdir(parents=True,exist_ok=True);plan=dict(budget=BUDGET,seeds=SEEDS,thresholds_v=old['thresholds_v'],profiles=profiles,core_hashes=core,model_sha=T.SHA,source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip(),runner_sha=file_sha(__file__),checkpoints=CHECKS,max_queries=30000000,storage='queries once + log densities/indicators and index; compressed native traces; no request/prediction duplicate arrays',mnis_prefix='pilot I; formal f divided by actual prefix q/f quota density; combine all contributing samples by their actual counts; prefixes of 100k trajectory, not independent 40%-pilot runs',xyce=0)
    write_json(O/'plan.json',plan);shutil.copy2(T.O/'references.json',O/'references.json');return plan

def test():
    """Same production loops and RNG, only storage differs; plus independent prefix math."""
    class Constant:
        def predict(self,x):return np.full(len(x),300.)
    target=IndependentProcess(np.array(MEANS),.05,123);rng=np.random.default_rng(2);pilot=target.sample(40);center=np.array(MEANS)+target.sigma*.4;q=GaussianProposal(target,np.full((1,18),.4));x=q.sample(48,rng);y=target.sample(12);draw=np.vstack([x,y]);f=target.log_pdf(draw);g=GaussianProposal(target,np.full((1,18),.4),target_fraction=.2).log_pdf(draw)
    class Algorithm:pass
    a=Algorithm();a.f_norm=target;rr=[dict(samples=pilot,indicator=np.arange(40)%3==0,stage='pilot'),dict(samples=draw,indicator=np.arange(60)%4==0,log_f=f,log_g=g,from_target=np.r_[np.zeros(48,bool),np.ones(12,bool)],proposal_json=json.dumps(q.snapshot()),stage='formal')]
    from scipy.stats import norm
    for cost in [10,20,50,100]:
        z=mnis_prefix(a,rr,cost);nf=max(0,cost-40);manual=sum(rr[0]['indicator'][:min(cost,40)])
        if nf:
            xx=draw[:nf];lf=target.log_pdf(xx);lq=norm.logpdf((xx-np.array(MEANS))/target.sigma-.4).sum(axis=1)-np.log(target.sigma).sum();alpha=max(0,nf-48)/nf;lg=lq if alpha==0 else np.logaddexp(lq+np.log1p(-alpha),lf+np.log(alpha));manual+=np.sum(rr[1]['indicator'][:nf]*np.exp(lf-lg))
        assert np.isclose(z['estimate'],manual/cost,rtol=1e-12)
    root=O/'recording_checks';root.mkdir(parents=True,exist_ok=True);results=[]
    for name in T.NAMES:
        p=current_profile(dict(id=name,algorithm=name,parameters={'sphere_batch':1024} if name in ['ais','acs','hscs'] else {}),4000)
        outputs=[]
        for compact in [False,True]:
            d=root/(name+('_compact' if compact else '_native'));row=one(Constant(),p,123,.32765,d,4000,compact);outputs.append((row,d))
        r0,d0=outputs[0];r1,d1=outputs[1]
        assert r0['status']==r1['status'] and r0['total_queries']==r1['total_queries'] and r0['estimate']==r1['estimate']
        with np.load(d0/'queries.npz') as z0,np.load(d1/'queries.npz') as z1:
            assert all(np.array_equal(z0[k],z1[k]) for k in z0.files)
        assert not list(d1.glob('paper_request_*.npz'));results.append(dict(algorithm=name,same_inputs=True,same_estimate=True,status=r1['status'],queries=r1['total_queries']))
    write_json(O/'recording_checks.json',dict(prefix_math_checks=4,production_storage_pairs=results));print('CHECKS_OK',results,flush=True)

def main():
    import argparse
    p=argparse.ArgumentParser();p.add_argument('action',choices=['prepare','check','run']);args=p.parse_args()
    if args.action=='prepare':print(prepare());return
    if args.action=='check':test();return
    plan=load_json(O/'plan.json');assert all(file_sha(R/f)==h for f,h in plan['core_hashes'].items());assert file_sha(__file__)==plan['runner_sha'];model=joblib.load(T.BASE/'fixed_model.joblib');start=time.perf_counter();i=0
    for g,t in plan['thresholds_v'].items():
        for name in T.NAMES:
            for seed in SEEDS:
                i+=1;d=O/'runs'/g/name/str(seed)
                if (d/'run_summary.json').exists():continue
                if d.exists():raise RuntimeError('Incomplete task retained; inspect before continuing: '+str(d))
                d.parent.mkdir(parents=True,exist_ok=True);s=one(model,plan['profiles'][name],seed,t,d)
                print(f'{i}/300 {g} {name} {seed} {s["status"]} p={s["estimate"]} queries={s["total_queries"]} seconds={s["seconds"]:.2f} elapsed={time.perf_counter()-start:.1f}',flush=True)
    assert all(file_sha(R/f)==h for f,h in plan['core_hashes'].items());print('ALL_300_SAVED',flush=True)
if __name__=='__main__':main()
