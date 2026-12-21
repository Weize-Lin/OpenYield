# Adapted from ShenShan123/OpenYield @8b3fe9b41f14d4e60754a20771bdb8f06e7c1b86.
# Apache-2.0; method and intentional differences: docs/research/new_estimators/PROVENANCE.md.
"""Surrogate-probability MH correction; explicit senior engineering adaptation."""
from __future__ import annotations
from typing import Any,Optional
import json,time,hashlib,pickle
import numpy as np
from .paper_common import PaperRuntime
from ._learning_support import setup,pilot,parameters,train,predict,ExactTargetProposal
DEFAULT_PARAMETERS=dict(pilot_fraction=.4,pilot_batch_size=1000,batch_size=100,surrogate_mc_samples=2000,mcmc_step_size=.2,mcmc_burn_in=100,surrogate_backend='deep_kernel_svm',n_dnn_epochs=20,dnn_lr=.001,svm_c=10.,svm_gamma=.1,svm_cache_mb=200,probability_floor=.000001,validation_fraction=.1)
def normalize_parameters(values):return parameters(DEFAULT_PARAMETERS,values,{'surrogate_backend':('deep_kernel_svm','rbf_svm')})

class _FailureProbabilitySurrogate:
    """RBF-SVM surrogate used by the normalized CrossTopo FUSIS flow.

    The CrossTopo donor trains a neural feature extractor before its RBF SVM.
    The base environment may not include Torch, so this adapter keeps
    the same probabilistic-classifier contract and uses sklearn's RBF SVM when
    available, with a deterministic NumPy RBF fallback.
    """

    def __init__(self, seed: int, config: dict[str, Any]) -> None:
        self.seed = seed
        self.config = config
        self.backend = "numpy_rbf"
        self._model: Any = None
        self._scaler: Any = None
        self._torch: Any = None
        self._feature_extractor: Any = None
        self._output_layer: Any = None
        self._constant: Optional[float] = None
        self._positive = np.empty((0, 0))
        self._negative = np.empty((0, 0))
        self._bandwidth = 1.0

    def fit(self, samples: np.ndarray, labels: np.ndarray) -> None:
        samples = np.asarray(samples, dtype=float)
        labels = np.asarray(labels, dtype=bool).reshape(-1)
        classes = np.unique(labels)
        if classes.size < 2:
            self._constant = float(classes[0]) if classes.size else 0.0
            self.backend = "constant"
            return
        self._constant = None
        requested = str(self.config.get("surrogate_backend", "auto"))
        if requested not in {"auto", "deep_kernel_svm", "rbf_svm", "numpy_rbf"}:
            raise ValueError(
                "surrogate_backend must be 'auto', 'deep_kernel_svm', "
                "'rbf_svm', or 'numpy_rbf'"
            )
        if requested in {"auto", "deep_kernel_svm"}:
            try:
                import torch
                import torch.nn as nn
                from sklearn.preprocessing import StandardScaler
                from sklearn.svm import SVC

                torch.manual_seed(self.seed)
                input_dimension = samples.shape[1]
                if self._feature_extractor is None:
                    self._feature_extractor = nn.Sequential(
                        nn.Linear(input_dimension, input_dimension * 4),
                        nn.ReLU(),
                        nn.Dropout(0.5),
                        nn.Linear(input_dimension * 4, input_dimension * 2),
                        nn.ReLU(),
                        nn.Dropout(0.5),
                        nn.Linear(input_dimension * 2, input_dimension),
                    )
                    self._output_layer = nn.Linear(input_dimension, 1)
                    x_tensor = torch.tensor(samples, dtype=torch.float32)
                    y_tensor = torch.tensor(
                        labels.astype(float), dtype=torch.float32
                    ).reshape(-1, 1)
                    positive = float(y_tensor.sum())
                    negative = float(len(y_tensor) - positive)
                    criterion = nn.BCEWithLogitsLoss(
                        pos_weight=torch.tensor([negative / max(positive, 1e-6)])
                    )
                    optimizer = torch.optim.Adam(
                        list(self._feature_extractor.parameters())
                        + list(self._output_layer.parameters()),
                        lr=float(self.config.get("dnn_lr", 1e-3)),
                    )
                    self._feature_extractor.train()
                    for _ in range(int(self.config.get("n_dnn_epochs", 20))):
                        optimizer.zero_grad()
                        logits = self._output_layer(self._feature_extractor(x_tensor))
                        loss = criterion(logits, y_tensor)
                        loss.backward()
                        optimizer.step()
                self._feature_extractor.eval()
                with torch.no_grad():
                    features = self._feature_extractor(
                        torch.tensor(samples, dtype=torch.float32)
                    ).numpy()
                self._scaler = StandardScaler().fit(features)
                self._model = SVC(
                    kernel="rbf",
                    cache_size=float(self.config.get("svm_cache_mb", 200)),
                    probability=True,
                    class_weight="balanced",
                    C=float(self.config.get("svm_c", 10.0)),
                    gamma=self.config.get("svm_gamma", 0.1),
                    random_state=self.seed,
                ).fit(self._scaler.transform(features), labels.astype(int))
                self._torch = torch
                self.backend = "deep_kernel_svm"
                return
            except ImportError:
                if requested == "deep_kernel_svm":
                    raise ImportError(
                        "FUSIS surrogate_backend='deep_kernel_svm' requires "
                        "both torch and scikit-learn"
                    )
        if requested != "numpy_rbf":
            try:
                from sklearn.preprocessing import StandardScaler
                from sklearn.svm import SVC

                self._scaler = StandardScaler().fit(samples)
                transformed = self._scaler.transform(samples)
                self._model = SVC(
                    kernel="rbf",
                    cache_size=float(self.config.get("svm_cache_mb", 200)),
                    probability=True,
                    class_weight="balanced",
                    C=float(self.config.get("svm_c", 10.0)),
                    gamma=self.config.get("svm_gamma", "scale"),
                    random_state=self.seed,
                ).fit(transformed, labels.astype(int))
                self.backend = "rbf_svm"
                return
            except ImportError:
                if requested == "rbf_svm":
                    raise
        self._positive = samples[labels]
        self._negative = samples[~labels]
        pair_scale = np.std(samples, axis=0)
        positive_scale = pair_scale[pair_scale > 0]
        self._bandwidth = float(np.median(positive_scale)) if positive_scale.size else 1.0
        self.backend = "numpy_rbf"

    def predict_failure_probability(self, samples: np.ndarray) -> np.ndarray:
        values = np.asarray(samples, dtype=float)
        if self._constant is not None:
            probability = np.full(values.shape[0], self._constant, dtype=float)
        elif self.backend == "deep_kernel_svm":
            self._feature_extractor.eval()
            with self._torch.no_grad():
                features = self._feature_extractor(
                    self._torch.tensor(values, dtype=self._torch.float32)
                ).numpy()
            probability = self._model.predict_proba(
                self._scaler.transform(features)
            )[:, 1]
        elif self.backend == "rbf_svm":
            probability = self._model.predict_proba(
                self._scaler.transform(values)
            )[:, 1]
        else:
            def nearest(reference: np.ndarray) -> np.ndarray:
                diff = values[:, None, :] - reference[None, :, :]
                return np.min(np.sum(diff * diff, axis=2), axis=1)

            positive_distance = nearest(self._positive)
            negative_distance = nearest(self._negative)
            logits = np.clip(
                (negative_distance - positive_distance)
                / max(self._bandwidth ** 2, np.finfo(float).tiny),
                -40.0,
                40.0,
            )
            probability = 1.0 / (1.0 + np.exp(-logits))
        clip = self.config.get("probability_clip", (1e-6, 1.0 - 1e-6))
        return np.clip(probability, float(clip[0]), float(clip[1]))



class _MCMCProposal:
    def __init__(self,r,model,training,labels,normalizer,settings):self.r,self.model,self.training,self.labels,self.normalizer,self.s=r,model,training,labels,normalizer,settings
    def h(self,x):return predict(self.r.algorithm,self.model,self.r.standardized(x))
    def log_pdf(self,x):return self.r.target.log_pdf(x)+np.log(self.h(x))-np.log(self.normalizer)
    def sample(self,count,rng,*,per_component=False):
        failed=np.flatnonzero(self.labels);current=self.training[int(rng.choice(failed))].copy();self.start_point=current.copy()
        def log_target(xx):return float(self.r.target.log_pdf(xx[None])[0]+np.log(self.h(xx[None])[0]))
        step=self.s['mcmc_step_size'];burn=max(count,self.s['mcmc_burn_in']);current_log=log_target(current);out=[];accepted=0
        for i in range(burn+count):
            candidate=current+rng.normal(0.,step,len(current))*self.r.sigma;new_log=log_target(candidate)
            if np.log(rng.random())<min(0.,new_log-current_log):current,current_log=candidate,new_log;accepted+=1
            if i<burn and i and i%50==0:
                rate=accepted/(i+1)
                if rate<.2:step/=1.2
                elif rate>.4:step*=1.2
            if i>=burn:out.append(current.copy())
        self.actual_burn_in=burn;self.final_step_size=step;self.acceptance=accepted/(burn+count);self.last_target_mask=np.zeros(count,bool);self.last_component_labels=np.zeros(count,int)
        return np.asarray(out)
    def snapshot(self):return dict(type='surrogate_guided_MH',density_scope='nominal_stationary_target_not_exact_finite_chain_law',normalizer=self.normalizer,surrogate_backend=self.model.backend,model_state_sha256=self.model.state_sha,configured_burn_in=self.s['mcmc_burn_in'],actual_burn_in=self.actual_burn_in,initial_step_sigma=self.s['mcmc_step_size'],final_step_sigma=self.final_step_size,start_point=self.start_point.tolist(),normalizer_mc_rows=self.s['surrogate_mc_samples'],acceptance=getattr(self,'acceptance',None),probability_floor=self.s['probability_floor'])

class FUSIS:
    def __init__(self,target,bench,seed=0,operation='read',target_cell=(0,0)):setup(self,target,bench,seed,operation,target_cell)
    def start_estimate(self,max_num,*,strict_budget=True):
        if max_num<2:raise ValueError('FUSIS requires budget >=2')
        s=self.paper_settings
        if s['surrogate_backend']=='deep_kernel_svm':
            import torch
            torch.set_num_threads(1)
        import sklearn
        r=PaperRuntime(self,max_num,'fusis',s,'FUSIS senior soft-probability MH; fixed-cost engineering adaptation')
        rng=np.random.default_rng(self.seed);old=self.f_norm.rng;self.f_norm.rng=rng;r.formal_rng=rng
        config=dict(s,probability_clip=(s['probability_floor'],1-s['probability_floor']));model=_FailureProbabilitySurrogate(self.seed,config)
        try:
            x,y,failed=pilot(r,s,rng);r.initialize(x,y,failed,np.flatnonzero(failed),dict(pilot_contributes=True,validation_policy='fixed initial target holdout excluded from fitting'))
            held=min(len(x)-1,int(len(x)*s['validation_fraction']));vx,vy=x[:held].copy(),failed[:held].copy();held_keys={row.tobytes() for row in vx};keep=np.array([row.tobytes() not in held_keys for row in x[held:]],bool);training,labels=x[held:][keep].copy(),failed[held:][keep].copy()
            np.save('model_validation_indices.npy',np.arange(held));training_keys={row.tobytes() for row in training}
            while self.submitted_samples<max_num:
                train(r,s['surrogate_backend'],model,r.standardized(training),labels)
                state=(model.backend,model._constant,model._model,model._scaler,{k:v.detach().cpu().numpy() for k,v in model._feature_extractor.state_dict().items()} if model._feature_extractor is not None else None)
                model.state_sha=hashlib.sha256(pickle.dumps(state,protocol=4)).hexdigest()
                self.model_metrics['unique_training_inputs']=len(training_keys)
                if held:
                    predicted=predict(self,model,r.standardized(vx))>=.5;v=dict(rows=held,actual_failures=int(vy.sum()),false_success=int((vy & ~predicted).sum()),false_failure=int((~vy & predicted).sum()),independent_of_training=True)
                    self.model_metrics['validation'].append(v);r.emit('model_validation',**v)
                target_draws=self.f_norm.sample(s['surrogate_mc_samples']);normalizer=float(predict(self,model,r.standardized(target_draws)).mean())
                n=min(s['batch_size'],max_num-self.submitted_samples)
                if labels.any() and (~labels).any():proposal=_MCMCProposal(r,model,training,labels,normalizer,s)
                else:
                    # Source samples f in this branch. Its old 1/p_hat correction was inconsistent.
                    proposal=ExactTargetProposal(self.f_norm)
                record=r.formal(proposal,n);mask=record['support'] & np.array([row.tobytes() not in held_keys for row in record['samples']],bool);training_keys.update(row.tobytes() for row in record['samples'][mask]);training=np.vstack([training,record['samples'][mask]]);labels=np.r_[labels,record['indicator'][mask]]
                r.emit('surrogate_round',normalizer=normalizer,normalizer_mc_rows=s['surrogate_mc_samples'],training_rows=len(training),fallback_direct_target=isinstance(proposal,ExactTargetProposal))
            self.model_metrics['final_training_rows']=len(training);self.model_metrics['validation_rows']=held
            r.finish('complete_fixed_budget')
        finally:self.f_norm.rng=old


# Public configuration and construction hooks; numerical method above is unchanged.
PARAMETER_SCHEMA = {'svm_cache_mb': {'type': 'integer', 'default': 200, 'unit': 'MiB', 'description': 'libsvm kernel cache memory; execution resource, not model kernel width', 'minimum': 1}, 'pilot_fraction': {'type': 'number', 'default': 0.4, 'unit': 'dimensionless', 'description': 'pilot fraction', 'minimum': 0, 'exclusiveMinimum': True, 'maximum': 1, 'exclusiveMaximum': True}, 'pilot_batch_size': {'type': 'integer', 'default': 1000, 'unit': 'count', 'description': 'pilot batch size', 'minimum': 1}, 'batch_size': {'type': 'integer', 'default': 100, 'unit': 'count', 'description': 'batch size', 'minimum': 1}, 'surrogate_mc_samples': {'type': 'integer', 'default': 2000, 'unit': 'count', 'description': 'surrogate mc samples', 'minimum': 1}, 'mcmc_step_size': {'type': 'number', 'default': 0.2, 'unit': 'sigma', 'description': 'mcmc step size', 'minimum': 0, 'exclusiveMinimum': True}, 'mcmc_burn_in': {'type': 'integer', 'default': 100, 'unit': 'count', 'description': 'mcmc burn in', 'minimum': 1}, 'surrogate_backend': {'type': 'string', 'default': 'deep_kernel_svm', 'unit': 'dimensionless', 'description': 'surrogate backend', 'enum': ['deep_kernel_svm', 'rbf_svm']}, 'n_dnn_epochs': {'type': 'integer', 'default': 20, 'unit': 'count', 'description': 'n dnn epochs', 'minimum': 1}, 'dnn_lr': {'type': 'number', 'default': 0.001, 'unit': 'dimensionless', 'description': 'dnn lr', 'minimum': 0, 'exclusiveMinimum': True}, 'svm_c': {'type': 'number', 'default': 10.0, 'unit': 'dimensionless', 'description': 'svm c', 'minimum': 0, 'exclusiveMinimum': True}, 'svm_gamma': {'type': 'number', 'default': 0.1, 'unit': 'dimensionless', 'description': 'svm gamma', 'minimum': 0, 'exclusiveMinimum': True}, 'probability_floor': {'type': 'number', 'default': 1e-06, 'unit': 'dimensionless', 'description': 'probability floor', 'minimum': 0, 'exclusiveMinimum': True, 'maximum': 0.5, 'exclusiveMaximum': True}, 'validation_fraction': {'type': 'number', 'default': 0.1, 'unit': 'dimensionless', 'description': 'validation fraction', 'minimum': 0, 'exclusiveMinimum': False, 'maximum': 1, 'exclusiveMaximum': True}}
def create_algorithm(c):
    operation=c['operation']
    target=c['target']
    recorder=c['recorder']
    config=c['config']
    options=c['options']
    from importlib import import_module
    cls = FUSIS
    algorithm = cls(target, recorder, seed=config['seed'], operation=operation, target_cell=options['target'])
    return algorithm

def execution_settings(parameters):
    parameters.update(formal_batch=parameters['batch_size'])
    return parameters
