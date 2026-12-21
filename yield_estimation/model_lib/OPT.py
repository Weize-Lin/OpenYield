# Adapted from ShenShan123/OpenYield @8b3fe9b41f14d4e60754a20771bdb8f06e7c1b86.
# Apache-2.0; method and intentional differences: docs/research/new_estimators/PROVENANCE.md.
"""Fixed-design learned-flow IS subproblem; not the full OPT sizing optimizer."""
from __future__ import annotations
from typing import Any
import hashlib,time
import numpy as np
from .paper_common import PaperRuntime
from ._learning_support import setup,pilot,parameters,ExactTargetProposal
DEFAULT_PARAMETERS=dict(pilot_fraction=.4,pilot_batch_size=1000,batch_size=100,target_fraction=.8,max_failure_history=512,num_flow_steps=4,hidden_features=36,num_hidden_layers=2,n_train_epochs=20,flow_lr=.0001,flow_initialization='identity')
def normalize_parameters(values):return parameters(DEFAULT_PARAMETERS,values,{'flow_initialization':('identity','library')})

class _NFlowsProposal:
    """Small adapter around the CNF library used by the CrossTopo OPT donor."""

    def __init__(self, failures: np.ndarray, seed: int, config: dict[str, Any]) -> None:
        import torch
        from nflows.distributions.normal import StandardNormal
        from nflows.flows.base import Flow
        from nflows.transforms.autoregressive import MaskedAffineAutoregressiveTransform
        from nflows.transforms.base import CompositeTransform
        from nflows.transforms.permutations import RandomPermutation

        torch.manual_seed(seed)
        dimension = failures.shape[1]
        transforms = []
        for _ in range(int(config.get("num_flow_steps", 4))):
            transforms.extend([
                RandomPermutation(features=dimension),
                MaskedAffineAutoregressiveTransform(
                    features=dimension,
                    hidden_features=int(config.get("hidden_features", max(16, 2 * dimension))),
                    num_blocks=int(config.get("num_hidden_layers", 2)),
                ),
            ])
        if config.get('flow_initialization','library')=='identity':
            # Stable MAF start: unit scale/zero shift, preserving the same flow family.
            for transform in transforms:
                if isinstance(transform,MaskedAffineAutoregressiveTransform):
                    final=transform.autoregressive_net.final_layer
                    with torch.no_grad():
                        final.weight.zero_();final.bias.zero_()
                        final.bias[0::2]=float(np.log(np.expm1(1-transform._epsilon)))
        self._torch = torch
        self._flow = Flow(
            CompositeTransform(transforms), StandardNormal(shape=[dimension])
        )
        optimizer = torch.optim.Adam(
            self._flow.parameters(), lr=float(config.get("flow_lr", 1e-4))
        )
        data = torch.tensor(failures, dtype=torch.float32)
        self._flow.train()
        for _ in range(int(config.get("n_train_epochs", 20))):
            optimizer.zero_grad()
            loss = -self._flow.log_prob(data).mean()
            if not torch.isfinite(loss):raise FloatingPointError('Nonfinite flow training loss')
            loss.backward()
            torch.nn.utils.clip_grad_norm_(self._flow.parameters(), 1.0)
            optimizer.step()

    def sample(self, count: int, rng: np.random.Generator) -> np.ndarray:
        self._torch.manual_seed(int(rng.integers(0, 2**31 - 1)))
        self._flow.eval()
        with self._torch.no_grad():
            return self._flow.sample(count).cpu().numpy().astype(float)

    def log_pdf(self, samples: np.ndarray) -> np.ndarray:
        self._flow.eval()
        with self._torch.no_grad():
            tensor = self._torch.tensor(samples, dtype=self._torch.float32)
            return self._flow.log_prob(tensor).cpu().numpy().astype(float)



class _FlowMixture:
    def __init__(self,r,flow,ratio):self.r,self.flow,self.ratio=r,flow,ratio
    def sample(self,count,rng,*,per_component=False):
        nq=round(count*(1-self.ratio));nq=min(count-1,max(1,nq)) if count>1 else 0;nt=count-nq;self.alpha=nt/count
        target=self.r.target.sample(nt);start=time.perf_counter();q=self.r.physical(self.flow.sample(nq,rng)) if nq else np.empty((0,len(self.r.means)))
        metrics=self.r.algorithm.model_metrics;metrics['prediction_seconds']+=time.perf_counter()-start;metrics['prediction_rows']+=nq;metrics['generated_rows']=metrics.get('generated_rows',0)+nq
        self.last_target_mask=np.r_[np.ones(nt,bool),np.zeros(nq,bool)];self.last_component_labels=np.r_[np.zeros(nt,int),np.ones(nq,int)]
        return np.vstack([target,q])
    def log_pdf(self,x):
        lf=self.r.target.log_pdf(x)
        if self.alpha==1:return lf
        start=time.perf_counter();lq=self.flow.log_pdf(self.r.standardized(x))-np.log(self.r.sigma).sum()
        metrics=self.r.algorithm.model_metrics;metrics['prediction_seconds']+=time.perf_counter()-start;metrics['prediction_rows']+=len(x);metrics['density_rows']=metrics.get('density_rows',0)+len(x)
        return np.logaddexp(lf+np.log(self.alpha),lq+np.log1p(-self.alpha))
    def snapshot(self):return dict(type='fixed_design_nflows_target_mixture',target_fraction=self.alpha,coordinates='z=(x-mu)/sigma; physical density includes Jacobian',backend='nflows_MAF',model_state_sha256=self.flow.state_sha,paper_scope='single fixed design; no conditional transfer or sizing optimization')

class OPT:
    def __init__(self,target,bench,seed=0,operation='read',target_cell=(0,0)):setup(self,target,bench,seed,operation,target_cell)
    def start_estimate(self,max_num,*,strict_budget=True):
        if max_num<2:raise ValueError('OPT requires budget >=2')
        import torch,nflows
        torch.set_num_threads(int(__import__('os').environ.get('OPENYIELD_NUM_THREADS','1')))
        s=self.paper_settings;r=PaperRuntime(self,max_num,'opt',s,'OPT senior fixed-design flow IS; not conditional optimization')
        rng=np.random.default_rng(self.seed);old=self.f_norm.rng;self.f_norm.rng=rng;r.formal_rng=rng
        try:
            x,y,failed=pilot(r,s,rng);indices=np.flatnonzero(failed)
            pool=x[indices] if len(indices) else x[[int(np.argmin(y) if self.operation.endswith('snm') else np.argmax(y))]]
            r.initialize(x,y,failed,indices,dict(pilot_contributes=True,no_failed_pilot=not bool(len(indices)),source_fallback='worst measured point when no failure',backend='nflows_MAF',conditional_design_transfer=False))
            while self.submitted_samples<max_num:
                start=time.perf_counter();model_seed=int(rng.integers(0,2**31-1));flow=_NFlowsProposal(r.standardized(pool),model_seed,s)
                flow.state_sha=hashlib.sha256(b''.join(k.encode()+v.detach().cpu().numpy().tobytes() for k,v in flow._flow.state_dict().items())).hexdigest()
                elapsed=time.perf_counter()-start;self.model_metrics['training_calls']+=1;self.model_metrics['training_rows_processed']+=len(pool);self.model_metrics['training_seconds']+=elapsed;self.model_metrics['backend']='nflows_MAF'
                r.emit('model_training',backend='nflows_MAF',rows=len(pool),dimension=len(r.means),seconds=elapsed,model_seed=model_seed,model_state_sha256=flow.state_sha,training_input_sha256=hashlib.sha256(pool.tobytes()).hexdigest())
                n=min(s['batch_size'],max_num-self.submitted_samples);proposal=_FlowMixture(r,flow,s['target_fraction']);record=r.formal(proposal,n)
                # One log-density evaluation per formal draw; sample generation is separate.
                new=record['samples'][record['indicator'] & record['support']]
                if len(new):pool=np.vstack([pool,new])[-s['max_failure_history']:]
                r.emit('flow_failure_pool',retained=len(pool),new_failures=len(new),target_fraction=proposal.alpha,old_contributions_recounted=False)
            self.model_metrics['final_training_rows']=len(pool);r.finish('complete_fixed_budget')
        finally:self.f_norm.rng=old


# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'pilot_fraction': {'type': 'number', 'default': 0.4, 'unit': 'dimensionless', 'description': 'pilot fraction', 'minimum': 0, 'exclusiveMinimum': True, 'maximum': 1, 'exclusiveMaximum': True}, 'pilot_batch_size': {'type': 'integer', 'default': 1000, 'unit': 'count', 'description': 'pilot batch size', 'minimum': 1}, 'batch_size': {'type': 'integer', 'default': 100, 'unit': 'count', 'description': 'batch size', 'minimum': 1}, 'target_fraction': {'type': 'number', 'default': 0.8, 'unit': 'dimensionless', 'description': 'target fraction', 'minimum': 0, 'exclusiveMinimum': False, 'maximum': 1, 'exclusiveMaximum': True}, 'max_failure_history': {'type': 'integer', 'default': 512, 'unit': 'count', 'description': 'max failure history', 'minimum': 1}, 'num_flow_steps': {'type': 'integer', 'default': 4, 'unit': 'count', 'description': 'num flow steps', 'minimum': 1}, 'hidden_features': {'type': 'integer', 'default': 36, 'unit': 'count', 'description': 'hidden features', 'minimum': 1}, 'num_hidden_layers': {'type': 'integer', 'default': 2, 'unit': 'count', 'description': 'num hidden layers', 'minimum': 1}, 'n_train_epochs': {'type': 'integer', 'default': 20, 'unit': 'count', 'description': 'n train epochs', 'minimum': 1}, 'flow_lr': {'type': 'number', 'default': 0.0001, 'unit': 'dimensionless', 'description': 'flow lr', 'minimum': 0, 'exclusiveMinimum': True}, 'flow_initialization': {'type': 'string', 'default': 'identity', 'unit': 'dimensionless', 'description': 'flow initialization', 'enum': ['identity', 'library']}}
def create_algorithm(c):
    operation=c['operation']
    target=c['target']
    recorder=c['recorder']
    config=c['config']
    options=c['options']
    from importlib import import_module
    cls = OPT
    algorithm = cls(target, recorder, seed=config['seed'], operation=operation, target_cell=options['target'])
    return algorithm

def execution_settings(parameters):
    parameters.update(formal_batch=parameters['batch_size'])
    return parameters
