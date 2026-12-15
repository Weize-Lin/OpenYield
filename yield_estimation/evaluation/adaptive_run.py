"""Historical command adapter. Production scheduling uses evaluation.run directly."""
from . import run as execution
from .common import build_evaluation_case, RecordedAccessTestbench, source_revision, read_config
from .solver_provenance import xyce_fingerprint
from .diagnostics import weight_summary, sampling_diagnostics
shutil = execution.shutil

def run(config, output, initial_batch=2, initial_failures=1, estimation_batch=1, algorithm_name="ais", proposal_variance=1.0):
    return execution.run_importance(config,output,initial_batch,initial_failures,estimation_batch,algorithm_name,proposal_variance,dependencies=globals())

def main():
    import sys
    if '--algorithm' not in sys.argv:sys.argv.extend(['--algorithm','ais'])
    return execution.main()

if __name__ == '__main__':raise SystemExit(main())
