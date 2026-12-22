"""Compare restored cumulative EFIAL against frozen bounded-history runs."""
import argparse,json,csv,time,gzip
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from research.surrogate.common import chinese_plot_family
def load(p):return json.loads(p.read_text())
def read_curve(path):
    with path.open(encoding='utf-8-sig',newline='') as stream:return list(csv.DictReader(stream))
def csvout(p,rows):
    with p.open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
def main():
    arg=argparse.ArgumentParser();arg.add_argument('--root',type=Path,required=True);a=arg.parse_args();r=a.root;p=load(r/'plan.json');out=r/'comparison';out.mkdir(exist_ok=False)
    refs={x['group']:x for x in p['references']};rows=[];curves={};stages=[];integrity=[]
    by={t['paired_id']:t for t in p['tasks'] if t['action']=='reuse'}
    for t in p['tasks']:
        if t['action']!='new':continue
        old=by[t['id']];before=Path(old['directory']);after=r/t['relative_output']
        for label,directory in (('bounded256',before),('cumulative',after)):
            file=directory/'run_summary.json';s=load(file) if file.exists() else None
            row=dict(id=t['id'],group=t['group'],seed=t['seed'],history=label,status=s['status'] if s else 'missing_summary',estimate=s['estimate'] if s else None,total_queries=s['total_queries'] if s else None,formal_samples=s['formal_samples'] if s else None,seconds=s['seconds'] if s else None,max_contribution_percent=100*s['weights']['max_contribution'] if s and s['weights'] and s['weights']['max_contribution'] is not None else None,initial_failures=s.get('initial_failed_candidates') if s else None)
            rows.append(row)
            c=read_curve(directory/'curve.csv') if (directory/'curve.csv').exists() else []
            curves[t['group'],t['seed'],label]=np.array([(int(v['cost']),float(v['estimate'])) for v in c]).reshape(-1,2)
            for cost in (40000,50000,100000):
                valid=[v for v in c if int(v['cost'])<=cost]
                estimate=s['initial_failed_candidates']/s['phase_queries']['initialization'] if cost==40000 and s and s['phase_queries'].get('initialization')==40000 else float(valid[-1]['estimate']) if valid else None
                stages.append(dict(group=t['group'],seed=t['seed'],history=label,cost=cost,estimate=estimate))
        if not (after/'run_summary.json').exists() or load(after/'run_summary.json')['status'] not in ('complete','budget_exhausted'):continue
        with np.load(before/'queries.npz') as z:oldx=z['parameters']
        with np.load(after/'queries.npz') as z:newx=z['parameters'];snm=z['snm_v']
        with np.load(before/'contributions.npz') as z:oldtarget=z['from_target']
        with np.load(after/'contributions.npz') as z:newtarget=z['from_target']
        meta=load(after/'efial_failure_pool.json');pool=np.load(after/'efial_failure_pool.npy',mmap_mode='r')
        failures=newx[snm<t['threshold_v']]
        keep=np.array_equal(pool[:meta['used_count']],failures);pilot=np.array_equal(oldx[:40000],newx[:40000]);targets=np.array_equal(oldx[oldtarget],newx[newtarget]);first=np.array_equal(oldx[:40100],newx[:40100])
        assert keep and pilot and targets and first,(t['id'],keep,pilot,targets,first)
        integrity.append(dict(id=t['id'],retained_all_failures=keep,used_count=meta['used_count'],pilot_parameters_identical=pilot,all_target_draws_identical=targets,first_formal_batch_identical=first))
    summary=[]
    for g in refs:
        for label in ('bounded256','cumulative'):
            for cost in (40000,50000,100000):
                rr=[v for v in stages if v['group']==g and v['history']==label and v['cost']==cost and v['estimate'] is not None];x=np.array([v['estimate'] for v in rr]);ref=refs[g]['model_p']
                summary.append(dict(group=g,history=label,cost=cost,available=len(x),planned=20,mean_percent=100*float(x.mean()) if len(x) else None,MRE_percent=100*float(np.mean(abs(x-ref)))/ref if len(x) else None,MAE_pp=100*float(np.mean(abs(x-ref))) if len(x) else None,std_pp=100*float(x.std(ddof=1)) if len(x)>1 else None))
    for file,rr in (('runs.csv',rows),('stages.csv',stages),('summary.csv',summary),('paired_integrity.csv',integrity)):
        if rr:csvout(out/file,rr)
    plt.rcParams.update({'font.family':chinese_plot_family(),'font.size':11,'axes.unicode_minus':False})
    seedcolors=plt.get_cmap('tab20')(np.linspace(0,1,20))
    for g in refs:
        fig,axes=plt.subplots(1,2,figsize=(15,6),sharey=True)
        for ax,label,title in zip(axes,('bounded256','cumulative'),('旧版：最近256个失效点','恢复：累计全部失效点')):
            cc=[]
            for seed,color in zip(range(2026112801,2026112821),seedcolors):
                c=curves[g,seed,label]
                if len(c):ax.step(c[:,0],100*c[:,1],where='post',lw=.7,color=color);cc.append(c)
            if cc:
                lo=max(c[0,0] for c in cc);hi=min(c[-1,0] for c in cc);xx=np.unique(np.concatenate([c[:,0] for c in cc]));xx=xx[(xx>=lo)&(xx<=hi)]
                yy=np.mean([c[np.searchsorted(c[:,0],xx,side='right')-1,1] for c in cc],axis=0)
                ax.step(xx,100*yy,where='post',color='black',lw=2,label=f'{len(cc)}/20种子均值')
            ax.axhline(refs[g]['model_p']*100,color='red',ls='--',label='模型MC参考');ax.axhspan(*[v*100 for v in refs[g]['model_ci']],color='red',alpha=.06)
            ax.set(title=title,xlabel='累计总查询（含四万先导）',ylabel='估计失效率 / %');ax.grid(alpha=.2);ax.legend()
        fig.suptitle(g+'组 · 同预算EFIAL历史策略对照');fig.tight_layout();fig.savefig(out/(g+'_历史策略对照.png'),dpi=300);fig.savefig(out/(g+'_历史策略对照.svg'));plt.close(fig)
    (out/'summary.json').write_text(json.dumps(dict(rows=rows,groups=summary,integrity=integrity,execution_source=p['source']),indent=2))
    print(json.dumps(summary,indent=2))
if __name__=='__main__':main()

