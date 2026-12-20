# Adapted from ShenShan123/OpenYield @8b3fe9b41f14d4e60754a20771bdb8f06e7c1b86.
# Apache-2.0; method and intentional differences: docs/research/new_estimators/PROVENANCE.md.
"""Density-weighted failure GMM; source engineering defaults remain explicit."""
import numpy as np
from scipy.special import logsumexp
from .paper_common import PaperRuntime,WeightedQuotaGaussianProposal
from ._learning_support import setup,pilot,parameters,ExactTargetProposal
DEFAULT_PARAMETERS=dict(pilot_fraction=.4,pilot_batch_size=1000,batch_size=100,target_fraction=.1,proposal_scale=1.,max_anchor_history=256)
def normalize_parameters(values):return parameters(DEFAULT_PARAMETERS,values)

class _ScaledQuota(WeightedQuotaGaussianProposal):
    def sample(self,count,rng,*,per_component=False):
        if count!=self.gaussian_count+self.target_count:raise ValueError('Quota mismatch')
        labels=rng.choice(len(self.weights),self.gaussian_count,p=self.weights)
        z=self.centers_z[labels]+self.std_scale*rng.normal(size=(self.gaussian_count,len(self.means)))
        values=np.vstack([self.means+self.sigma*z,self.target.sample(self.target_count)])
        self.last_component_labels=np.r_[labels+1,np.zeros(self.target_count,int)];self.last_target_mask=self.last_component_labels==0
        return values

class EFIAL:
    def __init__(self,target,bench,seed=0,operation='read',target_cell=(0,0)):setup(self,target,bench,seed,operation,target_cell)
    def start_estimate(self,max_num,*,strict_budget=True):
        if max_num<2:raise ValueError('EFIAL requires budget >=2')
        s=self.paper_settings;r=PaperRuntime(self,max_num,'efial',s,'EFIAL Eq8 density GMM; source pilot/defensive/history adaptation')
        rng=np.random.default_rng(self.seed);old=self.f_norm.rng;self.f_norm.rng=rng;r.formal_rng=rng
        try:
            x,y,failed=pilot(r,s,rng);indices=np.flatnonzero(failed)
            if len(indices):anchors=x[indices]
            else:anchors=x[[int(np.argmin(y) if self.operation.endswith('snm') else np.argmax(y))]]
            r.initialize(x,y,failed,indices,dict(pilot_contributes=True,anchor_fallback=not bool(len(indices)),history_limit=s['max_anchor_history']))
            while self.submitted_samples<max_num:
                n=min(s['batch_size'],max_num-self.submitted_samples);nf=round(n*s['target_fraction'])
                if s['target_fraction']>0 and n>1:nf=max(1,min(n-1,nf))
                lf=self.f_norm.log_pdf(anchors);weights=np.exp(lf-logsumexp(lf))
                proposal=_ScaledQuota(self.f_norm,r.standardized(anchors),weights,n-nf,nf) if nf<n else ExactTargetProposal(self.f_norm)
                if isinstance(proposal,WeightedQuotaGaussianProposal):proposal.std_scale=np.sqrt(s['proposal_scale'])
                record=r.formal(proposal,n);new=record['samples'][record['indicator'] & record['support']]
                if len(new):anchors=np.vstack([anchors,new])[-s['max_anchor_history']:]
                r.emit('failure_pool',retained=len(anchors),new_failures=len(new),maximum_kernel_weight=float(weights.max()),old_contributions_recounted=False)
            r.finish('complete_fixed_budget')
        finally:self.f_norm.rng=old


# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'pilot_fraction': {'type': 'number', 'default': 0.4, 'unit': 'dimensionless', 'description': 'pilot fraction', 'minimum': 0, 'exclusiveMinimum': True, 'maximum': 1, 'exclusiveMaximum': True}, 'pilot_batch_size': {'type': 'integer', 'default': 1000, 'unit': 'count', 'description': 'pilot batch size', 'minimum': 1}, 'batch_size': {'type': 'integer', 'default': 100, 'unit': 'count', 'description': 'batch size', 'minimum': 1}, 'target_fraction': {'type': 'number', 'default': 0.1, 'unit': 'dimensionless', 'description': 'target fraction', 'minimum': 0, 'exclusiveMinimum': False, 'maximum': 1, 'exclusiveMaximum': True}, 'proposal_scale': {'type': 'number', 'default': 1.0, 'unit': 'dimensionless', 'description': 'proposal scale', 'minimum': 0, 'exclusiveMinimum': True}, 'max_anchor_history': {'type': 'integer', 'default': 256, 'unit': 'count', 'description': 'max anchor history', 'minimum': 1}}
def create_algorithm(c):
    operation=c['operation']
    target=c['target']
    recorder=c['recorder']
    config=c['config']
    options=c['options']
    from importlib import import_module
    cls = EFIAL
    algorithm = cls(target, recorder, seed=config['seed'], operation=operation, target_cell=options['target'])
    return algorithm

def execution_settings(parameters):
    parameters.update(formal_batch=parameters['batch_size'])
    return parameters
