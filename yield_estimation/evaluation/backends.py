"""Two evaluation sources under the same recorder; no estimator logic here.

Model artifacts are registered by the local owner, never uploaded via HTTP.
"""
import hashlib,json,os,re,time
from pathlib import Path
import numpy as np

def _entry(identifier):
    if not isinstance(identifier,str) or not re.fullmatch('[A-Za-z0-9_-]{1,64}',identifier):raise ValueError('Invalid model_id')
    registry=os.environ.get('OPENYIELD_MODEL_REGISTRY')
    if not registry:raise ValueError('Set OPENYIELD_MODEL_REGISTRY to an owner-managed local registry')
    path=Path(registry).resolve();entry=json.loads(path.read_text())['models'][identifier]
    artifact=(path.parent/entry['artifact']).resolve()
    return entry,artifact

def normalize_backend(value):
    if not isinstance(value,dict) or set(value)-{'kind','model_id','sha256','spec_sha256'}:raise ValueError('Invalid backend configuration')
    kind=value.get('kind','xyce')
    if kind=='xyce':
        if set(value)-{'kind'}:raise ValueError('Xyce needs no model settings')
        return dict(kind='xyce')
    if kind!='predicted_snm':raise ValueError('Choose xyce or predicted_snm')
    entry,artifact=_entry(value.get('model_id'))
    digest=hashlib.sha256(json.dumps(entry,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    for key,expected in [('sha256',entry['sha256']),('spec_sha256',digest)]:
        if key in value and value[key]!=expected:raise ValueError('Frozen model registration changed: '+key)
    return dict(kind=kind,model_id=value['model_id'],sha256=entry['sha256'],spec_sha256=digest)

class ModelMeasurements:
    is_prediction = True
    def __init__(self,model,budget,unit):
        self.model,self.budget,self.unit=model,budget,unit
        self.requested=self.returned=0;self.seconds=0.;self.negative_outputs=0

    def run_mc_simulation(self,*,operation,target_row,target_col,mc_runs,vars,**kwargs):
        values=np.asarray(vars,dtype=float)
        if operation!='hold_snm' or (target_row,target_col)!=(0,0) or values.shape!=(mc_runs,18) or not np.isfinite(values).all():
            raise ValueError('Registered prediction requires 18 physical parameters, 1x1 Hold [0,0]')
        if self.requested+mc_runs>self.budget:raise ValueError('Model query budget exceeded')
        self.requested+=mc_runs;start=time.perf_counter()
        predicted=np.asarray(self.model.predict(values),dtype=float).reshape(-1)
        self.seconds+=time.perf_counter()-start
        if len(predicted)!=mc_runs or not np.isfinite(predicted).all():raise ValueError('Unusable model output')
        self.returned+=mc_runs;self.negative_outputs+=int((predicted<0).sum())
        return predicted*(.001 if self.unit=='mV' else 1.)

def prepare(config,options,output,summary,services):
    backend=config.get('backend',dict(kind='xyce'))
    if backend['kind']=='xyce':
        xyce=services['shutil'].which('Xyce')
        if not xyce:raise RuntimeError('Xyce not found; activate openyield')
        summary.update(services['xyce_fingerprint'](xyce),backend='xyce')
        return services['build_evaluation_case'](config,options,output,summary)
    normalize_backend(backend)  # Recheck frozen registration in every task.
    entry,artifact=_entry(backend['model_id'])
    if options['cell_type']!='SRAM_6T_CELL' or options['array']!=[1,1,False] or options['target']!=[0,0] or options['operation']!='hold_snm' or options['variation_mode']!='custom':
        raise ValueError('Frozen model supports only 1x1 custom 6T Hold [0,0]')
    binding=entry['experiment']
    actual={k:config[k] for k in ['corner','vdd','temperature_c','relative_std','u0_positive']}
    actual['circuit']=options
    if actual!=binding:raise ValueError('Circuit/process differ from the registered model scope')
    if hashlib.sha256(artifact.read_bytes()).hexdigest()!=entry['sha256']:raise ValueError('Model artifact SHA-256 mismatch')
    import joblib,sklearn,scipy
    dependencies=dict(numpy=np.__version__,sklearn=sklearn.__version__,scipy=scipy.__version__)
    if dependencies!=entry['dependencies']:raise ValueError('Frozen prediction dependencies differ')
    if entry['output_unit'] not in ('mV','V'):raise ValueError('Model output unit must be V or mV')
    means=np.asarray(entry['means'],dtype=float)
    if means.shape!=(18,) or not np.isfinite(means).all() or (means==0).any() or not config['u0_positive']:
        raise ValueError('Registered means/process are invalid')
    from .common import IndependentProcess
    target=IndependentProcess(means,config['relative_std'],config['seed'])
    summary.update(backend='predicted_snm',sampling_source='predicted_snm',model_sha256=entry['sha256'],
        prediction_model_id=backend['model_id'],prediction_spec_sha256=backend['spec_sha256'],
        prediction_dependencies=dependencies,xyce_processes=0,resolved_circuit=options,
        rows=options['array'][0],cols=options['array'][1],target=options['target'],
        driver_sizes=entry['driver_sizes'],timing=entry['timing'],interconnect=entry['interconnect'],equivalent=entry['equivalent'],
        nominal_parameters_per_cell=means.tolist(),bitcell_parameter_order=entry['parameter_order'])
    return means,target,ModelMeasurements(joblib.load(artifact),config['budget'],entry['output_unit'])

def record_model_cost(summary,recorder):
    if summary.get('backend')!='predicted_snm':return
    summary.update(model_requested_rows=recorder.submitted if recorder else 0,
        model_returned_rows=recorder.returned if recorder else 0,xyce_processes=0,
        simulator_submitted_samples=0,simulator_returned_samples=0,
        prediction_negative_outputs=getattr(getattr(recorder,'testbench',None),'negative_outputs',0))
    context=summary.get('research_cost',{})
    context['model_query_cap']=context.get('xyce_cap')
    context['xyce_cap']=0
    for row in context.get('phases',{}).values():
        row['model_submitted']=row.get('xyce_submitted',0);row['model_returned']=row.get('xyce_returned',0)
        row['xyce_submitted']=row['xyce_returned']=0
