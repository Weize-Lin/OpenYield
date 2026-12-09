"""Four fixed AIS-R-mixture tasks and comparison with saved R-AIS/MC."""
from pathlib import Path
import os,sys,json,csv,time,argparse,subprocess
os.environ.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',CUDA_VISIBLE_DEVICES='')
import numpy as np,joblib
R=Path(__file__).resolve().parents[3];sys.path.insert(0,str(R))
from yield_estimation.evaluation.surrogate.common import file_sha,load_json,write_json
from yield_estimation.evaluation.surrogate.predict import run_one
OLD=None  # Set by the required --baseline-dir argument.
MODEL=None;SHA='9b358d5af4a969047232d1ff3c14fb490647631486609955d90a6f2fb9ce1ab6'
SETTINGS=dict(method='r_mixture',centers=128,sphere_batch=128,radii=[1+.5*i for i in range(15)],formal_batch=640,
    gaussian_std_scale=.5,gaussian_per_center=4,target_per_round=128)
PROFILE=dict(id='AIS-R-mixture',algorithm='ais',mode='variant',paper_settings=SETTINGS)
SEEDS=list(range(2026112801,2026112805))
def csvout(p,rows):
    if not rows:return
    with p.open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def analyze(out):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    a=out/'analysis';a.mkdir(exist_ok=True);ref=load_json(OLD/'model_reference.json');p=ref['pfail'];rows=[];diagnostics=[];curves={}
    for seed in SEEDS:
        folder=out/'runs'/str(seed);s=load_json(folder/'run_summary.json');events=[json.loads(l) for l in (folder/'paper_trace.jsonl').read_text().splitlines()]
        for e in events:
            if e['event']=='mixture_diagnostics':
                diagnostics.append({k:e[k] for k in ['round','unique_centers','max_selection_probability','contribution_ess','round_largest_contribution_fraction','center_norm_min','center_norm_median','center_norm_max']}|dict(seed=seed))
        records=sorted(folder.glob('estimation_*.npz'));n=0;contributions=[]
        for path in records:
            r=np.load(path);snap=json.loads(str(r['proposal_json']));assert len(r['samples'])==640 and r['from_target'].sum()==128
            assert snap['kernel_std_scale']==.5 and snap['samples_per_kernel']==4 and snap['target_samples']==128
            assert np.max(r['log_f']-r['log_g'])<=np.log(5)+1e-12
            n+=640;contributions.extend(np.exp(r['log_f']-r['log_g'])*r['indicator'])
        assert n==s['formal_samples'] and s['algorithm_parameter_queries']<=10000
        if n:assert np.isclose(np.sum(contributions)/n,s['estimate'],rtol=1e-10)
        rows.append(dict(seed=seed,status=s['status'],estimate_percent=100*s['estimate'] if s['estimate'] is not None else None,
            absolute_error_pp=100*abs(s['estimate']-p) if s['estimate'] is not None else None,
            total_queries=s['algorithm_parameter_queries'],initialization=s['phase_queries'].get('initialization',0),recheck=s['phase_queries'].get('recheck',0),
            formal_samples=n,rounds=len(records),max_single_contribution_percent=100*s['largest_contribution_fraction'] if s['largest_contribution_fraction'] is not None else None,
            median_unique_centers=float(np.median([d['unique_centers'] for d in diagnostics if d['seed']==seed])) if n else None,
            seconds=s['wall_seconds']))
        with (folder/'paper_estimates.csv').open() as f:c=list(csv.DictReader(f))
        curves[seed]=(np.array([int(v['charged_draws']) for v in c]),np.array([float(v['pfail']) for v in c]))
    csvout(a/'四种子结果.csv',rows);csvout(a/'每轮中心与贡献.csv',diagnostics)
    with (OLD/'analysis/五算法逐种子结果.csv').open(encoding='utf-8-sig') as f:base=list(csv.DictReader(f))
    comparison=[]
    for name in ['mc','ais','AIS-R-mixture']:
        rr=rows if name=='AIS-R-mixture' else [r for r in base if r['algorithm']==name]
        vals=np.array([r['estimate_percent'] if name=='AIS-R-mixture' else 100*float(r['estimate']) for r in rr if (r.get('estimate_percent') is not None if name=='AIS-R-mixture' else r['estimate']!='')])
        err=np.abs(vals-p*100)
        comparison.append(dict(method=name,available=len(vals),planned=4,mean_estimate_percent=float(vals.mean()),mean_absolute_error_pp=float(err.mean()),
            median_absolute_error_pp=float(np.median(err)),std_pp=float(vals.std(ddof=1))))
    csvout(a/'与旧AIS和MC比较.csv',comparison)
    font=Path('/mnt/c/Windows/Fonts/msyh.ttc');
    if font.exists():
        font_manager.fontManager.addfont(str(font));plt.rcParams['font.family']=font_manager.FontProperties(fname=str(font)).get_name()
    plt.rcParams['axes.unicode_minus']=False
    fig,axes=plt.subplots(1,2,figsize=(13,5),layout='constrained')
    for ax,new,title in zip(axes,[False,True],['原R-AIS：32中心，每核1条','AIS-R-mixture：128中心，每核4条＋128目标']):
        have=[]
        for seed,color in zip(SEEDS,['#347db2','#e28634','#54a269','#9867b4']):
            if new:x,y=curves[seed]
            else:
                with (OLD/'runs/ais'/str(seed)/'paper_estimates.csv').open() as f:c=list(csv.DictReader(f))
                x=np.array([int(v['charged_draws']) for v in c]);y=np.array([float(v['pfail']) for v in c])
            have.append((x,y));ax.step(x,y*100,where='post',color=color,lw=1,label=str(seed))
        lo=max(x[0] for x,y in have);hi=min(x[-1] for x,y in have);grid=np.unique(np.concatenate([x[(x>=lo)&(x<=hi)] for x,y in have]))
        ax.step(grid,np.mean([y[np.searchsorted(x,grid,side='right')-1] for x,y in have],axis=0)*100,'k-',where='post',lw=2,label='四种子均值（共有成本区间）')
        ax.axhspan(*[v*100 for v in ref['interval95']],color='red',alpha=.12);ax.axhline(p*100,color='red',ls='--',label='模型MC参考14.7922%')
        ax.set_title(title);ax.set_xlim(0,10000);ax.set_xlabel('累计总参数查询（含初始化与复查）');ax.set_ylabel('估计失效率 / %');ax.grid(alpha=.15);ax.legend(fontsize=8)
    fig.suptitle('固定v3上的AIS组合方案对照｜同一种子同色，整套方案效果比较')
    fig.savefig(a/'AIS组合方案收敛对照.png',dpi=170);plt.close(fig)
    table=['| 种子 | 估计/% | 绝对误差/百分点 | 初始化 | 复查 | 正式条数 | 总查询 | 最大单样本贡献/% |','|---|---:|---:|---:|---:|---:|---:|---:|']
    for r in rows:table.append(f"| {r['seed']} | {r['estimate_percent']:.6f} | {r['absolute_error_pp']:.6f} | {r['initialization']} | {r['recheck']} | {r['formal_samples']} | {r['total_queries']} | {r['max_single_contribution_percent']:.6f} |")
    ctable=['| 方法 | 可用/计划 | 平均估计/% | 平均绝对误差/百分点 | 中位绝对误差/百分点 | 跨种子标准差/百分点 |','|---|---:|---:|---:|---:|---:|']
    for c in comparison:ctable.append(f"| {c['method']} | {c['available']}/4 | {c['mean_estimate_percent']:.6f} | {c['mean_absolute_error_pp']:.6f} | {c['median_absolute_error_pp']:.6f} | {c['std_pp']:.6f} |")
    text='# AIS-R-mixture组合方案结果\n\n固定v3、18维原工艺与正u0规则、327.65mV、四种子各10000总预算。使用原AIS生产初始化/测量/正式统计路径的显式工程变体，不改变原R-AIS默认入口。\n\n'+ '\n'.join(table)+'\n\n'+ '\n'.join(ctable)+'''

![收敛图](AIS组合方案收敛对照.png)

方法：每层128球面点直到找到至少128失效，取发现顺序前128并复查；每轮每核4条512高斯＋128目标，完整密度g=0.8q+0.2f，高斯标准差0.5σ/方差0.25σ²。全部640条按同一g加权，累计正式贡献除正式样本数；初始化和复查只计成本。系统重采样用一次随机起点和128等距位置，可合法重复。剩余预算放不下一整640条就结束。

这是组合方案整体效果，不能把改善分配给某一个参数；四种子结果不作普遍排名。每轮更新后不同中心数、最大选择概率、贡献ESS、中心距离及每轮最大贡献比例见每轮中心与贡献.csv。原始分布快照、全部正式权重与查询保留在runs；原权重未裁剪，≤5由混合密度产生。原R-AIS及MC复用此前结果。

本轮是固定预测函数上的算法检验，原模型电路适用范围说明保持原记录；不调用Xyce。
'''
    (a/'AIS组合方案结论.md').write_text(text,encoding='utf-8')
    write_json(a/'receipt.json',dict(results=rows,comparison=comparison,queries=sum(r['total_queries'] for r in rows),xyce=0,reference=p))
    print(json.dumps(dict(results=rows,comparison=comparison),ensure_ascii=False),flush=True)
def main(out):
    assert file_sha(MODEL)==SHA;out.mkdir(parents=True,exist_ok=False)
    revision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip()
    write_json(out/'plan.json',dict(name='AIS-R-mixture',profile=PROFILE,model_sha256=SHA,seeds=SEEDS,budget=10000,reference=str(OLD/'model_reference.json'),
        source=revision,files={n:file_sha(R/n) for n in ['yield_estimation/model_lib/AIS.py','yield_estimation/model_lib/paper_common.py','yield_estimation/model_lib/paper_settings.py']},serial=True,xyce=0))
    status=[]
    for seed in SEEDS:
        with (out/f'launcher_{seed}.log').open('w') as f:
            start=time.perf_counter();p=subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--worker',str(seed),'--output',str(out),'--baseline-dir',str(OLD)],cwd=R,stdout=f,stderr=subprocess.STDOUT,start_new_session=True)
            try:rc=p.wait(timeout=180)
            except subprocess.TimeoutExpired:
                import signal
                os.killpg(p.pid,signal.SIGTERM);rc=p.wait(timeout=10)
        s=out/'runs'/str(seed)/'run_summary.json'
        status.append(dict(seed=seed,exit_code=rc,seconds=time.perf_counter()-start,summary=load_json(s) if s.exists() else None));write_json(out/'status.json',status);print(json.dumps(status[-1]),flush=True)
    analyze(out)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,default=R/'outputs/ais_r_mixture_v3_20261209');p.add_argument('--worker',type=int);p.add_argument('--baseline-dir',type=Path,required=True);p.add_argument('--analyze-only',action='store_true');args=p.parse_args();out=args.output.resolve();OLD=args.baseline_dir.resolve();MODEL=OLD/'fixed_model.joblib'
    if args.analyze_only:
        analyze(out);sys.exit(0)
    if args.worker:
        assert file_sha(MODEL)==SHA
        print(json.dumps(run_one(joblib.load(MODEL),SHA,PROFILE,args.worker,10000,out/'runs'/str(args.worker))),flush=True)
    else:main(out)
