"""Explicit test PYTHONPATH bootstrap. Never used by normal startup."""
import sys,os,json,subprocess,shutil
from pathlib import Path
R=Path(__file__).resolve().parents[3];sys.path[:0]=[str(R),str(R/'tests/fixtures')]
from yield_estimation.evaluation.algorithm_registry import ALGORITHMS
ALGORITHMS['example']=dict(module='extension_example',runner='importance',learned=False,pilot_contributes=False)
# Only substitute electrical measurement. Keep real recorder and subprocess runner.
from yield_estimation.evaluation import common,solver_provenance
original=common.build_evaluation_case
def build(*args,**kwargs):
    means,target,bench=original(*args,**kwargs)
    args[3]['backend']='software_fixture'
    args[3]['software_fixture']=True
    def measure(*,mc_runs,vars,**kwargs):
        import numpy as np
        return np.where(vars[:,0]<means[0],.30,.35)
    bench.run_mc_simulation=measure
    return means,target,bench
common.build_evaluation_case=build
solver_provenance.xyce_fingerprint=lambda _:dict(xyce_version='SOFTWARE_FIXTURE_NO_SOLVER',software_fixture=True)
which=shutil.which
shutil.which=lambda name,*a,**k:'/software-fixture/Xyce' if name=='Xyce' else which(name,*a,**k)
popen=subprocess.Popen
def guarded(command,*a,**k):
    if isinstance(command,(list,tuple)) and any(Path(str(v)).name.lower().startswith('xyce') for v in command):
        raise AssertionError('Xyce execution forbidden in registry fixture')
    audit=os.environ.get('OPENYIELD_EXTENSION_AUDIT')
    if audit:
        with open(audit,'a') as f:f.write(json.dumps(dict(pid=os.getpid(),command=command))+'\n')
    return popen(command,*a,**k)
subprocess.Popen=guarded
