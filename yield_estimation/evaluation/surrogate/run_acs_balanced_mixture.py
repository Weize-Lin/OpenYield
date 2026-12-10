"""ACS-balanced-mixture fixed-v3 experiment; saved baselines are read-only."""
import os
os.environ.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',CUDA_VISIBLE_DEVICES='')
from pathlib import Path
import sys,json,csv,argparse,subprocess,time,signal
import numpy as np,joblib
from .common import file_sha,load_json,write_json
from .predict import run_one
R=Path(__file__).resolve().parents[3]
SHA='9b358d5af4a969047232d1ff3c14fb490647631486609955d90a6f2fb9ce1ab6'
SEEDS=list(range(2026112801,2026112805))
PROFILE=dict(id='ACS-balanced-mixture',algorithm='acs',mode='variant',paper_settings=dict(
 method='balanced_mixture',centers=128,sphere_batch=128,radii=[1+.5*i for i in range(15)],
 cluster_starts=5,max_clusters=8,per_cluster=16,gaussian_per_round=512,target_per_round=128,formal_batch=640))

def savecsv(p,rows):
    if not rows:return
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def analyze(out,baseline,ais):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    a=out/'analysis';a.mkdir(exist_ok=True)
    ref=load_json(baseline/'model_reference.json');p=ref['pfail']
    rows=[];clusters=[];pools=[];curves=[]
    for seed in SEEDS:
        d=out/'runs'/str(seed);summary=d/'run_summary.json'
        s=load_json(summary) if summary.exists() else dict(status='missing_summary',estimate=None)
        val=s.get('estimate')
        rows.append(dict(seed=seed,status=s['status'],estimate_percent=100*val if val is not None else None,
          error_pp=100*abs(val-p) if val is not None else None,total_queries=s.get('algorithm_parameter_queries'),
          initialization=s.get('phase_queries',{}).get('initialization'),recheck=s.get('phase_queries',{}).get('recheck'),
          formal_samples=s.get('formal_samples'),max_contribution_percent=100*s['largest_contribution_fraction'] if s.get('largest_contribution_fraction') is not None else None))
        trace=d/'paper_trace.jsonl'
        for line in trace.read_text().splitlines() if trace.exists() else []:
            e=json.loads(line)
            if e['event']=='balanced_sampling':
                for k in range(e['cluster_count']):
                    clusters.append(dict(seed=seed,round=e['round'],cluster=k,clusters=e['cluster_count'],
                       retained_points=e['retained_per_cluster'][k],gaussian_mass=e['cluster_mass'][k],
                       actual_gaussian_samples=e['gaussian_per_cluster'][k],max_kernel_weight=e['max_kernel_weight']))
            if e['event']=='balanced_pool':
                pools.append({k:e[k] for k in ['round','candidate_count','new_failed_rows','new_unique_candidates','retained_old','selected_new','cluster_count','max_kernel_weight']}|dict(seed=seed))
        records=sorted(d.glob('estimation_*.npz'));contributions=[]
        for rec in records:
            z=np.load(rec);snap=json.loads(str(z['proposal_json']))
            assert len(z['samples'])==640 and z['from_target'].sum()==128
            assert snap['covariance_z']=='identity' and snap['gaussian_samples']==512
            weights=np.exp(z['log_f']-z['log_g']);assert weights.max()<=5+1e-12
            contributions.extend(weights*z['indicator'])
        if val is not None:
            assert len(contributions)==s['formal_samples'] and np.isclose(np.sum(contributions)/len(contributions),val,rtol=1e-10)
        f=d/'paper_estimates.csv'
        c=list(csv.DictReader(f.open())) if f.exists() else []
        curves.append((seed,np.array([int(v['charged_draws']) for v in c]),np.array([float(v['pfail']) for v in c])))
    savecsv(a/'四种子结果.csv',rows);savecsv(a/'每轮每簇份额与抽样.csv',clusters);savecsv(a/'历史池更新.csv',pools)
    old=list(csv.DictReader((baseline/'analysis/五算法逐种子结果.csv').open(encoding='utf-8-sig')))
    ais_rows=list(csv.DictReader((ais/'analysis/四种子结果.csv').open(encoding='utf-8-sig')))
    groups=[('旧ACS',[100*float(v['estimate']) for v in old if v['algorithm']=='acs' and v['estimate']!='']),
      ('MC',[100*float(v['estimate']) for v in old if v['algorithm']=='mc' and v['estimate']!='']),
      ('AIS-R-mixture',[float(v['estimate_percent']) for v in ais_rows if v['estimate_percent']!='']),
      ('ACS-balanced-mixture',[v['estimate_percent'] for v in rows if v['estimate_percent'] is not None])]
    comparison=[]
    for name,vs in groups:
        v=np.array(vs);err=abs(v-p*100)
        comparison.append(dict(method=name,available=len(v),planned=4,mean_percent=float(v.mean()) if len(v) else None,
         mean_absolute_error_pp=float(err.mean()) if len(v) else None,median_absolute_error_pp=float(np.median(err)) if len(v) else None,
         std_pp=float(v.std(ddof=1)) if len(v)>1 else None))
    savecsv(a/'方法比较.csv',comparison)
    font=Path('/mnt/c/Windows/Fonts/msyh.ttc')
    if font.exists():
        font_manager.fontManager.addfont(str(font));plt.rcParams['font.family']=font_manager.FontProperties(fname=str(font)).get_name()
    plt.rcParams['axes.unicode_minus']=False
    fig,ax=plt.subplots(figsize=(10,5),layout='constrained')
    valid=[]
    for (seed,x,y),color in zip(curves,['#347db2','#e28634','#54a269','#9867b4']):
        if len(x):ax.step(x,y*100,where='post',label=str(seed),color=color);valid.append((x,y))
        else:ax.plot([],[],color=color,label=str(seed)+'：无估计')
    if valid:
        lo=max(x[0] for x,y in valid);hi=min(x[-1] for x,y in valid)
        grid=np.unique(np.concatenate([x[(x>=lo)&(x<=hi)] for x,y in valid]))
        ax.step(grid,np.mean([y[np.searchsorted(x,grid,side='right')-1] for x,y in valid],axis=0)*100,where='post',color='black',lw=2,label='有估计种子均值（共同成本区间）')
    ax.axhspan(*[100*v for v in ref['interval95']],color='red',alpha=.12)
    ax.axhline(p*100,color='red',ls='--',label='固定模型MC参考14.7922%')
    ax.set(xlabel='累计总模型查询（含初始化、复查）',ylabel='估计失效率 / %',title='ACS-balanced-mixture四种子真实收敛',xlim=(0,10000));ax.grid(alpha=.2);ax.legend()
    fig.savefig(a/'ACS组合方案收敛.png',dpi=170);plt.close(fig)
    write_json(a/'receipt.json',dict(results=rows,comparison=comparison,total_queries=sum(v['total_queries'] or 0 for v in rows),reference=ref))
    def table(records):
        if not records:return ''
        keys=list(records[0]);return '| '+' | '.join(keys)+' |\n|'+ '|'.join(['---']*len(keys))+'|\n'+'\n'.join('| '+' | '.join('' if v[k] is None else str(v[k]) for k in keys)+' |' for v in records)
    (a/'ACS组合方案结论.md').write_text('# ACS-balanced-mixture组合结果\n\n'+table(rows)+'\n\n'+table(comparison)+'\n\n每轮簇数、保留点数、份额与实际抽样数见每轮每簇份额与抽样.csv；历史池更新另表。原始分布、输入和贡献保存在runs。比较整套组合方案，不归因单一改动。参考是固定模型MC估计。\n\n![收敛](ACS组合方案收敛.png)\n',encoding='utf-8')
    print(json.dumps(dict(results=rows,comparison=comparison),ensure_ascii=False),flush=True)

def main(args):
    out=args.output.resolve();baseline=args.baseline_dir.resolve();ais=args.ais_dir.resolve();model=baseline/'fixed_model.joblib'
    assert file_sha(model)==SHA
    if args.worker:
        print(json.dumps(run_one(joblib.load(model),SHA,PROFILE,args.worker,10000,out/'runs'/str(args.worker))),flush=True);return
    if args.analyze_only:analyze(out,baseline,ais);return
    out.mkdir(parents=True,exist_ok=False)
    revision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip()
    write_json(out/'plan.json',dict(profile=PROFILE,seeds=SEEDS,budget=10000,source=revision,model_sha256=SHA,reference=load_json(baseline/'model_reference.json'),
      source_files={f:file_sha(R/f) for f in ['yield_estimation/model_lib/ACS.py','yield_estimation/model_lib/paper_common.py','yield_estimation/model_lib/paper_settings.py']},serial=True,xyce=0))
    statuses=[]
    for seed in SEEDS:
        cmd=[sys.executable,'-m','yield_estimation.evaluation.surrogate.run_acs_balanced_mixture','--baseline-dir',str(baseline),'--ais-dir',str(ais),'--output',str(out),'--worker',str(seed)]
        with (out/f'launcher_{seed}.log').open('w') as f:
            start=time.perf_counter();proc=subprocess.Popen(cmd,cwd=R,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
            try:rc=proc.wait(timeout=180)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid,signal.SIGTERM)
                try:rc=proc.wait(timeout=10)
                except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);rc=proc.wait()
        statuses.append(dict(seed=seed,exit_code=rc,seconds=time.perf_counter()-start));write_json(out/'status.json',statuses);print(statuses[-1],flush=True)
    analyze(out,baseline,ais)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--baseline-dir',type=Path,required=True);p.add_argument('--ais-dir',type=Path,required=True)
    p.add_argument('--output',type=Path,default=R/'outputs/acs_balanced_mixture_v3_20261210');p.add_argument('--worker',type=int);p.add_argument('--analyze-only',action='store_true');main(p.parse_args())
