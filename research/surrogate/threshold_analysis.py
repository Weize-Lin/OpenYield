from pathlib import Path
import os,sys,json,csv,math,time,hashlib
os.environ.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib import font_manager
R=Path('/home/shammy/projects/OpenYield-fusion');O=R/'outputs/threshold_study_v3_20261217';sys.path.insert(0,str(R))
from research.surrogate.common import load_json,write_json,file_sha
from research.surrogate.threshold_study import csvout,NAMES,SEEDS
start=time.perf_counter();A=O/'analysis';A.mkdir(exist_ok=True);plan=load_json(O/'plan.json');refs={r['group']:r for r in load_json(O/'references.json')}
font_manager.fontManager.addfont('/mnt/c/Windows/Fonts/msyh.ttc');plt.rcParams.update({'font.family':font_manager.FontProperties(fname='/mnt/c/Windows/Fonts/msyh.ttc').get_name(),'axes.unicode_minus':False,'font.size':11})
colors=dict(zip(NAMES,['#606577','#6252f9','#0098b7','#9c5ed9','#be871b']));sc=['#347db2','#e28634','#54a269','#9867b4'];rows=[];curves={};curve_rows=[];weights=[]
for g in refs:
 for name in NAMES:
  for seed in SEEDS:
   d=O/'runs'/g/name/str(seed);s=load_json(d/'run_summary.json');reuse=load_json(d/'reuse.json') if (d/'reuse.json').exists() else None;source=Path(reuse['directory']) if reuse else d
   assert not reuse or file_sha(source/'run_summary.json')==reuse['summary_sha']
   init=load_json(source/'initialization.json') if (source/'initialization.json').exists() else {}
   events=[json.loads(v) for v in (source/'paper_trace.jsonl').read_text().splitlines()] if (source/'paper_trace.jsonl').exists() else []
   spheres=[e for e in events if e.get('event')=='sphere'];failed=init.get('found_failed_candidates',sum(e.get('failed',0) for e in spheres) if spheres else None)
   cc=list(csv.DictReader((source/'paper_estimates.csv').open(encoding='utf-8-sig'))) if (source/'paper_estimates.csv').exists() else []
   curve=np.array([(int(float(v.get('charged_draws',v.get('samples',0)))),float(v['pfail'])) for v in cc if v.get('pfail') not in ('',None)])
   if curve.size:curve=curve.reshape(-1,2);curves[g,name,seed]=curve
   else:curve=np.empty((0,2));curves[g,name,seed]=curve
   if s['estimate'] is not None:assert len(curve) and np.isclose(curve[-1,1],s['estimate'],rtol=1e-8,atol=1e-16),(g,name,seed)
   for x,y in curve:curve_rows.append(dict(group=g,algorithm=name,seed=seed,total_queries=int(x),estimate=y,absolute_relative_error=abs(y-refs[g]['model_p'])/refs[g]['model_p']))
   ww=[];contrib=[];formal=pilot=0
   for f in sorted(source.glob('estimation_*.npz')):
    z=np.load(f);w=np.exp(z['log_f']-z['log_g']);ww.extend(w);contrib.extend(w*z['indicator']);n=len(w)
    if 'stage' in z and str(z['stage'])=='pilot':pilot+=n
    else:formal+=n
   if ww:
    ww=np.asarray(ww);contrib=np.asarray(contrib)
    assert np.isclose(contrib.mean(),s['estimate'],rtol=1e-8,atol=1e-16)
    mx=float(contrib.max()/contrib.sum()) if contrib.sum()>0 else None
    weights.append(dict(group=g,algorithm=name,seed=seed,n=len(ww),weight_mean=float(ww.mean()),weight_min=float(ww.min()),weight_median=float(np.median(ww)),weight_p95=float(np.quantile(ww,.95)),weight_p99=float(np.quantile(ww,.99)),weight_max=float(ww.max()),largest_contribution_fraction=mx))
   else:mx=s.get('largest_contribution_fraction');weights.append(dict(group=g,algorithm=name,seed=seed,n=0,weight_mean=None,weight_min=None,weight_median=None,weight_p95=None,weight_p99=None,weight_max=None,largest_contribution_fraction=mx))
   p=s['estimate'];phase=s.get('phase_queries',{})
   rows.append(dict(group=g,algorithm=name,seed=seed,threshold_mv=refs[g]['threshold_mv'],model_reference=refs[g]['model_p'],status=s['status'],estimate=p,absolute_error_pp=100*abs(p-refs[g]['model_p']) if p is not None else None,relative_error=abs(p-refs[g]['model_p'])/refs[g]['model_p'] if p is not None else None,initial_failed_candidates=failed,initialization_queries=phase.get('initialization',0),recheck_queries=phase.get('recheck',0),total_queries=s.get('algorithm_parameter_queries'),formal_samples=formal or (s.get('formal_samples') if name!='mnis' else None),pilot_contributing_samples=pilot if name=='mnis' else 0,max_contribution_fraction=mx,seconds=s.get('wall_seconds'),reused=bool(reuse),source=str(source),error=s.get('error')))
csvout(A/'逐种子结果.csv',rows);csvout(A/'权重统计.csv',weights);csvout(A/'全部原始收敛点.csv',curve_rows)
summary=[]
for g in refs:
 for name in NAMES:
  rr=[r for r in rows if r['group']==g and r['algorithm']==name];v=[r for r in rr if r['estimate'] is not None]
  mean=lambda k:float(np.mean([r[k] for r in v])) if v else None
  summary.append(dict(group=g,algorithm=name,available=len(v),planned=4,mean_estimate_percent=100*mean('estimate') if v else None,MAE_pp=mean('absolute_error_pp'),median_AE_pp=float(np.median([r['absolute_error_pp'] for r in v])) if v else None,mean_relative_error_percent=100*mean('relative_error') if v else None,std_pp=100*float(np.std([r['estimate'] for r in v],ddof=1)) if len(v)>1 else None,mean_total_queries=float(np.mean([r['total_queries'] for r in rr])),max_contribution_percent=100*max(r['max_contribution_fraction'] or 0 for r in v) if v else None))
csvout(A/'五算法三门限汇总.csv',summary)
def average(g,n):
 cs=[curves[g,n,s] for s in SEEDS if len(curves[g,n,s])]
 if not cs:return np.array([]),np.array([]),0
 lo=max(c[0,0] for c in cs);hi=min(c[-1,0] for c in cs);grid=np.unique(np.concatenate([c[:,0] for c in cs]));grid=grid[(grid>=lo)&(grid<=hi)]
 return grid,np.mean([c[np.searchsorted(c[:,0],grid,side='right')-1,1] for c in cs],axis=0),len(cs)
def finish(fig,ax,title,ylabel,file):
 ax.set(xlabel='累计总参数查询（含初始化、复查与搜索）',ylabel=ylabel,title=title,xlim=(-50,10300));ax.set_xticks(range(0,10001,2000));ax.grid(alpha=.18);ax.legend(loc='upper center',bbox_to_anchor=(.5,-.18),ncol=3,fontsize=10);fig.subplots_adjust(bottom=.26,top=.88,left=.10,right=.96);fig.savefig(A/(file+'.png'),dpi=300,bbox_inches='tight',pad_inches=.2);fig.savefig(A/(file+'.svg'),bbox_inches='tight',pad_inches=.2);plt.close(fig)
for g,ref in refs.items():
 fig,ax=plt.subplots(figsize=(11,5.7))
 for n in NAMES:
  x,y,k=average(g,n)
  if k:ax.step(x,y*100,where='post',color=colors[n],marker='o' if len(x)==1 else None,label=f'{n.upper()}（{k}/4有估计）')
  else:ax.plot([],[],color=colors[n],label=f'{n.upper()}（0/4，无估计）')
 ax.axhline(ref['model_p']*100,color='black',ls='--',label='百万代理MC参考');ax.axhspan(*[100*v for v in ref['model_ci']],color='black',alpha=.08);ax.axhline(ref['real_p']*100,color='#888',ls=':',label='十万真实MC比例')
 finish(fig,ax,f'{g}组 · 门限{ref["threshold_mv"]:.6f} mV','估计失效率 / %',f'{g}组_五算法平均收敛')
 for n in NAMES:
  fig,ax=plt.subplots(figsize=(10,5.5))
  for seed,col in zip(SEEDS,sc):
   c=curves[g,n,seed]
   ax.step(c[:,0],c[:,1]*100,where='post',marker='o' if len(c)==1 else None,color=col,label=f'{seed}'+('：无估计' if not len(c) else ''))
  ax.axhline(ref['model_p']*100,color='black',ls='--',label='代理MC参考');finish(fig,ax,f'{g}组 · {n.upper()}四种子原始记录','估计失效率 / %',f'{g}_{n}_四种子')
for n in NAMES:
 fig,ax=plt.subplots(figsize=(10,5.5))
 for g,ls in zip(refs,['-','--',':']):
  x,y,k=average(g,n);e=[]
  if k:
   cs=[curves[g,n,s] for s in SEEDS if len(curves[g,n,s])];e=np.mean([abs(c[np.searchsorted(c[:,0],x,side='right')-1,1]-refs[g]['model_p'])/refs[g]['model_p'] for c in cs],axis=0)*100
  ax.step(x,e,where='post',marker='o' if len(x)==1 else None,color=colors[n],ls=ls,label=f'{g}组：参考{100*refs[g]["model_p"]:.4f}%（{k}/4）')
 finish(fig,ax,n.upper()+'跨门限相对误差','四种子平均绝对相对误差 / %',n+'_跨门限相对误差')
def table(rs,keys):
 def fmt(v):return '—' if v is None else f'{v:.6g}' if isinstance(v,float) else str(v)
 return '| '+' | '.join(keys)+' |\n|'+ '|'.join(['---']*len(keys))+'|\n'+'\n'.join('| '+' | '.join(fmt(r[k]) for k in keys)+' |' for r in rs)
text='# 三档失效门限对照\n\n'+table(list(refs.values()),['group','threshold_mv','real_failures','real_p','model_failures','model_p'])+'\n\n'+table(summary,['group','algorithm','available','mean_estimate_percent','MAE_pp','mean_relative_error_percent','std_pp'])
text+='\n\n## 读图与结论边界\n\n- A组MC/AIS/ACS/HSCS复用原轨迹16项；MNIS重新执行当前已迁入的最终先导混合路线4项，并与旧师兄配置四终值一致。B、C各20项均根据新门限完整执行。全部60项保留。\n- MNIS原流程仅在完整正式配额结束后发布估计，因此图中保留10000查询处的终点，不伪造中间收敛。其先导贡献入分母，与AIS/ACS初始化不入分母不同。\n- 均值及误差是有估计种子上的条件统计，可用数另列；无估计不填零。平均相对误差为逐种子绝对相对误差的均值，不是平均估计的相对误差。\n- B、C门限由十万MC本身分位数选取，恰好1%和0.1%是样本内构造结果，其Wilson区间只作描述，不是独立门限验收区间。代理百万MC重现原种子/8192批次，A组147922/1000000吻合。\n- boundary_errors.csv分别列十万MC描述性误差及已有2660独立MC测试点的近门限误差。它们不证明本轮新增偏远算法查询区域已获电路验证。\n'
for g in refs:text+=f'\n![{g}组平均收敛]({g}组_五算法平均收敛.png)\n'
(A/'三门限对照报告.md').write_text(text,encoding='utf-8');write_json(A/'summary.json',dict(groups=summary,runs=rows,analysis_seconds=time.perf_counter()-start,reused=sum(r['reused'] for r in rows),new_queries=sum(r['total_queries'] for r in rows if not r['reused'])))
html='<meta charset="utf-8"><title>三门限逐种子结果</title><label>筛选 <input id="q"></label><table border="1"><thead><tr>'+''.join('<th>'+k+'</th>' for k in rows[0])+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+str(v)+'</td>' for v in r.values())+'</tr>' for r in rows)+'</tbody></table><script>q.oninput=()=>document.querySelectorAll("tbody tr").forEach(r=>r.hidden=!r.textContent.toLowerCase().includes(q.value.toLowerCase()))</script>'
(A/'逐种子可筛选表.html').write_text(html,encoding='utf-8');print(json.dumps(summary,ensure_ascii=False,indent=2))
