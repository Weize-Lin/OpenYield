"""Build a source-linked diagnostic table; no sampling or solver calls."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import statistics


def load(path):return json.loads(Path(path).read_text())
def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def summarize(root,ais_reference=None):
    root=Path(root)
    sources={'ACS':root/'acs/math256/report.json','HSCS':root/'hscs/report.json'}
    if ais_reference:sources={'AIS(previous)':Path(ais_reference),**sources}
    records=[]
    actual={}
    for name,path in sources.items():
        obj=load(path);rows=obj['rows']
        actual[name]=sum(r.get('actual',r.get('submitted',0)) for r in rows)
        for variance,fraction in [(1e-5,0.),(1.,0.),(1.,.5)]:
            picked=[r for r in rows if r['variance']==variance and r['target_fraction']==fraction]
            values=[r['estimate'] for r in picked if r.get('estimate') is not None]
            truth=obj.get('truth',obj.get('plan',{}).get('truth'))
            effective=0. if variance==1e-5 else (.1 if fraction==0 else .55) if name=='HSCS' else fraction
            records.append(dict(algorithm=name,variance=variance,outer_target_fraction=fraction,effective_target_fraction=effective,
                planned=len(picked),estimates=len(values),mean=statistics.mean(values),median=statistics.median(values),
                mae=statistics.mean(abs(v-truth) for v in values),minimum=min(values),maximum=max(values),
                actual=sum(r.get('actual',r.get('submitted',0)) for r in picked),formal=sum(r['formal'] for r in picked),
                zero_estimates=sum(v==0 for v in values),values=values,truth=truth,source=str(path),sha256=digest(path)))
    control=load(root/'control/mc/report.json')
    return dict(schema_version=1,kind='cross_algorithm_mathematical_diagnostics',ranking_eligible=False,
      problem='N(0,I18), failure x[0]>1',truth=control['truth'],seeds=control['seeds'],budget_cap=control['budget'],
      rows=records,control=control,new_mathematical_rows=actual['ACS']+actual['HSCS']+control['actual'],
      reused_ais_rows=actual.get('AIS(previous)',0),new_xyce_rows_in_this_summary=0,
      interpretation='HSCS native nominal component and phase costs differ; the groups diagnose mechanisms and are not equal-policy rankings.')

def plot(report,path,font):
    import numpy as np
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    font_manager.fontManager.addfont(str(font))
    plt.rcParams.update({'font.family':font_manager.FontProperties(fname=str(font)).get_name(),'axes.unicode_minus':False,'font.size':10})
    names=list(dict.fromkeys(r['algorithm'] for r in report['rows']))
    colors=['#85948d','#23736b','#bc7744'];fig,axes=plt.subplots(1,2,figsize=(13,5.6),gridspec_kw={'width_ratios':[1.2,1]})
    x=np.arange(3);width=.24
    for i,name in enumerate(names):
        rows=[r for r in report['rows'] if r['algorithm']==name]
        axes[0].bar(x+(i-(len(names)-1)/2)*width,[r['mae']*100 for r in rows],width,label=name,color=colors[i])
    axes[0].axhline(report['control']['mae']*100,color='#444',linestyle='--',label='同题直接MC')
    axes[0].set_xticks(x,['方差1e-5\n外部目标混合0','方差1\n外部目标混合0','方差1\n外部目标混合50%']);axes[0].set_ylabel('平均绝对误差 / 百分点');axes[0].set_title('八个种子的误差平均值');axes[0].legend(fontsize=8)
    for i,name in enumerate(names):
        row=next(r for r in report['rows'] if r['algorithm']==name and r['variance']==1. and r['outer_target_fraction']==0.)
        axes[1].scatter([i+(j-3.5)*.04 for j in range(len(row['values']))],[v*100 for v in row['values']],s=32,color=colors[i],alpha=.8)
        axes[1].scatter([i],[row['mean']*100],marker='D',s=60,facecolors='none',edgecolors='black',zorder=5)
    axes[1].axhline(report['truth']*100,color='#444',linestyle='--');axes[1].set_xticks(range(len(names)),names);axes[1].set_ylabel('每轮失效率估计 / %');axes[1].set_title('方差1、不外混：逐轮结果\n空心菱形为均值')
    for ax in axes:ax.grid(axis='y',alpha=.18);ax.set_axisbelow(True);ax.spines[['top','right']].set_visible(False)
    fig.suptitle('答案已知的数学题：真实概率15.8655%，每轮上限256，八个种子',fontsize=13)
    fig.text(.05,.015,'AIS复用上一轮记录；HSCS后两组实际目标比例为10%和55%，其余两种为0%和50%。各方法正式分母与初始化成本另列。',fontsize=9)
    fig.tight_layout(rect=[0,.05,1,.94]);fig.savefig(path,dpi=180);plt.close(fig)

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--ais-reference',type=Path);p.add_argument('--font',type=Path)
    a=p.parse_args(argv);report=summarize(a.root,a.ais_reference);a.output.mkdir(parents=True,exist_ok=False)
    (a.output/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    fields=['algorithm','variance','outer_target_fraction','effective_target_fraction','planned','estimates','mean','median','mae','minimum','maximum','actual','formal','zero_estimates','source','sha256']
    with (a.output/'summary.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(report['rows'])
    if a.font:plot(report,a.output/'数学题设置诊断.png',a.font)
    print(json.dumps(dict(new_math=report['new_mathematical_rows'],reused_ais=report['reused_ais_rows'])))
    return 0
if __name__=='__main__':raise SystemExit(main())
