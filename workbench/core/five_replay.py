"""Independent replay of saved CPU runs. Never executes an estimator or loads pickle."""
import json
import math
from pathlib import Path
import statistics
import numpy as np
from scipy.special import log_ndtr, logsumexp, ndtr
from scipy.spatial.distance import cdist
from hashlib import sha256
from research.surrogate.common import MEANS, THRESHOLD_V
from workbench.fusion.studies.sources import Source, DIAG, MATH, SIDES, FIVE

MU=np.asarray(MEANS)
SD=np.abs(MU)*.05
VERSION='math-replay-1.0'
FILES=('native.json','input.json','answers.npz')


class MissingEvidence(ValueError):
    pass


def load_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def same_rows(left,right,kind):
    require(left.shape==right.shape,kind+' shape mismatch')
    if not np.array_equal(left,right):
        index=int(np.nonzero(left!=right)[0][0])
        raise ValueError(f'{kind}: row {index+1} differs')


def contributions_view(c,mask,locations,parameters,values):
    total=math.fsum(c)
    if not total:
        return dict(reason='zero_contribution',top=[],top5_share=None,top1pct_share=None,
                    dispersion=None,positive=0)
    order=np.argsort(-c,kind='stable')
    shares=c/total
    top=[]
    for idx in order[:5]:
        if not c[idx]: break
        file,row=locations[idx]
        top.append(dict(index=int(idx),file=file,row=row,weight=float(c[idx]),target=bool(mask[idx]),
                        contribution_pp=float(c[idx])*100/len(c),share=float(shares[idx]),
                        observed_v=float(values[idx]),parameters=parameters[idx].tolist()))
    return dict(top=top,top5_share=float(shares[order[:5]].sum()),
                top1pct_share=float(shares[order[:math.ceil(len(c)*.01)]].sum()),
                dispersion=1/float(np.dot(shares,shares)),positive=int(np.count_nonzero(c)))


def densities(x, spec):
    """Reconstruct in standardized coordinates using SciPy distances, independently of native PDF."""
    require(x.ndim==2 and x.shape[1]==18 and np.isfinite(x).all(), 'invalid parameters')
    z=(x-MU)/SD
    c=-.5*18*math.log(2*math.pi)-np.log(SD).sum()
    lf=c-.5*np.einsum('ij,ij->i',z,z)-log_ndtr(MU[1::3]/SD[1::3]).sum()
    support=(x[:,1::3]>0).all(axis=1)
    lf[~support]=-np.inf
    if spec.get('type')=='exact_configured_target':
        return lf,lf.copy(),support
    require(spec['type']=='process_scaled_gaussian_mixture' and np.array_equal(spec['means'],MU)
            and np.array_equal(spec['sigma'],SD), 'wrong proposal coordinates')
    centers,w=np.asarray(spec['centers_z']),np.asarray(spec['weights'])
    k,alpha=spec.get('kernel_std_scale',1.),spec['target_fraction']
    require(centers.shape==(len(w),18) and np.isfinite(centers).all() and np.all(w>=0)
            and abs(w.sum()-1)<1e-10 and 0<=alpha<1 and k>0,'invalid proposal')
    sq=cdist(z,centers[w>0],metric='sqeuclidean')
    lq=c-18*math.log(k)+logsumexp(np.log(w[w>0])-.5*sq/k**2,axis=1)
    lg=np.logaddexp(math.log1p(-alpha)+lq, math.log(alpha)+lf) if alpha else lq
    return lf,lg,support


def diff(a,b,kind):
    a,b=np.asarray(a),np.asarray(b)
    require(a.shape==b.shape and np.isfinite(a).all() and np.isfinite(b).all(),kind+' nonfinite/shape')
    d=abs(a-b)
    if d.size and d.max()>1e-9:
        row=int(np.flatnonzero(d>1e-9)[0])
        raise ValueError(f'{kind}: row {row+1}, delta={d[row]:.5g}')
    return float(d.max()) if d.size else 0.


def check_task(folder,profile,case,seed,ref,cap):
    if (folder/'error.txt').exists():
        raise MissingEvidence('error.txt: archived task reported a failure')
    require(case in SIDES and profile['algorithm'] in FIVE,'unsupported method or task')
    for f in folder.iterdir():
        require(not f.is_symlink(),'unregistered linked file')
    s=load_json(folder/'native.json')
    name=profile['algorithm']
    inputs=load_json(folder/'input.json')
    for key,expected in dict(case=case,algorithm=name,profile=profile,seed=seed,reference=ref,cap=cap,
                             source='analytic',
                             model_sha256=None,xyce_calls=0).items():
        require(s[key]==expected and inputs[key]==expected,'input.json or native.json identity mismatch '+key)
    require(s['status'] in ('completed','batch_limit','no_estimate'),'unknown status')
    if (s['status']=='no_estimate' and s['estimate'] is None and s['charged']==s['answered']==0
            and not any(s['phases'].values()) and not (folder/'answers.npz').exists()
            and not any(folder.glob('estimation_*.npz')) and s['note']):
        return dict(status='no_estimate',charged=0,reason=s['note'])
    with np.load(folder/'answers.npz',allow_pickle=False) as raw:
        phases,sizes,x,y=(raw[k] for k in ('phases','sizes','x','y'))
    require(len(sizes)==len(phases) and np.issubdtype(sizes.dtype,np.integer) and (sizes>0).all()
            and sizes.sum()==len(x)==len(y)==s['answered'] and x.shape==(len(y),18)
            and y.ndim==1 and np.isfinite(y).all() and np.isfinite(x).all(),'answer shape/count')
    require(0<s['charged']<=cap and sum(s['phases'].values())==s['charged']
            and len(x)+s['zero_support']==s['charged'],'native.json budget/charged mismatch')
    p=np.repeat(phases,sizes)
    for k in set(phases)|set(s['phases']):
        require(int((p==k).sum())+(s['zero_support'] if k=='estimation' else 0)==s['phases'].get(k,0),
                'phase mismatch '+str(k))
    labels=y<THRESHOLD_V
    if case in SIDES:
        # Compute the event from its tail probability, not the bench's inverse-CDF threshold.
        require(case in ('one_side','two_sides'),'unknown analytic case')
        score=((x[:,::3]-MU[::3])/SD[::3]).sum(1)/math.sqrt(6)
        tails=ndtr(-score) if case=='one_side' else 2*ndtr(-abs(score))
        same_rows(tails<ref,labels,'answers.npz analytic label vs CDF')
        cutoff=statistics.NormalDist().inv_cdf(1-ref/(2 if case=='two_sides' else 1))
        expected_y=THRESHOLD_V+.01*(cutoff-(abs(score) if case=='two_sides' else score))
        if not np.allclose(expected_y,y,atol=1e-13,rtol=0):
            i=int(np.argmax(np.abs(y-expected_y)))
            raise ValueError(f'answers.npz observation row {i+1}: saved {y[i]}, expected {expected_y[i]} V')
    select=(p=='estimation') | ((name=='mnis') & (p=='initialization'))
    eval_x,eval_y=x[select],y[select]
    formal=s['phases'].get('estimation',0)
    pilot=s['phases'].get('initialization',0) if name=='mnis' else 0
    offset=0
    deltas=[0.]
    contributions=[]
    sources=[]
    origin=0
    locations=[]
    contributions_x=[]
    contributions_y=[]
    if name=='mc':
        require(len(x)==cap==formal,'incomplete MC')
        contributions=[labels.astype(float)]
        locations=[('answers.npz',j+1) for j in range(len(labels))]
        contributions_x.append(x)
        contributions_y.append(y)
        sources=[np.ones(len(y),dtype=bool)]
    else:
        for i,path in enumerate(sorted(folder.glob('estimation_*.npz'))):
            try:
                if path.name!=f'estimation_{i:04d}.npz':
                    raise MissingEvidence(f'estimation_{i:04d}.npz missing batch')
                with np.load(path,allow_pickle=False) as raw:
                    r={k:raw[k] for k in raw.files}
                require(str(r['status'])=='evaluated','unfinished batch')
                vals=r['samples']
                spec=json.loads(str(r['proposal_json']))
                is_pilot=str(r.get('stage',''))=='pilot'
                require(is_pilot==(spec['type']=='exact_configured_target') and
                        (not is_pilot or name=='mnis'),'invalid pilot stage')
                if is_pilot:
                    origin+=len(vals)
                f,g,ok=densities(vals,spec)
                require(np.array_equal(ok,r['support']) and np.isneginf(r['log_f'][~ok]).all(),'support mismatch')
                end=offset+int(ok.sum())
                same_rows(vals[ok],eval_x[offset:end],'parameter order')
                same_rows(r['delays'][ok],eval_y[offset:end],'observation linkage')
                deltas.extend([diff(r['log_f'][ok],f[ok],'log_f'),diff(r['log_g'],g,'log_g')])
                fail=ok & (r['delays']<THRESHOLD_V)
                same_rows(fail,r['indicator'],'failure label')
                mask=r['from_target']
                require(mask.shape==fail.shape and mask.dtype==bool,'invalid sampling mask')
                params=profile['parameters']
                if name in ('ais','acs'):
                    require(len(vals)==profile['estimation_batch'] and mask.sum()==params['target_per_round'],
                            'target quota')
                    require(abs(spec['target_fraction']-mask.mean())<1e-13,'proposal fraction vs quota')
                if name=='ais':
                    require(spec.get('kernel_std_scale',1.)==params['gaussian_std_scale'],'AIS kernel width')
                if name=='hscs':
                    require(spec['target_fraction']==params['target_fraction'],'HSCS target fraction')
                w=np.exp(f-g)
                require(np.isfinite(w).all(),'weight overflow')
                contributions.append(np.where(fail,w,0.))
                contributions_x.append(vals)
                contributions_y.append(r['delays'])
                locations.extend((path.name,j+1) for j in range(len(vals)))
                sources.append(mask)
                offset=end
            except MissingEvidence:
                raise
            except Exception as exc:
                raise ValueError(f'{path.name}: {exc}') from exc
        if offset<len(eval_y):
            raise MissingEvidence(f'estimation_{len(contributions):04d}.npz missing batch')
        require(offset==len(eval_y) and origin==pilot,'missing contributions or pilot mismatch')
    if s['estimate'] is None:
        require(s['status']=='no_estimate' and not formal,'missing estimate despite formal samples')
        return dict(status='no_estimate',charged=s['charged'],reason=s['note'])
    require(s['status']!='no_estimate' and formal>0,'unearned estimate')
    c=np.concatenate(contributions)
    mask=np.concatenate(sources)
    require(len(c)==formal+pilot,'denominator')
    if name=='mnis':
        fraction=profile['parameters']['target_fraction']
        quota=round(formal*fraction)
        if fraction>0 and formal>1:
            quota=max(1,min(formal-1,quota))
        require(len(c)==cap and mask[:pilot].all() and mask[pilot:].sum()==quota,'MNIS pilot/formal quota')
    total=math.fsum(c)
    estimate=total/len(c)
    require(math.isfinite(estimate) and math.isclose(estimate,s['estimate'],rel_tol=1e-9,abs_tol=0),
            f"native.json estimate: saved {s['estimate']}, replay {estimate}")
    diagnosis=contributions_view(c,mask,locations,np.concatenate(contributions_x),np.concatenate(contributions_y))
    return dict(status='checked',estimate=estimate,saved=s['estimate'],contribution=diagnosis,charged=s['charged'],formal=formal,pilot=pilot,
                denominator=len(c),error_pp=100*abs(estimate-ref),above_reference=estimate>ref,
                largest_share=float(c.max()/total) if total else None,largest_index=int(c.argmax()) if total else None,
                target_share=float(c[mask].sum()/total) if total else None,delta=abs(estimate-s['estimate']),
                max_log_density_delta=max(deltas),estimate_above_one=estimate>1,stop=s['note'])


def batch_plan(folder):
    """Only the two frozen analytic datasets use these statistical rules."""
    path=folder/'plan.json'
    require(not path.is_symlink(),'unexpected linked plan')
    data=path.read_bytes()
    sha=sha256(data.replace(b'\r\n',b'\n')).hexdigest()
    src=Source()
    records=src.json(DIAG)
    batch=next((k for k,v in records.items() if v['plan_sha256']==sha),None)
    require(batch in ('base','confirm'),'plan.json: unsupported method or unknown plan fingerprint')
    record=records[batch]
    plan=json.loads(data)
    cfg=plan['config']
    expected=record['plan']
    require(plan['model_sha256'] is None and plan['cases']==list(SIDES) and
            plan['reference']==expected['probability'] and
            cfg['seeds']==expected['seeds'] and cfg['budget_per_algorithm']==expected['budget'],
            'plan.json: wrong source, probability, budget or seeds')
    require(all(p['algorithm'] in FIVE and p['parameters']==record['parameters'][p['id']]
                for p in cfg['estimators']),'unsupported method: no registered replay formula')
    rows=src.json(MATH)['math'][batch]['groups']
    archived={(g['case'],g['id'],seed):(v,n) for g in rows for seed,v,n in g['runs']}
    src.finish({})
    return batch,plan,archived,sha


def replay(folder,case=None,method=None,seed=None):
    """Replay a whole batch or a verified subset without touching the input tree."""
    batch,plan,archived,plan_sha=batch_plan(folder)
    cfg=plan['config']
    rows=[]
    selected=[(a,p,s) for a in plan['cases'] for p in cfg['estimators'] for s in cfg['seeds']
              if (case is None or a==case) and (method is None or p['id']==method) and
              (seed is None or s==seed)]
    require(selected,'requested case, method or seed is not in this plan')
    for case,profile,seed in selected:
        name=profile['id']
        path=folder/case/name/str(seed)
        require(path.resolve().is_relative_to(folder.resolve()),'run path outside study')
        info=dict(case=case,id=name,seed=seed,folder=f'{case}/{name}/{seed}')
        try:
            require(path.resolve()==path.absolute(),'unexpected linked case or method')
            for rel in FILES:
                if not (path/rel).is_file():raise MissingEvidence(rel+': missing')
            result=check_task(path,profile,case,seed,plan['reference'],cfg['budget_per_algorithm'])
            if result['status']=='checked':
                old,charged=archived[case,name,seed]
                require(math.isclose(old,result['estimate'],rel_tol=1e-9,abs_tol=0) and
                        charged==result['charged'],'archived endpoint or charged cost disagrees')
            manifest={f.name:sha256(f.read_bytes()).hexdigest() for f in sorted(path.iterdir())
                      if f.name in FILES or f.name.startswith('estimation_') and f.suffix=='.npz'}
            result['source_files']=manifest
        except (MissingEvidence, FileNotFoundError) as exc:
            result=dict(status='insufficient',issue=str(exc) if isinstance(exc,MissingEvidence) else 'missing evidence file')
        except Exception as exc:
            message=str(exc).replace(str(folder),'<study>')
            result=dict(status='invalid',issue=message[:320],exception=type(exc).__name__)
        rows.append(dict(info,**result))
    good=[r for r in rows if r['status']=='checked']
    return dict(batch=batch,source='analytic',reference=plan['reference'],plan_sha256=plan_sha,
                version=VERSION,analyzer_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                calls=dict(xyce=0,model=0,training=0),planned=len(rows),checked=len(good),
                invalid=sum(r['status']=='invalid' for r in rows),
                insufficient=sum(r['status']=='insufficient' for r in rows),
                no_estimate=sum(r['status']=='no_estimate' for r in rows),
                recorded_queries=sum(r['charged'] for r in good),
                max_delta=max((r['delta'] for r in good),default=None),runs=rows)


def main():
    import argparse
    from research.surrogate.common import write_json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['replay'])
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--case',choices=SIDES)
    parser.add_argument('--method')
    parser.add_argument('--seed',type=int)
    args=parser.parse_args()
    base=args.input.resolve()
    if args.output.resolve().is_relative_to(base):
        parser.error('choose a new output directory outside the source study')
    result=replay(base,args.case,args.method,args.seed)
    args.output.mkdir(parents=True,exist_ok=False)
    write_json(args.output/'review.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='runs'},ensure_ascii=False))
    return int(bool(result['invalid'] or result['insufficient']))


if __name__=='__main__':
    raise SystemExit(main())
