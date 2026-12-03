"""Fixed 18D two-tail known-answer check; no simulator or supplied center."""
from pathlib import Path
import csv,json,math,sys,contextlib
import numpy as np
from scipy.stats import norm
from scipy.special import logsumexp
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'tests'))
from test_paper_methods import AnalyticBench,make_algorithm,working_directory,MEANS
from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
from yield_estimation.evaluation.research import InitializationInsufficient
from yield_estimation.model_lib.MC import MC
from yield_estimation.evaluation.run import IndependentProcess
from unittest.mock import patch

import argparse
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output-dir',type=Path,required=True)
OUT=parser.parse_args().output_dir.resolve()
OUT.mkdir(parents=True,exist_ok=False)
class TwoRegions(AnalyticBench):
    def run_mc_simulation(self,**kwargs):
        x=np.asarray(kwargs['vars']);z=(x-self.target.means)/self.target.sigma
        failed=np.abs(z[:,0])>1.5
        self.calls.append(dict(count=len(x),operation=kwargs['operation'],target=(kwargs['target_row'],kwargs['target_col'])))
        return np.where(failed,.30,.36).reshape(-1,1),None,None,None

truth=float(2*norm.sf(1.5));rows=[]
for name in ('mc','mnis','ais','acs','hscs'):
    for seed in range(2026112801,2026112806):
        folder=OUT/name/str(seed);folder.mkdir(parents=True)
        if name=='mc':
            target=IndependentProcess(MEANS.copy(),.05,seed);bench=TwoRegions(target)
            a=MC(target,bench,MEANS,18,1,initial_num=64,sample_num=64,seed=seed,
                 IS_bound_on=False,operation='hold_snm',target=(0,0))
            a.indicator=lambda y:np.asarray(y)<.32765
        else:a,bench,target=make_algorithm(name,seed,settings=({'search_rule':'calibrated_shifts','candidate_count':32} if name=='mnis' else {}),bench_class=TwoRegions)
        status='complete';detail=None
        with working_directory(folder),patch('subprocess.Popen',side_effect=AssertionError('No external processes')), \
             (folder/'production_console.txt').open('w') as console,contextlib.redirect_stdout(console):
            try:
                if name=='mc':a.start_estimate(4096,fixed_budget=True)
                else:a.start_estimate(4096,strict_budget=True)
            except AlgorithmBudgetReached:status='budget_exhausted'
            except InitializationInsufficient as exc:status='no_estimate';detail=str(exc)
        if name=='mc':
            estimate=float(a.indicator(a.y).mean());formal=len(a.y);maximum=None;phases={'direct_mc':formal}
        else:
            records=[r for r in a.estimation_records if r['status']=='evaluated']
            formal=sum(len(r['samples']) for r in records)
            logs=np.concatenate([np.where(r['indicator'],r['log_f']-r['log_g'],-np.inf) for r in records]) if records else np.array([])
            total=float(logsumexp(logs))
            estimate=float(np.exp(total-math.log(formal))) if formal else None
            maximum=float(np.exp(np.max(logs)-total)) if np.isfinite(total) else None
            phases=a.phase_samples
            for i,r in enumerate(records):np.savez_compressed(folder/f'estimation_{i:04d}.npz',**r)
        row=dict(algorithm=name,seed=seed,status=status,truth=truth,estimate=estimate,
                 absolute_error=abs(estimate-truth) if estimate is not None else None,
                 formal_samples=formal,submitted=sum(c['count'] for c in bench.calls),
                 largest_contribution_fraction=maximum,phase_samples=json.dumps(phases),detail=detail)
        rows.append(row);(folder/'check_summary.json').write_text(json.dumps(row,indent=2)+'\n')
        print('CASE_RESULT',json.dumps(row),flush=True)
with (OUT/'all_seeds.csv').open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
summary=[]
for name in ('mc','mnis','ais','acs','hscs'):
    part=[r for r in rows if r['algorithm']==name];valid=[r for r in part if r['estimate'] is not None]
    summary.append(dict(algorithm=name,runs=len(part),estimates=len(valid),
        mean=float(np.mean([r['estimate'] for r in valid])) if valid else None,
        MAE=float(np.mean([r['absolute_error'] for r in valid])) if valid else None,
        median_absolute_error=float(np.median([r['absolute_error'] for r in valid])) if valid else None))
(OUT/'summary.json').write_text(json.dumps(dict(truth=truth,groups=summary,new_solver_calls=0),indent=2)+'\n')
print('KNOWN_TWO_REGIONS_SUMMARY',json.dumps(summary))
print('OUTPUT',OUT)
