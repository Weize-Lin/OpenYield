# Adapted from ShenShan123/OpenYield @8b3fe9b41f14d4e60754a20771bdb8f06e7c1b86.
# Apache-2.0; method and intentional differences: docs/research/new_estimators/PROVENANCE.md.
"""Density-weighted failure GMM; source engineering defaults remain explicit."""
import numpy as np
import json
from pathlib import Path
from scipy.spatial.distance import cdist
from scipy.special import logsumexp
from .paper_common import PaperRuntime,WeightedQuotaGaussianProposal
from ._learning_support import setup,pilot,parameters,ExactTargetProposal
DEFAULT_PARAMETERS=dict(pilot_fraction=.4,pilot_batch_size=1000,batch_size=100,target_fraction=.1,proposal_scale=1.,max_anchor_history=0)
def normalize_parameters(values):
    if not isinstance(values,dict):raise ValueError('EFIAL parameters must be an object')
    supplied=dict(values);limit=supplied.pop('max_anchor_history',0)
    if type(limit) is not int or limit<0:raise ValueError('max_anchor_history must be a nonnegative integer; 0 accumulates all failures')
    result=parameters({k:v for k,v in DEFAULT_PARAMETERS.items() if k!='max_anchor_history'},supplied)
    result['max_anchor_history']=limit
    return result

class _ScaledQuota(WeightedQuotaGaussianProposal):
    def sample(self,count,rng,*,per_component=False):
        if count!=self.gaussian_count+self.target_count:raise ValueError('Quota mismatch')
        labels=rng.choice(len(self.weights),self.gaussian_count,p=self.weights)
        z=self.centers_z[labels]+self.std_scale*rng.normal(size=(self.gaussian_count,len(self.means)))
        values=np.vstack([self.means+self.sigma*z,self.target.sample(self.target_count)])
        self.last_component_labels=np.r_[labels+1,np.zeros(self.target_count,int)];self.last_target_mask=self.last_component_labels==0
        return values

class _CumulativeQuota(_ScaledQuota):
    """Same fixed-quota law; bounded two-axis density workspaces and prefix evidence."""
    def log_pdf(self,values):
        values=np.atleast_2d(values);out=np.empty(len(values))
        normalizer=len(self.means)*np.log(2*np.pi)/2+np.log(self.sigma).sum()+len(self.means)*np.log(self.std_scale)
        for row in range(0,len(values),128):
            x=values[row:row+128];z=(x-self.means)/self.sigma;kernel=np.full(len(x),-np.inf)
            for first in range(0,len(self.centers_z),256):
                beta=self.weights[first:first+256];positive=beta>0
                if not positive.any():continue
                dist=cdist(z,self.centers_z[first:first+256][positive],metric='sqeuclidean')
                terms=-dist/(2*self.std_scale**2)-normalizer+np.log(beta[positive])
                kernel=np.logaddexp(kernel,logsumexp(terms,axis=1))
            out[row:row+len(x)]=np.logaddexp(np.log1p(-self.target_fraction)+kernel,np.log(self.target_fraction)+self.target.log_pdf(x)) if self.target_fraction else kernel
        return out
    def snapshot(self):
        return dict(type='cumulative_density_weighted_failure_gmm',coordinates='z=(x-mu)/sigma',means=self.means.tolist(),sigma=self.sigma.tolist(),
                    centers_file='efial_failure_pool.npy',center_count=len(self.centers_z),centers_storage='physical_parameters_prefix',
                    weights_rule='normalized_actual_target_density',kernel_std_scale=self.std_scale,target_fraction=self.target_fraction,
                    gaussian_samples=self.gaussian_count,target_samples=self.target_count,sample_block=128,center_block=256,
                    support_policy='zero_target_density_draws_counted_without_physical_labels')


class EFIAL:
    def __init__(self,target,bench,seed=0,operation='read',target_cell=(0,0)):setup(self,target,bench,seed,operation,target_cell)
    def start_estimate(self,max_num,*,strict_budget=True):
        if max_num<2:raise ValueError('EFIAL requires budget >=2')
        s=self.paper_settings;r=PaperRuntime(self,max_num,'efial',s,'EFIAL Eq8 density GMM; source pilot/defensive/history adaptation')
        rng=np.random.default_rng(self.seed);old=self.f_norm.rng;self.f_norm.rng=rng;r.formal_rng=rng
        store=None;pool_count=0
        try:
            x,y,failed=pilot(r,s,rng);indices=np.flatnonzero(failed)
            if len(indices):anchors=x[indices]
            else:anchors=x[[int(np.argmin(y) if self.operation.endswith('snm') else np.argmax(y))]]
            if s['max_anchor_history']==0:
                store=np.lib.format.open_memmap('efial_failure_pool.npy',mode='w+',dtype=float,shape=(max_num,len(self.means)))
                pool_count=len(anchors);store[:pool_count]=anchors;store.flush();anchors=store[:pool_count]
            r.initialize(x,y,failed,indices,dict(pilot_contributes=True,anchor_fallback=not bool(len(indices)),history_limit=s['max_anchor_history']))
            while self.submitted_samples<max_num:
                n=min(s['batch_size'],max_num-self.submitted_samples);nf=round(n*s['target_fraction'])
                if s['target_fraction']>0 and n>1:nf=max(1,min(n-1,nf))
                lf=self.f_norm.log_pdf(anchors);weights=np.exp(lf-logsumexp(lf))
                cls=_CumulativeQuota if store is not None else _ScaledQuota
                proposal=cls(self.f_norm,r.standardized(anchors),weights,n-nf,nf) if nf<n else ExactTargetProposal(self.f_norm)
                if isinstance(proposal,WeightedQuotaGaussianProposal):proposal.std_scale=np.sqrt(s['proposal_scale'])
                record=r.formal(proposal,n);new=record['samples'][record['indicator'] & record['support']]
                if len(new):
                    if store is not None:
                        store[pool_count:pool_count+len(new)]=new;pool_count+=len(new);store.flush();anchors=store[:pool_count]
                    else:anchors=np.vstack([anchors,new])[-s['max_anchor_history']:]
                r.emit('failure_pool',retained=len(anchors),new_failures=len(new),maximum_kernel_weight=float(weights.max()),old_contributions_recounted=False)
            r.finish('complete_fixed_budget')
        finally:
            self.f_norm.rng=old
            if store is not None:
                store.flush()
                Path('efial_failure_pool.json').write_text(json.dumps(dict(file='efial_failure_pool.npy',capacity=max_num,used_count=pool_count,valid_rows='only [0:used_count]; each proposal references its prior prefix',history='cumulative',parameters='physical'),indent=2))


# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'pilot_fraction': {'type': 'number', 'default': 0.4, 'unit': 'dimensionless', 'description': 'pilot fraction', 'minimum': 0, 'exclusiveMinimum': True, 'maximum': 1, 'exclusiveMaximum': True}, 'pilot_batch_size': {'type': 'integer', 'default': 1000, 'unit': 'count', 'description': 'pilot batch size', 'minimum': 1}, 'batch_size': {'type': 'integer', 'default': 100, 'unit': 'count', 'description': 'batch size', 'minimum': 1}, 'target_fraction': {'type': 'number', 'default': 0.1, 'unit': 'dimensionless', 'description': 'target fraction', 'minimum': 0, 'exclusiveMinimum': False, 'maximum': 1, 'exclusiveMaximum': True}, 'proposal_scale': {'type': 'number', 'default': 1.0, 'unit': 'dimensionless', 'description': 'proposal scale', 'minimum': 0, 'exclusiveMinimum': True}, 'max_anchor_history': {'type': 'integer', 'default': 0, 'unit': 'count', 'description': '0 accumulates all failures; positive values reproduce bounded historical experiments', 'minimum': 0}}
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
