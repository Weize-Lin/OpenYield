"""Independent true-query audit and four-panel cost/convergence reporting."""
import argparse,csv,json
from pathlib import Path
import joblib
import numpy as np
from .common import file_sha,load_json,write_json,read_records,input_sha
from .model import metrics,assess_limits


def audit(artifact,region_file,region_manifest,data_root,policy_path,output):
    """Input is saved real-circuit records, never model self-reported confidence."""
    from .model import dataset
    x,y,split,_=dataset(data_root);used={input_sha(v) for v,s in zip(x,split) if s!='test'}
    manifest=load_json(region_manifest);policy=load_json(policy_path)
    if file_sha(region_file)!=manifest['npz_sha256']:raise ValueError('True region file changed')
    evidence=manifest.get('evidence',{})
    if not evidence:raise ValueError('Real query observations need source file hashes')
    a=np.load(region_file,allow_pickle=False);xx=a['parameters'];yy=a['snm_v'];algorithm=a['algorithm'];phase=a['phase']
    if xx.shape!=(len(yy),18):raise ValueError('True query dimensions differ')
    predictions=joblib.load(artifact).predict(xx)/1000;groups=[]
    expected={name:set(phases) for name,phases in policy['required_query_regions'].items()}
    for name,phases in expected.items():
        for stage in sorted(phases):
            mask=(algorithm==name)&(phase==stage);n=int(mask.sum())
            independent=bool(n) and manifest.get('use')=='independent_acceptance' and all(input_sha(v) not in used for v in xx[mask])
            report=metrics(yy[mask],predictions[mask]) if n else None
            # Adaptive/biased query records are not iid target-MC. Only pointwise
            # regression errors and observed flips apply to this saved collection.
            checks={k:report[k]<=policy['query_region_limits'][k] for k in ('mae_mv','p95_mv','p99_mv')} if report else {}
            if report:
                checks['observed_label_flips']=(report['discordance_count']/n<=policy['query_region_limits']['max_observed_flip_fraction'])
                for key in list(report):
                    if key.endswith('_ci') or key in ('prevalence_difference_ci_normal','discordance_fraction_ci','real_failure_interval'):
                        report[key]=None
                report['uncertainty_scope']='Saved conditional/adaptive query points; descriptive errors only, no iid population interval'
            groups.append(dict(algorithm=name,phase=stage,n=n,independent_real_data=independent,
                checks=checks,metrics=report,passed=bool(checks) and all(checks.values()) and independent and n>=policy['minimum_query_region_rows']))
    write_json(output,dict(model_sha256=file_sha(artifact),region_data_sha256=file_sha(region_file),
        region_manifest_sha256=file_sha(region_manifest),policy_sha256=file_sha(policy_path),
        passed=all(g['passed'] for g in groups),groups=groups,
        source_evidence=evidence,missing_regions=[f"{g['algorithm']}:{g['phase']}" for g in groups if not g['n']]))


def summarize(root,model_reference,real_reference,config,output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    root=Path(root);output=Path(output);output.mkdir(parents=True,exist_ok=False)
    config=load_json(config);model_ref=load_json(model_reference);real_ref=load_json(real_reference);rows=[]
    fig,axes=plt.subplots(2,2,figsize=(14,9),sharex=True,sharey=True)
    colors=plt.get_cmap('tab10');groups=[]
    for ax,profile in zip(axes.flat,config['estimators']):
        name=profile['algorithm'];curves=[];group=[]
        for j,seed in enumerate(config['seeds']):
            folder=root/name/str(seed);path=folder/'run_summary.json'
            row=load_json(path) if path.exists() else dict(algorithm=name,seed=seed,status='not_started',estimate=None)
            if row.get('model_sha256') and row['model_sha256']!=model_ref['model_sha256']:
                raise ValueError('Algorithm and model reference identities differ')
            p=row['estimate'];row['model_absolute_error']=abs(p-model_ref['pfail']) if p is not None else None
            row['difference_from_real_mc']=p-real_ref['pfail'] if p is not None else None
            rows.append(row);group.append(row)
            trace=folder/'paper_trace.jsonl';points=[]
            if trace.exists():points=[(r['samples'],r['pfail']) for r in read_records(trace) if r['event']=='estimate' and r.get('pfail') is not None]
            if points:
                arr=np.array(points);ax.step(arr[:,0],arr[:,1],where='post',color=colors(j),lw=.9,label=str(seed));curves.append(arr)
            else:ax.plot([],[],color=colors(j),label=f'{seed}: no estimate ({row["status"]})')
        if curves:
            low=max(c[0,0] for c in curves);high=min(c[-1,0] for c in curves)
            grid=np.unique(np.concatenate([c[:,0][(c[:,0]>=low)&(c[:,0]<=high)] for c in curves]))
            if len(grid):
                values=np.vstack([c[np.searchsorted(c[:,0],grid,side='right')-1,1] for c in curves])
                ax.step(grid,values.mean(axis=0),where='post',color='black',lw=2,label=f'mean ({len(curves)}/{len(group)} runs)')
        ax.axhline(model_ref['pfail'],color='red',ls='--',label='Frozen-model MC')
        ax.axhspan(*model_ref['interval95'],color='red',alpha=.12)
        ax.axhline(real_ref['pfail'],color='blue',ls=':',label='Real-circuit MC (different target)')
        ax.axhspan(*real_ref['interval95'],color='blue',alpha=.08)
        ax.set_title(name.upper());ax.set_xlabel('Cumulative parameter queries (all phases)');ax.set_ylabel('Failure probability')
        ax.set_yscale('symlog',linthresh=1e-8);ax.grid(alpha=.2);ax.legend(fontsize=7)
        valid=[r for r in group if r['estimate'] is not None];errors=[r['model_absolute_error'] for r in valid]
        groups.append(dict(algorithm=name,planned=len(group),with_estimate=len(valid),without_estimate=len(group)-len(valid),
            availability=len(valid)/len(group),MAE=float(np.mean(errors)) if errors else None,
            median_absolute_error=float(np.median(errors)) if errors else None,
            estimate_std=float(np.std([r['estimate'] for r in valid],ddof=1)) if len(valid)>1 else None))
    fig.suptitle('Continuous SNM predictor: four sourced algorithms, all planned seeds\nNo zero/failed run removed; mean restricted to overlapping observed costs')
    fig.tight_layout();fig.savefig(output/'convergence.png',dpi=200);fig.savefig(output/'convergence.pdf');plt.close(fig)
    fields=sorted(set().union(*(r.keys() for r in rows)))
    with (output/'all_seeds.csv').open('w',encoding='utf8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        writer.writerows([{k:json.dumps(v) if isinstance(v,(dict,list)) else v for k,v in r.items()} for r in rows])
    write_json(output/'summary.json',dict(groups=groups,model_reference=model_ref,real_reference=real_ref))


if __name__=='__main__':
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='action',required=True)
    a=sub.add_parser('audit');a.add_argument('--artifact',type=Path,required=True);a.add_argument('--regions',type=Path,required=True);a.add_argument('--region-manifest',type=Path,required=True);a.add_argument('--data',type=Path,required=True);a.add_argument('--policy',type=Path,required=True);a.add_argument('--output',type=Path,required=True)
    s=sub.add_parser('summarize');s.add_argument('--runs',type=Path,required=True);s.add_argument('--model-reference',type=Path,required=True);s.add_argument('--real-reference',type=Path,required=True);s.add_argument('--config',type=Path,required=True);s.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    if a.action=='audit':audit(a.artifact,a.regions,a.region_manifest,a.data,a.policy,a.output)
    else:summarize(a.runs,a.model_reference,a.real_reference,a.config,a.output)
