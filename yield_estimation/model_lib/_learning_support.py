"""Shared recording/target draws for learned estimators; no independent runner."""
import math,time,hashlib
import numpy as np

def parameters(defaults, supplied, choices=None):
    if not isinstance(supplied,dict) or set(supplied)-set(defaults):raise ValueError('Unknown learned-estimator parameters')
    values=dict(defaults,**supplied)
    for key,value in values.items():
        if isinstance(defaults[key],int):
            if type(value) is not int or value<1:raise ValueError(key+' must be a positive integer')
        elif isinstance(defaults[key],float):
            if type(value) not in (int,float) or not math.isfinite(value) or value<0:raise ValueError(key+' must be finite and nonnegative')
        elif not isinstance(value,type(defaults[key])):raise ValueError('Invalid '+key)
    for key,allowed in (choices or {}).items():
        if values[key] not in allowed:raise ValueError('Unsupported '+key)
    for key in ['pilot_fraction','validation_fraction','target_fraction']:
        if key in values and not 0<=values[key]<1:raise ValueError(key+' must be in [0,1)')
    if not 0<values['pilot_fraction']<1:raise ValueError('pilot_fraction must be positive')
    for key in ['proposal_scale','mcmc_step_size','dnn_lr','svm_c','svm_gamma','flow_lr']:
        if key in values and values[key]<=0:raise ValueError(key+' must be positive')
    if 'probability_floor' in values and not 0<values['probability_floor']<.5:raise ValueError('probability_floor must be in (0,.5)')
    return values

def setup(a,target,bench,seed=0,operation='read',target_cell=(0,0)):
    a.f_norm,a.mc_testbench,a.seed=target,bench,int(seed)
    a.means=np.asarray(target.means);a.feature_num=len(a.means);a.operation=operation;a.read_target=tuple(target_cell)
    a.threshold=.32765 if operation.endswith('snm') else 3.745662e-9
    a.indicator=lambda y:np.asarray(y)<a.threshold if a.operation.endswith('snm') else np.asarray(y)>a.threshold
    a.model_metrics=dict(training_calls=0,training_rows_processed=0,training_seconds=0.,prediction_rows=0,prediction_seconds=0.,validation=[])

def pilot(r,settings,rng):
    a=r.algorithm;count=min(r.budget-1,max(1,round(r.budget*settings['pilot_fraction'])))
    x=r.target.sample(count);values=[];labels=[]
    for first in range(0,count,settings['pilot_batch_size']):
        xx=x[first:first+settings['pilot_batch_size']];y,failed=r.measure(xx,'initialization');lf=r.target.log_pdf(xx)
        a.estimation_records.append(dict(samples=xx.copy(),support=np.ones(len(xx),bool),log_f=lf.copy(),log_g=lf.copy(),indicator=failed.copy(),delays=y.copy(),stage='pilot',status='evaluated',from_target=np.ones(len(xx),bool),proposal_json='{"type":"exact_configured_target","stage":"pilot"}'))
        values.extend(y);labels.extend(failed)
    return x,np.asarray(values),np.asarray(labels,dtype=bool)

def train(r,kind,model,x,labels=None):
    a=r.algorithm;start=time.perf_counter();a.model_metrics['training_calls']+=1;a.model_metrics['training_rows_processed']+=len(x)
    model.fit(x,labels) if labels is not None else model.fit(x)
    elapsed=time.perf_counter()-start;a.model_metrics['training_seconds']+=elapsed
    a.model_metrics['last_training_rows']=len(x);a.model_metrics['backend']=getattr(model,'backend',kind)
    r.emit('model_training',backend=getattr(model,'backend',kind),requested_backend=kind,rows=len(x),dimension=x.shape[1],seconds=elapsed,training_input_sha256=hashlib.sha256(np.asarray(x,dtype=float).tobytes()).hexdigest(),model_queries_charged=0)

def predict(a,model,x):
    start=time.perf_counter();values=model.predict_failure_probability(x)
    a.model_metrics['prediction_rows']+=len(x);a.model_metrics['prediction_seconds']+=time.perf_counter()-start
    return values

class ExactTargetProposal:
    def __init__(self,target):self.target=target
    def sample(self,count,rng,*,per_component=False):
        x=self.target.sample(count);self.last_target_mask=np.ones(count,bool);self.last_component_labels=np.zeros(count,int);return x
    def log_pdf(self,x):return self.target.log_pdf(x)
    def snapshot(self):return dict(type='exact_configured_target',support='original_configured_target')
