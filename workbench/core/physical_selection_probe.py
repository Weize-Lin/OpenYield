"""Bounded physical selection-rule probe; explicit --execute is required."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]

def make_plan():
    raw=json.loads((ROOT/'workbench/core/examples/physical_hold4.json').read_text())
    base={k:v for k,v in raw.items() if k not in ('budget','seed','research')}
    profiles=[]
    for algorithm in ('acs','hscs'):
        for rule in ('discovery_order','nearest_standardized'):
            p=dict(id=algorithm+'_'+rule,algorithm=algorithm,mode='variant',initial_batch=16,initial_failures=1,estimation_batch=1,
                   initialization=dict(method='uniform_box',radius_sigma=3.,max_simulations=16,min_failed_candidates=1,on_insufficient='stop'),
                   initial_pool=dict(rule=rule,count=1),proposal=dict(covariance='legacy',legacy_variance=1e-5,target_fraction=0.))
            if algorithm=='hscs':p['hscs_search_origin']='nominal'
            profiles.append(p)
    return dict(schema_version=1,experiment=base,budget_unit='xyce_samples',budget_per_algorithm=32,max_algorithm_draws=32,
                seeds=[2026112801,2026112802],estimators=profiles,
                execution=dict(task_timeout_seconds=120,experiment_timeout_seconds=600,task_kill_grace_seconds=5,experiment_kill_grace_seconds=5,order='seed_major'))

def prepare(output):
    from yield_estimation.evaluation.experiment import normalize_experiment
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    normalized=normalize_experiment(make_plan())
    source=subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD'],text=True).strip()
    protocol=dict(kind='small_physical_mechanism_probe',source=source,maximum_xyce_submissions=256,trials=8,
      intent='compare only initial_pool selection at the same initial batch16, budget32 and shared circuit',
      independent_reference_scoring=False,unchanged_conditions=['TT','1V','27C','5%','6T1x1 hold_snm','327.65mV','legacy_variance1e-5','target_fraction0'],config=normalized)
    (output/'plan.json').write_text(json.dumps(protocol,indent=2,allow_nan=False))
    return protocol

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--execute',action='store_true')
    a=p.parse_args(argv)
    plan=prepare(a.output)
    if a.execute:
        from yield_estimation.evaluation.experiment import run_experiment
        run_experiment(plan['config'],a.output/'experiment')
    print(json.dumps(dict(output=str(a.output),executed=a.execute,maximum_submissions=256)))
    return 0
if __name__=='__main__':raise SystemExit(main())
