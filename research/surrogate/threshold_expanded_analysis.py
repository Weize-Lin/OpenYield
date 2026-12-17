"""Analyze all scheduled runs, retaining no-estimate and error outcomes."""
from pathlib import Path
import os,json,csv,gzip,time,sys,shutil
os.environ.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
R=Path(__file__).resolve().parents[2];sys.path.insert(0,str(R))
from research.surrogate import threshold_expanded as E
from research.surrogate.common import load_json,write_json,file_sha
from research.surrogate.threshold_study import csvout,NAMES
O=E.O;A=O/'analysis';A.mkdir(exist_ok=True);plan=load_json(O/'plan.json');refs={r['group']:r for r in load_json(O/'references.json')};start=time.perf_counter()
rows=[];points=[];checkrows=[];curves={};total_bytes=files=0
for g in refs:
 for name in NAMES:
  for seed in E.SEEDS:
   d=O/'runs'/g/name/str(seed)
   if not (d/'run_summary.json').exists():raise RuntimeError('Missing planned run: '+str(d))
   s=load_json(d/'run_summary.json');assert s['total_queries']<=100000 and s['model_queries']<=s['total_queries'];p=s['estimate'];ref=refs[g]['model_p'];w=s['weights'];ph=s['phase_queries']
   row=dict(group=g,algorithm=name,seed=seed,status=s['status'],estimate=p,model_reference=ref,absolute_error_pp=100*abs(p-ref) if p is not None else None,relative_error_percent=100*abs(p-ref)/ref if p is not None else None,total_queries=s['total_queries'],model_queries=s['model_queries'],formal_samples=s['formal_samples'],contributing_samples=s['contributing_samples'],initial_failed_candidates=s['initial_failed_candidates'],initialization_queries=ph.get('initialization',0),recheck_queries=ph.get('recheck',0),search_queries=sum(v for k,v in ph.items() if k not in ['initialization','recheck','estimation']),formal_queries=ph.get('estimation',0),max_contribution_percent=100*w['max_contribution'] if w and w['max_contribution'] is not None else None,weight_mean=w.get('mean') if w else None,weight_p99=w.get('p99') if w else None,weight_max=w.get('max') if w else None,seconds=s['seconds'],error=s['error'])
   rows.append(row)
   c=list(csv.DictReader((d/'curve.csv').open(encoding='utf-8-sig'))) if (d/'curve.csv').exists() else [];curves[g,name,seed]=np.array([(int(r['cost']),float(r['estimate'])) for r in c]).reshape(-1,2)
   for r in c:points.append(dict(group=g,algorithm=name,seed=seed,total_cost=int(r['cost']),estimate=float(r['estimate']),relative_error_percent=100*abs(float(r['estimate'])-ref)/ref))
   for r in load_json(d/'checkpoints.json'):
    checkrows.append(dict(group=g,algorithm=name,seed=seed,requested_cost=r['requested_cost'],actual_estimate_cost=r['cost'],estimate=r['estimate'],relative_error_percent=100*abs(r['estimate']-ref)/ref if r['estimate'] is not None else None,scope=r.get('scope','latest_completed_batch_at_or_before_budget'),pilot_samples=r.get('pilot_samples'),formal_samples=r.get('formal_samples'),formal_target_fraction=r.get('formal_target_fraction')))
assert len(rows)==300 and len({(r['group'],r['algorithm'],r['seed']) for r in rows})==300
summary=[];checks=[]
for g in refs:
 for n in NAMES:
  rr=[r for r in rows if r['group']==g and r['algorithm']==n];ok=[r for r in rr if r['estimate'] is not None and r['status'] in ['complete','budget_exhausted']];pp=np.array([r['estimate'] for r in ok]);err=abs(pp-refs[g]['model_p']);cc=[r['max_contribution_percent'] for r in ok if r['max_contribution_percent'] is not None]
  summary.append(dict(group=g,algorithm=n,available=len(ok),planned=20,availability_percent=5*len(ok),mean_estimate_percent=100*float(pp.mean()) if len(pp) else None,MAE_pp=100*float(err.mean()) if len(pp) else None,median_AE_pp=100*float(np.median(err)) if len(pp) else None,MRE_percent=100*float(err.mean())/refs[g]['model_p'] if len(pp) else None,std_pp=100*float(pp.std(ddof=1)) if len(pp)>1 else None,relative_std_percent=100*float(pp.std(ddof=1))/refs[g]['model_p'] if len(pp)>1 else None,mean_total_queries=float(np.mean([r['total_queries'] for r in rr])),mean_formal_samples=float(np.mean([r['formal_samples'] for r in rr])),max_contribution_percent=max(cc) if cc else None,median_max_contribution_percent=float(np.median(cc)) if cc else None,total_seconds=sum(r['seconds'] for r in rr)))
  for budget in E.CHECKS:
   rr=[r for r in checkrows if r['group']==g and r['algorithm']==n and r['requested_cost']==budget];ok=[r for r in rr if r['estimate'] is not None]
   checks.append(dict(group=g,algorithm=n,requested_cost=budget,available=len(ok),planned=20,MRE_percent=float(np.mean([r['relative_error_percent'] for r in ok])) if ok else None,cost_min=min(r['actual_estimate_cost'] for r in ok) if ok else None,cost_max=max(r['actual_estimate_cost'] for r in ok) if ok else None))
efficiency=[]
for g in refs:
 for n in NAMES:
  rr=[r for r in checks if r['group']==g and r['algorithm']==n]
  for limit in [10,20]:
   eligible=[i for i,r in enumerate(rr) if all(v['available']==20 and v['MRE_percent']<=limit for v in rr[i:])];i=eligible[0] if eligible else None
   efficiency.append(dict(group=g,algorithm=n,target_mean_relative_error_percent=limit,earliest_grid_cost=rr[i]['requested_cost'] if i is not None else None,subsequent_grid_points=len(rr)-i if i is not None else 0,stage_at_first=('pilot_only_MC' if n=='mnis' and rr[i]['requested_cost']<=40000 else 'formal_available') if i is not None else None,note='last point only; no sustained-speed claim' if i==len(rr)-1 else 'all remaining observed budget checkpoints meet criterion' if i is not None else 'not reached on planned checkpoint grid'))
for r in summary:
 mc=next(v for v in summary if v['group']==r['group'] and v['algorithm']=='mc');r['relative_MRE_to_MC']=r['MRE_percent']/mc['MRE_percent'] if r['MRE_percent'] is not None and mc['MRE_percent'] else None
for filename,values in [('逐种子结果.csv',rows),('全部原始收敛点.csv',points),('预算检查点逐种子.csv',checkrows),('五算法三门限汇总.csv',summary),('预算检查点汇总.csv',checks),('达到相同误差的成本.csv',efficiency)]:csvout(A/filename,values)
old=load_json(R/'outputs/threshold_study_v3_20261217/analysis/summary.json')['runs'];paired=[]
for g in refs:
 for n in NAMES:
  before=[r for r in old if r['group']==g and r['algorithm']==n];after=[r for r in rows if r['group']==g and r['algorithm']==n and r['seed']<=2026112804]
  bo={r['seed']:r for r in before};an={r['seed']:r for r in after};common=[s for s in bo if bo[s]['estimate'] is not None and an[s]['estimate'] is not None]
  paired.append(dict(group=g,algorithm=n,old_available=sum(r['estimate'] is not None for r in before),new_available=sum(r['estimate'] is not None for r in after),common_available=len(common),old_MRE_common_percent=float(np.mean([100*abs(bo[s]['estimate']-refs[g]['model_p'])/refs[g]['model_p'] for s in common])) if common else None,new_MRE_common_percent=float(np.mean([an[s]['relative_error_percent'] for s in common])) if common else None,old_mean_cost=float(np.mean([r['total_queries'] for r in before])),new_mean_cost=float(np.mean([r['total_queries'] for r in after]))))
csvout(A/'原四种子前后配置对照.csv',paired)
from research.surrogate.common import chinese_plot_family
plt.rcParams.update({'font.family':chinese_plot_family(),'axes.unicode_minus':False,'font.size':11})
colors=dict(zip(NAMES,['#606577','#6252f9','#0098b7','#9c5ed9','#be871b']));seedcolors=plt.get_cmap('tab20')(np.linspace(0,1,20))
def averaged(g,n,relative=False):
 cs=[curves[g,n,s] for s in E.SEEDS if len(curves[g,n,s])]
 if not cs:return np.array([]),np.array([]),0
 lo=max(c[0,0] for c in cs);hi=min(c[-1,0] for c in cs);x=np.unique(np.concatenate([c[:,0] for c in cs]));x=x[(x>=lo)&(x<=hi)];v=np.array([c[np.searchsorted(c[:,0],x,side='right')-1,1] for c in cs])
 return x,np.mean(abs(v-refs[g]['model_p'])/refs[g]['model_p'] if relative else v,axis=0),len(cs)
def figsave(fig,ax,name,ylabel,legendcols=3):
 ax.set(xlabel='累计总参数查询（含初始化、复查与搜索）',ylabel=ylabel,xlim=(0,103000));ax.grid(alpha=.18);ax.ticklabel_format(axis='x',style='plain');ax.legend(loc='upper center',bbox_to_anchor=(.5,-.17),ncol=legendcols,fontsize=9);fig.subplots_adjust(bottom=.31,top=.88,left=.11,right=.97);fig.savefig(A/(name+'.png'),dpi=300,bbox_inches='tight',pad_inches=.18);fig.savefig(A/(name+'.svg'),bbox_inches='tight',pad_inches=.18);plt.close(fig)
for g,ref in refs.items():
 fig,ax=plt.subplots(figsize=(12,6))
 for n in NAMES:
  x,y,k=averaged(g,n);ax.step(x,y*100,where='post',color=colors[n],label=f'{n.upper()}（{k}/20）')
 ax.axhline(100*ref['model_p'],color='black',ls='--',label='百万代理MC参考');ax.axhspan(*[100*v for v in ref['model_ci']],color='black',alpha=.08);ax.axhline(100*ref['real_p'],color='#888',ls=':',label='十万真实MC比例');ax.set_title(f'{g}组 · 20种子均值 · 门限{ref["threshold_mv"]:.6f} mV');figsave(fig,ax,g+'组_五算法平均收敛','估计失效率 / %')
 for n in NAMES:
  fig,ax=plt.subplots(figsize=(12,7))
  for seed,col in zip(E.SEEDS,seedcolors):
   c=curves[g,n,seed];ax.step(c[:,0],c[:,1]*100,where='post',color=col,lw=1.,alpha=.85,label=str(seed)+(' 无估计' if not len(c) else ''))
  ax.axhline(100*ref['model_p'],color='black',ls='--',label='模型MC参考');ax.set_title(g+'组 · '+n.upper()+' · '+('实际配额校正前缀 · ' if n=='mnis' else '')+'全部20种子');figsave(fig,ax,f'{g}_{n}_20种子','估计失效率 / %',5)
for n in NAMES:
 fig,ax=plt.subplots(figsize=(12,6))
 for g,col in zip(refs,['#347db2','#9c5ed9','#e28634']):
  x,y,k=averaged(g,n,True);ax.step(x,y*100,where='post',color=col,label=f'{g}组 参考{100*refs[g]["model_p"]:.4f}%（{k}/20）')
 ax.set_title(n.upper()+' · 跨门限平均绝对相对误差');figsave(fig,ax,n+'_跨门限相对误差','平均绝对相对误差 / %')
for p in O.rglob('*'):
 if p.is_file():total_bytes+=p.stat().st_size;files+=1
def tab(rs,keys):
 def fmt(v):return '—' if v is None else f'{v:.6g}' if isinstance(v,float) else str(v)
 labels=dict(group='门限组',algorithm='算法',available='有估计数',mean_estimate_percent='平均估计/%',MRE_percent='平均绝对相对误差/%',std_pp='种子标准差/百分点',max_contribution_percent='最大单样本贡献/%',requested_cost='预算位置',cost_min='实际估计成本最小值',cost_max='实际估计成本最大值',target_mean_relative_error_percent='目标相对误差/%',earliest_grid_cost='最早达标位置',subsequent_grid_points='此后观察点数',stage_at_first='当时阶段',old_available='原版有估计/4',new_available='新版有估计/4',common_available='共同有效数',old_MRE_common_percent='原版共同种子误差/%',new_MRE_common_percent='新版共同种子误差/%')
 return '| '+' | '.join(labels.get(k,k) for k in keys)+' |\n|'+'|'.join(['---']*len(keys))+'|\n'+'\n'.join('| '+' | '.join(fmt(r[k]) for k in keys)+' |' for r in rs)
text='# 扩大预算后的三门限模型对照\n\n'+tab(summary,['group','algorithm','available','mean_estimate_percent','MRE_percent','std_pp','max_contribution_percent'])+'\n\n## 四个预算位置\n\n'+tab(checks,['group','algorithm','requested_cost','available','MRE_percent','cost_min','cost_max'])
text+='\n\n## 实际口径\n\n- 20种子为2026112801—2026112820；五算法×三门限共300项。每项100000总查询上限；初始化、复查、搜索和正式阶段全部计费。AIS/ACS/HSCS每层1024，其余算法参数不变，默认生产配置未改。\n- 本轮同时扩大总预算、球面候选数和重复次数，属于一套扩大规模配置，不把前后变化单独归因于某一个因素。旧四种子/10000结果保留。\n- MNIS总先导40000；一万、两万位置只有先导MC估计。正式阶段前缀按实际已取得的高斯和目标样本配额计算f/g，再与先导0/1贡献按实际数量合并；100000终点与原生产终值一致。它们是十万任务的中途观察，不是重新执行不同总预算且仍占40%先导的实验。\n- 其他算法只用预算位置前已经完成的完整批次；actual_estimate_cost记录真实位置，不伪称正好10000/20000/50000。无估计保留空白与可用率。\n- 达到相同误差的成本只在四个固定检查点比较，要求此后各已记录检查点均达标；若只在终点达标则单列，不宣称提前稳定收敛。相同种子不代表各算法使用相同参数。\n- 误差对固定模型百万MC参考计算，参考区间见references.json；低失效率参考本身有抽样不确定性。真实电路尾部门限独立样本稀少的限制沿用上轮，不借本轮扩大模型查询消除。\n- queries.npz仅存一份实际模型输入及预测值；query_index.json与contribution_index.json.gz将贡献关联回同一输入。contributions.npz保留完整密度、支持与标签。原生初始化和分布过程压缩保存，不保存重复请求/预测参数表、不生成逐样本图片。\n'
text+='\n\n## 相同误差下的成本\n\nMNIS若在四万之前达到条件，stage_at_first标为pilot_only_MC，表示先导MC表现，不能解释为重要性抽样提前收敛。\n\n'+tab(efficiency,['group','algorithm','target_mean_relative_error_percent','earliest_grid_cost','subsequent_grid_points','stage_at_first'])
text+='\n\n## 原四种子的前后对照\n\n只在共同有估计的种子上比较误差，两边全部可用数另列。种子相同不宣称输入相同。本轮同时改变规模和球面数量，不能独立归因。\n\n'+tab(paired,['group','algorithm','old_available','new_available','common_available','old_MRE_common_percent','new_MRE_common_percent'])
text+='\n\n## 如何读收敛图\n\n均值曲线使用真实批次成本位置的并集和阶梯函数，不做平滑；只画各有估计种子的共同已观测成本区间。各任务最终成本略有不同，因此终值均值以汇总表为准，完整尾部均保留在20种子原始图和CSV。\n'
for g in refs:
 rr=[r for r in summary if r['group']==g];mc=next(r for r in rr if r['algorithm']=='mc');valid=[r for r in rr if r['algorithm']!='mc' and r['available']==20]
 text+=f'\n{g}组：MC平均相对误差{mc["MRE_percent"]:.3f}%。'
 if valid:
  best=min(valid,key=lambda r:r['MRE_percent']);text+=f'加速配置中最低为{best["algorithm"].upper()}的{best["MRE_percent"]:.3f}%；这是本工况20种子的结果。'
 text+='\n'
text+=f'\n\n实际算法请求合计{sum(r["total_queries"] for r in rows):,}；实际模型计算{sum(r["model_queries"] for r in rows):,}；任务记录运行时间合计{sum(r["seconds"] for r in rows):.1f}秒。当前实验输出{files}文件、{total_bytes/1024**3:.3f}GiB（不含后续报告本身）；Xyce为0。\n'
text+='\n## 复跑\n\n```bash\ncd /home/shammy/projects/OpenYield-fusion\n/home/shammy/miniconda3/envs/openyield/bin/python -m research.surrogate.threshold_expanded run\n/home/shammy/miniconda3/envs/openyield/bin/python -m research.surrogate.threshold_expanded_analysis\n```\n执行入口跳过已有完整任务；发现半成品目录会停止而不覆盖或自动补跑。\n'
(A/'扩大预算三门限结论.md').write_text(text,encoding='utf-8');write_json(A/'summary.json',dict(groups=summary,checkpoints=checks,efficiency=efficiency,rows=rows,total_queries=sum(r['total_queries'] for r in rows),model_queries=sum(r['model_queries'] for r in rows),task_seconds=sum(r['seconds'] for r in rows),analysis_seconds=time.perf_counter()-start,bytes=total_bytes,files=files))
from research.surrogate.common import verify_historical_sources
write_json(A/'source_verification.json',verify_historical_sources(R,plan['core_hashes'],plan['source']))
assert file_sha((O/'execution_source/threshold_expanded.py') if (O/'execution_source/threshold_expanded.py').exists() else R/'research/surrogate/threshold_expanded.py')==plan['runner_sha']
from research.surrogate.threshold_study import BASE,SHA,O as OLD_OUTPUT
assert file_sha(BASE/'fixed_model.joblib')==SHA==plan['model_sha']
assert load_json(O/'references.json')==load_json(OLD_OUTPUT/'references.json')
for r in rows:
 if r['weight_max'] is not None:assert r['weight_max'] <= {'mc':1,'mnis':5,'ais':5,'acs':5,'hscs':10}[r['algorithm']]*(1+1e-10)
print(json.dumps(summary,ensure_ascii=False,indent=2))
D=Path(os.environ.get('OPENYIELD_STUDY_EXPORT',O/'delivery'));D.mkdir(exist_ok=True);shutil.copytree(A,D/'analysis',dirs_exist_ok=True)
for filename in ['plan.json','references.json','recording_checks.json','controller.log']:shutil.copy2(O/filename,D/filename)
