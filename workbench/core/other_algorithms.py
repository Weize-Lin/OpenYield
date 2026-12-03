"""Frozen sources, direct-MC control and cross-algorithm evidence index."""
import argparse
import hashlib
import json
from pathlib import Path
from statistics import NormalDist
import subprocess

ROOT=Path(__file__).resolve().parents[2]

def source_check():
    records=[]
    for name in ['AIS.py','ACS.py','HSCS.py','_recorded_algorithm.py']:
        relative='yield_estimation/model_lib/'+name
        current=(ROOT/relative).read_bytes()
        server=subprocess.check_output(['git','-C',str(ROOT),'show','7eaf30f:'+relative])
        records.append(dict(file=relative,sha256=hashlib.sha256(current).hexdigest(),identical_to_server=current==server))
    return dict(schema_version=1,server_revision='7eaf30fddca232f6169f16ff18efc7f91e3a4d74',files=records,all_identical=all(r['identical_to_server'] for r in records))

def run_mc_control(output,seeds=range(8),budget=256):
    import numpy as np
    if type(budget) is not int or budget<2:raise ValueError('budget must be integer >=2')
    seeds=list(seeds)
    if not seeds or len(seeds)!=len(set(seeds)) or any(type(s) is not int or s<0 for s in seeds):raise ValueError('seeds must be unique nonnegative integers')
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    truth=1-NormalDist().cdf(1.)
    config=dict(schema_version=1,kind='known_answer_control',case='x~N(0,I18), failure x[0]>1',truth=truth,seeds=seeds,budget=budget,generator='numpy.random.default_rng PCG64',new_xyce_calls=0)
    (output/'plan.json').write_text(json.dumps(config,indent=2))
    rows=[]
    for seed in seeds:
        x=np.random.default_rng(seed).normal(size=(budget,18));failed=x[:,0]>1
        estimate=float(failed.mean())
        np.savez(output/f'seed{seed}.npz',samples=x,indicator=failed)
        rows.append(dict(seed=seed,actual=budget,formal=budget,failures=int(failed.sum()),estimate=estimate,absolute_error=abs(estimate-truth),status='complete'))
    report=dict(config,algorithm='direct_MC_control',rows=rows,actual=sum(r['actual'] for r in rows),mean=float(np.mean([r['estimate'] for r in rows])),median=float(np.median([r['estimate'] for r in rows])),mae=float(np.mean([r['absolute_error'] for r in rows])),ranking_eligible=False,note='Control uses the same case, seeds and cap; distinct algorithms do not share identical draws.')
    (output/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    return report

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(argv)
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/'sources.json').write_text(json.dumps(source_check(),indent=2))
    r=run_mc_control(a.output/'mc')
    print(json.dumps({'mean':r['mean'],'mae':r['mae'],'actual':r['actual']}))
    return 0
if __name__=='__main__':raise SystemExit(main())
