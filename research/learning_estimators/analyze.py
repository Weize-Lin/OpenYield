"""Seven-method analysis from saved summaries and genuine cost-indexed curves."""
import argparse,csv,json,hashlib,time,gzip
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from research.surrogate.common import chinese_plot_family
NAMES=('mc','mnis','ais','acs','hscs','efial','opt')
COLORS=dict(zip(NAMES,('#606577','#6252f9','#0098b7','#9c5ed9','#be871b','#198754','#d35454')))
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def csvout(p,rows):
    if not rows:return
    keys=list(dict.fromkeys(k for r in rows for k in r))
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)
def table(rows,keys):
    def fmt(x):return '—' if x is None else f'{x:.6g}' if isinstance(x,float) else str(x)
    return '| '+' | '.join(keys)+' |\n|'+'|'.join(['---']*len(keys))+'|\n'+'\n'.join('| '+' | '.join(fmt(r.get(k)) for k in keys)+' |' for r in rows)
def export_curves(root,plan,out,overlays):
    count=0
    with gzip.open(out/'全部逐种子收敛点.csv.gz','wt',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=['group','algorithm','seed','total_cost','estimate']);writer.writeheader()
        for t in plan['tasks']:
            if t['action'] not in ('new','reuse'):continue
            d=overlays.get(t['id'], root/t['relative_output'] if t['action']=='new' else root/'legacy'/t['group']/t['algorithm']/str(t['seed']))
            for x in csv.DictReader((d/'curve.csv').open(encoding='utf-8-sig')):
                writer.writerow(dict(group=t['group'],algorithm=t['algorithm'],seed=t['seed'],total_cost=x['cost'],estimate=x['estimate']));count+=1
    return count

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--input',type=Path,required=True);parser.add_argument('--output',type=Path);parser.add_argument('--efial-cumulative',type=Path);a=parser.parse_args()
    root=a.input.resolve();out=(a.output or root/'analysis').resolve();out.mkdir(exist_ok=False);started=time.perf_counter()
    manifest=load(root/'analysis_files.json')
    for rel,v in manifest.items():
        p=root/rel
        if p.stat().st_size!=v['bytes'] or hashlib.sha256(p.read_bytes()).hexdigest()!=v['sha256']:raise ValueError('Evidence changed: '+rel)
    plan=load(root/'plan.json');refs={x['group']:x for x in plan['references']};states={x['id']:x for x in load(root/'task_status.json')}
    overlays={}
    if a.efial_cumulative:
        overlay=a.efial_cumulative.resolve();newplan=load(overlay/'plan.json')
        for rel,v in load(overlay/'compact_files_sha256.json').items():
            path=overlay/rel
            assert path.stat().st_size==v['bytes'] and hashlib.sha256(path.read_bytes()).hexdigest()==v['sha256'],rel
        assert newplan['model_sha']==plan['model_sha']
        newtasks={(t['group'],t['seed']):t for t in newplan['tasks'] if t['action']=='new'}
        assert len(newtasks)==60
        for t in plan['tasks']:
            if t['algorithm']!='efial' or t['action']!='new':continue
            updated=newtasks[t['group'],t['seed']]
            assert updated['budget']==t['budget'] and updated['threshold_v']==t['threshold_v']
            t.update(updated);t['executed_source']=newplan['source'];overlays[t['id']]=overlay/t['relative_output']
        states.update({x['id']:x for x in load(overlay/'task_status.json')})
        (out/'analysis_sources.json').write_text(json.dumps(dict(base_plan_sha256=hashlib.sha256((root/'plan.json').read_bytes()).hexdigest(),efial_plan_sha256=hashlib.sha256((overlay/'plan.json').read_bytes()).hexdigest(),efial_source=newplan['source'],policy='cumulative EFIAL replaces 60 primary rows; old256 retained separately'),indent=2))
        oldrows=[x for x in load(overlay/'comparison/summary.json')['rows'] if x['history']=='bounded256']
        csvout(out/'EFIAL_旧256点对照.csv',oldrows)
    rows=[];checks=[];curves={};statuses=[]
    for t in plan['tasks']:
        statuses.append(dict(id=t['id'],algorithm=t['algorithm'],group=t['group'],seed=t['seed'],action=t['action'],state=states[t['id']]['state']))
        if t['action'] not in ('new','reuse'):continue
        d=overlays.get(t['id'], root/t['relative_output'] if t['action']=='new' else root/'legacy'/t['group']/t['algorithm']/str(t['seed']))
        s=load(d/'run_summary.json');cfg=load(d/'run_config.json')
        assert cfg['budget']==t['budget'] and cfg['seed']==t['seed'] and cfg['threshold_v']==t['threshold_v'] and cfg['model_sha']==plan['model_sha']
        if t['action']=='new':assert cfg['profile']==t['profile'] and s['source_revision']==t.get('executed_source',plan['source'])
        assert s['total_queries']<=t['budget'] and s['model_queries']<=s['total_queries']
        g=t['group'];n=t['algorithm'];p=s['estimate'];ref=refs[g]['model_p'];ph=s['phase_queries'];w=s['weights'] or {};internal=s.get('algorithm_internal_model') or {}
        row=dict(group=g,algorithm=n,seed=t['seed'],status=s['status'],estimate=p,model_reference=ref,real_reference=refs[g]['real_p'],absolute_error_pp=100*abs(p-ref) if p is not None else None,relative_error_percent=100*abs(p-ref)/ref if p is not None else None,real_difference_pp=100*(p-refs[g]['real_p']) if p is not None else None,total_queries=s['total_queries'],model_queries=s['model_queries'],formal_samples=s['formal_samples'],contributing_samples=s['contributing_samples'],initial_failed_candidates=s['initial_failed_candidates'],initialization_queries=ph.get('initialization',0),recheck_queries=ph.get('recheck',0),search_queries=sum(v for k,v in ph.items() if k not in ('initialization','recheck','estimation')),formal_queries=ph.get('estimation',0),max_contribution_percent=100*w['max_contribution'] if w.get('max_contribution') is not None else None,weight_mean=w.get('mean'),weight_p99=w.get('p99'),weight_max=w.get('max'),seconds=s['seconds'],training_seconds=internal.get('training_seconds'),training_rows_processed=internal.get('training_rows_processed'),internal_prediction_rows=internal.get('prediction_rows'),internal_prediction_seconds=internal.get('prediction_seconds'),peak_rss_GiB=s.get('worker_peak_rss_KiB',0)/1024**2 if s.get('worker_peak_rss_KiB') is not None else None,source=s.get('source_revision','retained legacy source in run_config'),cost_source='run_summary.total_queries',timing_comparable_group='new_server_2threads' if t['action']=='new' else 'legacy_local_original_environment',error=s.get('error'))
        rows.append(row)
        raw=list(csv.DictReader((d/'curve.csv').open(encoding='utf-8-sig')))
        c=np.array([(int(x['cost']),float(x['estimate'])) for x in raw]).reshape(-1,2)
        assert len(c)==0 or (np.diff(c[:,0])>=0).all()
        curves[g,n,t['seed']]=c
        if len(c) and p is not None:assert np.isclose(c[-1,1],p,rtol=1e-8,atol=1e-12)
        for ck in load(d/'checkpoints.json'):
            q=ck['estimate'];cost=ck['cost']
            checks.append(dict(group=g,algorithm=n,seed=t['seed'],requested_cost=ck['requested_cost'],actual_estimate_cost=cost,estimate=q,relative_error_percent=100*abs(q-ref)/ref if q is not None else None,stage='pilot_only_target_MC' if n in ('mnis','efial','opt') and cost is not None and cost<=40000 else 'formal_available' if q is not None else 'no_estimate_yet'))
    assert len(rows)==420 and len({(x['group'],x['algorithm'],x['seed']) for x in rows})==420
    summary=[];sensitivity=[];checkpoint=[]
    for g in refs:
        for n in NAMES:
            rr=[x for x in rows if x['group']==g and x['algorithm']==n];ok=[x for x in rr if x['estimate'] is not None and x['status'] in ('complete','budget_exhausted')]
            v=np.array([x['estimate'] for x in ok]);err=abs(v-refs[g]['model_p']);con=[x['max_contribution_percent'] for x in ok if x['max_contribution_percent'] is not None]
            summary.append(dict(group=g,algorithm=n,available=len(ok),planned=len(rr),availability_percent=100*len(ok)/len(rr),mean_estimate_percent=100*float(v.mean()) if len(v) else None,MAE_pp=100*float(err.mean()) if len(v) else None,median_AE_pp=100*float(np.median(err)) if len(v) else None,MRE_percent=100*float(err.mean())/refs[g]['model_p'] if len(v) else None,std_pp=100*float(v.std(ddof=1)) if len(v)>1 else None,max_contribution_percent=max(con) if con else None,median_max_contribution_percent=float(np.median(con)) if con else None,mean_total_queries=float(np.mean([x['total_queries'] for x in rr])),mean_formal_samples=float(np.mean([x['formal_samples'] for x in rr])),total_recorded_seconds=sum(x['seconds'] for x in rr),mean_training_seconds=float(np.mean([x['training_seconds'] for x in rr])) if all(x['training_seconds'] is not None for x in rr) else None))
            for label,ref in zip(('low','point','high'),(refs[g]['model_ci'][0],refs[g]['model_p'],refs[g]['model_ci'][1])):
                sensitivity.append(dict(group=g,algorithm=n,reference_position=label,reference=ref,MRE_percent=100*float(np.mean(abs(v-ref)))/ref if len(v) else None))
            for b in (10000,20000,50000,100000):
                cc=[x for x in checks if x['group']==g and x['algorithm']==n and x['requested_cost']==b];valid=[x for x in cc if x['estimate'] is not None]
                checkpoint.append(dict(group=g,algorithm=n,requested_cost=b,available=len(valid),planned=20,MRE_percent=float(np.mean([x['relative_error_percent'] for x in valid])) if valid else None,cost_min=min(x['actual_estimate_cost'] for x in valid) if valid else None,cost_max=max(x['actual_estimate_cost'] for x in valid) if valid else None,stage=valid[0]['stage'] if valid and len({x['stage'] for x in valid})==1 else 'mixed_or_unavailable'))
        rank=sorted([x for x in summary if x['group']==g and x['available']==20],key=lambda x:x['MRE_percent'])
        for i,x in enumerate(rank):x['conditional_MRE_rank']=i+1
        for label in ('low','point','high'):
            rank=sorted([x for x in sensitivity if x['group']==g and x['reference_position']==label and x['MRE_percent'] is not None],key=lambda x:x['MRE_percent'])
            for i,x in enumerate(rank):x['rank']=i+1
    efficiency=[]
    for g in refs:
        for n in NAMES:
            cc=[x for x in checkpoint if x['group']==g and x['algorithm']==n]
            for limit in (5,10,20):
                eligible=[i for i in range(len(cc)) if all(x['available']==20 and x['MRE_percent']<=limit for x in cc[i:])];i=eligible[0] if eligible else None
                efficiency.append(dict(group=g,algorithm=n,target_MRE_percent=limit,earliest_grid_cost=cc[i]['requested_cost'] if i is not None else None,observed_points_after=len(cc)-i if i is not None else 0,stage=cc[i]['stage'] if i is not None else None,note='terminal_only' if i==len(cc)-1 else 'remaining_observed_checkpoints' if i is not None else 'not_reached'))
    for filename,rs in [('逐种子结果.csv',rows),('七算法三门限汇总.csv',summary),('预算检查点逐种子.csv',checks),('预算检查点汇总.csv',checkpoint),('参考区间敏感性.csv',sensitivity),('达到相同误差的成本.csv',efficiency),('全部480项状态.csv',statuses)]:csvout(out/filename,rs)
    export_curves(root,plan,out,overlays)
    plt.rcParams.update({'font.family':chinese_plot_family(),'axes.unicode_minus':False,'font.size':12,'svg.fonttype':'none'})
    seeds=list(range(2026112801,2026112821));seedcolors=plt.get_cmap('tab20')(np.linspace(0,1,20))
    def average(g,n,error=False):
        cc=[curves[g,n,s] for s in seeds if len(curves[g,n,s])]
        if not cc:return np.array([]),np.array([])
        lo=max(c[0,0] for c in cc);hi=min(c[-1,0] for c in cc);xx=np.unique(np.concatenate([c[:,0] for c in cc]));xx=xx[(xx>=lo)&(xx<=hi)]
        v=np.array([c[np.searchsorted(c[:,0],xx,side='right')-1,1] for c in cc])
        return xx,100*np.mean(abs(v-refs[g]['model_p'])/refs[g]['model_p'] if error else v,axis=0)
    def save(fig,name):
        fig.savefig(out/(name+'.png'),dpi=300,bbox_inches='tight',pad_inches=.2);fig.savefig(out/(name+'.svg'),bbox_inches='tight',pad_inches=.2);plt.close(fig)
    for g,ref in refs.items():
        for error in (False,True):
            fig,ax=plt.subplots(figsize=(13,7))
            for n in NAMES:
                x,y=average(g,n,error);ax.step(x,y,where='post',label=n.upper(),color=COLORS[n],lw=1.8)
            if not error:
                ax.axhline(100*ref['model_p'],ls='--',color='black',label='百万模型MC参考')
                ax.axhspan(*[100*v for v in ref['model_ci']],color='black',alpha=.08)
                ax.axhline(100*ref['real_p'],ls=':',color='#777777',label='十万真实电路MC比例')
            ax.set(title=f'{g}组 · 七算法 · 20种子'+('平均绝对相对误差' if error else '平均估计')+f' · 门限{ref["threshold_mv"]:.6f} mV',xlabel='累计总参数查询（含初始化、搜索、复查）',ylabel='平均绝对相对误差 / %' if error else '估计失效率 / %',xlim=(0,102000))
            ax.grid(alpha=.18);ax.legend(loc='upper center',bbox_to_anchor=(.5,-.16),ncol=3);fig.subplots_adjust(bottom=.28,top=.9);save(fig,g+('_七算法误差收敛' if error else '_七算法平均收敛'))
        fig,axes=plt.subplots(4,2,figsize=(17,18))
        for ax,n in zip(axes.flat,NAMES):
            for seed,color in zip(seeds,seedcolors):
                c=curves[g,n,seed]
                if len(c):ax.step(c[:,0],100*c[:,1],where='post',color=color,lw=.8,alpha=.85,label=str(seed))
            ax.axhline(100*ref['model_p'],ls='--',color='black');ax.set(title=n.upper(),xlabel='累计总查询',ylabel='估计失效率 / %');ax.grid(alpha=.15)
        axes.flat[-1].axis('off');handles,labels=axes.flat[0].get_legend_handles_labels();fig.legend(handles,labels,loc='lower center',ncol=5,fontsize=10);fig.suptitle(g+'组 · 七算法全部20种子，保留跃升与零估计',fontsize=18);fig.tight_layout(rect=(0,.08,1,.97));save(fig,g+'_全部种子')
        fig,ax=plt.subplots(figsize=(12,6));values=[[x['relative_error_percent'] for x in rows if x['group']==g and x['algorithm']==n and x['relative_error_percent'] is not None] for n in NAMES];ax.boxplot(values,showfliers=True);ax.set_xticks(range(1,len(NAMES)+1),[n.upper() for n in NAMES]);ax.set(title=g+'组 · 20种子误差分布',ylabel='绝对相对误差 / %');ax.grid(axis='y',alpha=.18);save(fig,g+'_跨种子误差')
    for n in NAMES:
        fig,ax=plt.subplots(figsize=(12,6))
        for g,color in zip(refs,('#347db2','#9c5ed9','#e28634')):
            x,y=average(g,n,True);ax.step(x,y,where='post',label=f'{g}组 · 参考{100*refs[g]["model_p"]:.4f}%',color=color)
        ax.set(title=n.upper()+' · 跨门限平均绝对相对误差',xlabel='累计总参数查询',ylabel='平均绝对相对误差 / %');ax.grid(alpha=.18);ax.legend();save(fig,n+'_跨门限误差')
    text='# 七算法三门限对照\n\n本轮新增EFIAL/OPT各60项，复用原五算法300项；FUSIS60项暂缓，没有伪装成失败或零估计。\n\n'
    if overlays:text='# 七算法三门限对照（累计EFIAL）\n\n主表采用累计EFIAL60项、保留OPT60项和原五算法300项；旧256点EFIAL另表保留，不混入主表。FUSIS60项暂缓。\n\n'
    for g in refs:
        text+=f'\n## {g}组：模型参考{100*refs[g]["model_p"]:.4f}%\n\n'+table([x for x in summary if x['group']==g],['algorithm','available','mean_estimate_percent','MAE_pp','MRE_percent','std_pp','max_contribution_percent'])+'\n'
    text+='\n## 比较口径\n\n- MAE_pp为百分点，MRE_percent为平均绝对相对误差；以固定模型百万MC为参考。真实电路MC差别另列，不混为算法误差。\n- 排序是本工况/预算/20种子下的描述性排序，参考区间敏感性表在低端/点估计/高端重新计算，没有将MC有限样本参考当精确真值。\n- 所有计划记录保留；不裁剪估计、权重或坏种子。成本从原始total_queries读取，另存更正表，原task_results.csv保留。\n- 新EFIAL/OPT在学校服务器、2线程执行；旧五算法在原本机环境执行。查询成本可比较，墙钟时间和峰值内存不能据此作公平跨硬件排名。\n- 一万/两万处MNIS、EFIAL、OPT只在先导阶段，阶段已标注，不能把早期MC表现称作正式重要性抽样加速。\n- 收敛均值来自实际成本上的阶梯函数，使用所有20种子的共同已观察区间，无插值平滑；完整尾部与跃升保留在全部种子图。终值以逐种子表为准。\n- 达到同误差的成本只比较既有四个检查点，终点才达标单列，不作提前稳定或精确加速倍数声明。\n- 权重分位数和贡献集中度复用已保存诊断，未重新审计全部抽样密度。\n'
    text+=f'\n原EFIAL/OPT执行基线{plan["source"]}；若使用累计EFIAL覆盖，其执行来源另见analysis_sources.json和逐种子source列。分析验证420项配置与文件哈希；本轮只读分析，所用EFIAL/OPT记录的累计查询{sum(x["total_queries"] for x in rows if x["algorithm"] in ("efial","opt")):,}。输入包中的完整成本更正表在derived/task_results_corrected.csv。\n'
    (out/'七算法对照说明.md').write_text(text);(out/'summary.json').write_text(json.dumps(dict(groups=summary,rows=rows,checkpoints=checkpoint,references=refs,analysis_seconds=time.perf_counter()-started),ensure_ascii=False,indent=2))
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()

