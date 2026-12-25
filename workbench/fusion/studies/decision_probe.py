"""Finite-reference thought experiment on fixed archived analytic endpoints only.

Enumerate the binomial reference distribution, conditioning on the recorded
16 pairs. The true order here is the empirical MAE order under the analytic
probability. It is not a prediction about a fresh set of algorithm runs.
"""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import NormalDist

from .sources import Source, SIDES
from .math_cases import analytic
from .statistics_core import require, TIE

SIZES=(100,1000,10000)
CANDIDATES=('ais_target60','ais_width1')
RULES=('point','majority','interval')
Z=NormalDist().inv_cdf(.975)


def masses(n,p):
    """Evaluate the pmf via ratios starting at a mode to avoid large factorials."""
    require(type(n) is int and n>0 and 0<p<1,'invalid_binomial','reference','参考样本量或解析概率不合法')
    mode=min(n,int((n+1)*p))
    weights=[0.]*(n+1)
    weights[mode]=1.
    for k in range(mode,0,-1):
        weights[k-1]=weights[k]*k*(1-p)/((n-k+1)*p)
    for k in range(mode,n):
        weights[k+1]=weights[k]*(n-k)*p/((k+1)*(1-p))
    total=math.fsum(weights)
    return [w/total for w in weights]


def wilson(k,n):
    p=k/n
    d=1+Z*Z/n
    middle=(p+Z*Z/(2*n))/d
    half=Z*math.sqrt(p*(1-p)/n+Z*Z/(4*n*n))/d
    return max(0,middle-half),min(1,middle+half)


def verdict(d):
    return 'defer' if abs(d)<=TIE else 'candidate' if d>0 else 'baseline'


def outcomes(xs,ys,truth,n):
    """Fixed pairing. Both configurations see the same reference for each k."""
    require(len(xs)==len(ys)>0,'invalid_pairs','probe','终值必须逐对齐全')
    def differences(r):
        return [abs(x-r)-abs(y-r) for x,y in zip(xs,ys)]
    def delta(r):
        return math.fsum(differences(r))/len(xs)
    knots=[(x,delta(x)) for x in sorted(set(xs+ys))]
    correct=verdict(delta(truth))
    require(correct!='defer','no_true_order','probe','固定终值在解析答案下并列')
    raw=[]
    for k,mass in enumerate(masses(n,truth)):
        r=k/n
        diff=differences(r)
        gain=math.fsum(diff)/len(diff)
        point=verdict(gain)
        votes=sum(1 for v in diff if verdict(v)==point)
        majority=point if votes>len(xs)/2 else 'defer'
        low,high=wilson(k,n)
        tested=[delta(low),delta(high)]+[v for x,v in knots if low<x<high]
        entire='candidate' if min(tested)>TIE else 'baseline' if max(tested)<-TIE else 'defer'
        raw.append(dict(n=n,failures=k,probability=mass,reference=r,lo=low,hi=high,mean_gain_pp=gain*100,
                        point=point,majority=majority,interval=entire,analytic_order=correct))
    summary={}
    for key in RULES:
        losses=math.fsum(r['probability'] for r in raw if r[key] not in ('defer',correct))
        correct_mass=math.fsum(r['probability'] for r in raw if r[key]==correct)
        coverage=losses+correct_mass
        defer=math.fsum(r['probability'] for r in raw if r[key]=='defer')
        summary[key]=dict(coverage=coverage,wrong=losses,defer=defer,correct=correct_mass,
                          conditional_wrong=losses/coverage if coverage else None,
                          missed_better_candidate=defer+losses if correct=='candidate' else None)
    point=summary['point']
    for item in summary.values():
        # Randomly decline some point decisions, independent of whether they were right.
        item['point_wrong_at_equal_coverage']=(item['coverage']*point['conditional_wrong']
            if point['coverage'] and item['coverage']<=point['coverage']+1e-14 else None)
    return dict(n=n,true_order=correct,true_gain_pp=delta(truth)*100,policies=summary),raw


def experiment(src,case='two_sides',candidate='ais_target60',writer=None):
    require(case in SIDES and candidate in CANDIDATES,'unknown_probe','case','请选择登记的 AIS 题型和候选')
    data=analytic(src,case,'confirm')
    p=data['reference']['p']
    xs,ys=([data['variants'][k][s]['estimate'] for s in data['seeds']] for k in ('ais',candidate))
    summaries=[]
    for n in SIZES:
        result,records=outcomes(xs,ys,p,n)
        summaries.append(result)
        if writer is not None:
            writer(case,candidate,n,records)
    return src.finish(dict(kind='conditional_reference_probe',case=case,candidate=candidate,
                           truth=p,reference_model='independent binomial',seeds=data['seeds'],
                           baseline_endpoints=xs,candidate_endpoints=ys,summaries=summaries,
                           tolerance=TIE,unit='probability; improvement in percentage points',
                           scope='Fixed endpoints only. No independent validation on unseen runs.'))


def main():
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('--output',type=Path,required=True)
    out=args.parse_args().output
    out.mkdir(parents=True,exist_ok=False)
    def save(case,candidate,n,rows):
        with (out/f'{case}-{candidate}-{n}.csv').open('w',newline='',encoding='utf-8-sig') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    results=[experiment(Source(),case,candidate,save) for case in SIDES for candidate in CANDIDATES]
    (out/'results.json').write_text(json.dumps(results,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8')
    for r in results:
        for s in r['summaries']:
            print(r['case'],r['candidate'],s['n'],s['true_order'],
                  [(k,round(v['coverage'],5),round(v['wrong'],5)) for k,v in s['policies'].items()])


if __name__=='__main__':
    main()
