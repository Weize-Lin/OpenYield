"""Software example only; never registered in the production catalog."""
import numpy as np
from yield_estimation.model_lib.paper_common import PaperRuntime
from yield_estimation.model_lib._learning_support import ExactTargetProposal
DEFAULT_PARAMETERS={'batch_size':4}
PARAMETER_SCHEMA={'batch_size':dict(type='integer',default=4,minimum=1,unit='samples',description='每批真实参数查询数')}
def normalize_parameters(values):
    if set(values)-set(DEFAULT_PARAMETERS):raise ValueError('Unknown example parameter')
    p=dict(DEFAULT_PARAMETERS,**values)
    if type(p['batch_size']) is not int or p['batch_size']<1:raise ValueError('Positive batch_size required')
    return p
def execution_settings(p):return dict(p,formal_batch=p['batch_size'])
def create_algorithm(c):return Example(c['target'],c['recorder'],c['config']['seed'])
class Example:
    def __init__(self,target,bench,seed):
        self.f_norm=target;self.mc_testbench=bench;self.means=target.means;self.feature_num=len(target.means);self.seed=seed
    def start_estimate(self,budget,*,strict_budget=True):
        r=PaperRuntime(self,budget,'example',self.paper_settings,'test-only direct-target example')
        while self.submitted_samples<budget:r.formal(ExactTargetProposal(self.f_norm),min(self.paper_settings['batch_size'],budget-self.submitted_samples))
        r.finish('fixed_budget')
