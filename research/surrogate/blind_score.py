"""Offline scoring. Never publishes a model or classifies missing predictions as zero."""
from pathlib import Path
import math,json,statistics,hashlib,argparse
V3='9b358d5af4a969047232d1ff3c14fb490647631486609955d90a6f2fb9ce1ab6'
INPUT='c79d8104303fc375e7038fede15b99d6f76d0b8153ca84c140ae90f1253e3190'
def check(ok,msg):
    if not ok:raise ValueError(msg)
def no_dupes(xs):
    d=dict(xs)
    check(len(d)==len(xs),'duplicate JSON field or input')
    return d
def load(p):return json.loads(p.read_text(encoding='utf8'),object_pairs_hook=no_dupes)
def percentile(xs,q):
    i=(len(xs)-1)*q
    return xs[int(i)]+(i-int(i))*(xs[math.ceil(i)]-xs[int(i)])
def score(reply,truth):
    check(type(reply['schema']) is int and reply['schema']==1 and reply['model_sha256']==V3,'model identity')
    check(reply['input_sha256']==truth['input_sha256']==INPUT,'input identity')
    y=truth['labels'];p=reply['predicted']
    check(isinstance(y,dict) and isinstance(p,dict) and set(y)==set(p) and len(y)==1024,'missing or unexpected rows')
    check(all(type(t.get('snm_mv')) in (int,float) and math.isfinite(t['snm_mv']) and
              t.get('failed') is (t['snm_mv'] < 327.65) for t in y.values()),'inconsistent private labels')
    check(reply['unit']=='mV' and all(type(a) in (int,float) and math.isfinite(a) for a in p.values())
          and 100<statistics.median(p.values())<800,'units or nonfinite prediction')
    blocked=reply['overlap']
    inv=reply['inventory']
    if blocked is not None:
        check(isinstance(blocked,list) and len(set(blocked))==len(blocked) and set(blocked)<=set(y)
              and isinstance(inv,dict) and type(inv.get('unique')) is int and inv['unique']>=max(1,len(blocked))
              and isinstance(inv.get('sha256'),str) and len(inv['sha256'])==64
              and all(c in '0123456789abcdef' for c in inv['sha256']),'invalid overlap record')
    else:check(inv is None,'inconsistent overlap information')
    keys=sorted(set(y)-set(blocked or []))
    check(keys,'no records after deduplication')
    def metrics(keys):
        if not keys:return {'n':0}
        errors=sorted(abs(y[k]['snm_mv']-p[k]) for k in keys)
        wrong=[k for k in keys if y[k]['failed']!=(p[k]<327.65)]
        fn=sum(y[k]['failed'] for k in wrong)
        return dict(n=len(keys),mae_mv=statistics.mean(errors),p95_mv=percentile(errors,.95),p99_mv=percentile(errors,.99),
            missed=fn,false_alarm=len(wrong)-fn,wrong=len(wrong),wrong_rate=len(wrong)/len(keys),
            real_failure_pct=100*sum(y[k]['failed'] for k in keys)/len(keys),
            predicted_failure_pct=100*sum(p[k]<327.65 for k in keys)/len(keys),
            wrong_ids=wrong)
    return dict(status='descriptive_only',physical_acceptance=False,
        overlap='unknown' if blocked is None else 'excluded_by_supplied_manifest',excluded=None if blocked is None else len(blocked),
        model_sha256=V3,input_sha256=INPUT,all=metrics(keys),
        boundary={str(d):metrics([k for k in keys if abs(y[k]['snm_mv']-327.65)<=d]) for d in (.1,.5,1,5)})
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('reply',type=Path)
    ap.add_argument('--truth',type=Path,required=True,help='Private truth file retained by the evaluator')
    ap.add_argument('--out',type=Path,required=True,help='New local JSON file; never overwrites a score')
    a=ap.parse_args()
    result=score(load(a.reply),load(a.truth))
    result.update(reply_sha256=hashlib.sha256(a.reply.read_bytes()).hexdigest(),
                  truth_sha256=hashlib.sha256(a.truth.read_bytes()).hexdigest())
    with a.out.open('x',encoding='utf8') as f:json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False)
    print(a.out,result['all']['n'],result['all']['wrong'])
