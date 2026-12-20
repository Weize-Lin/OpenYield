"""Bounded CPU performance probe. No solver and no formal batch launch."""
import os
os.environ.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',CUDA_VISIBLE_DEVICES='')
import sys,json,time,argparse,resource,hashlib
from pathlib import Path
def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1048576),b''):h.update(b)
    return h.hexdigest()
def main():
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--action',choices=('verify','train','efial','fusis','opt'),required=True);a=p.parse_args()
    a.output.mkdir(parents=True,exist_ok=True);receipt=a.output/(a.action+'.json')
    if receipt.exists():raise FileExistsError('Existing probe retained: '+str(receipt))
    import numpy as np,joblib,torch,sklearn,scipy
    torch.set_num_threads(1);m=json.loads((a.data/'manifest.json').read_text())
    for rel,h in m['files'].items():
        if sha(a.data/rel)!=h:raise ValueError('Probe input changed: '+rel)
    from research.surrogate import threshold_expanded as E
    from research.surrogate import threshold_study as T
    from yield_estimation.evaluation.algorithm_config import current_profile
    artifact=a.data/'model_v3/fixed_response_method_checks/fixed_model.joblib';model=joblib.load(artifact)
    versions=dict(python=sys.version,numpy=np.__version__,scipy=scipy.__version__,sklearn=sklearn.__version__,torch=torch.__version__)
    started=time.perf_counter();import subprocess
    report=dict(source_revision=subprocess.check_output(['git','rev-parse','HEAD'],cwd=Path(__file__).resolve().parents[2],text=True).strip(),source_modified=bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=Path(__file__).resolve().parents[2],text=True).strip()),action=a.action,dependencies=versions,model_sha=sha(artifact),device='cpu',xyce_processes=0)
    if a.action=='verify':
        with np.load(a.data/'compatibility.npz') as z:
            y=model.predict(z['parameters']);error=float(np.max(abs(y-z['snm_mv'])))
            if not np.allclose(y,z['snm_mv'],rtol=1e-10,atol=1e-9):raise ValueError('Frozen model prediction mismatch: '+str(error))
            report.update(rows=len(y),max_abs_error_mv=error)
    elif a.action=='train':
        from yield_estimation.model_lib.FUSIS import _FailureProbabilitySurrogate,DEFAULT_PARAMETERS
        from sklearn.svm import SVC
        z=np.load(a.data/'training.npz');x=z['parameters'];labels=z['snm_v']<.32765
        from research.surrogate.common import MEANS
        x=(x-np.array(MEANS))/(.05*abs(np.array(MEANS)));rows=[]
        original=SVC.fit;timings=[]
        def fit(self,*args,**kwargs):
            t=time.perf_counter()
            try:return original(self,*args,**kwargs)
            finally:timings.append(time.perf_counter()-t)
        SVC.fit=fit
        try:
            for n in (4000,10000,40000):
                learner=_FailureProbabilitySurrogate(2026112801,DEFAULT_PARAMETERS);t=time.perf_counter();before=len(timings);learner.fit(x[:n],labels[:n]);total=time.perf_counter()-t;svm=sum(timings[before:]);t=time.perf_counter();learner.predict_failure_probability(x[:2000]);prediction=time.perf_counter()-t
                row=dict(rows=n,failures=int(labels[:n].sum()),fit_seconds=total,svm_seconds=svm,non_svm_seconds=total-svm,non_svm_scope='DNN plus feature extraction/scaling/import overhead',predict_2000_seconds=prediction,model_devices=sorted({str(v.device) for v in learner._feature_extractor.parameters()}),peak_rss_KiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
                rows.append(row);print(json.dumps(row),flush=True)
        finally:SVC.fit=original
        report['training']=rows;report['source']='first 40000 saved real target-MC rows; training performance only, not estimator result'
    else:
        name=a.action;profile=current_profile(dict(id=name,algorithm=name,parameters={'batch_size':1000} if name=='fusis' else {}),2000)
        t=time.perf_counter();row=E.one(model,profile,2026112801,.32765,a.output/name,2000);report['run']=row
        report['output_bytes']=sum(f.stat().st_size for f in (a.output/name).rglob('*') if f.is_file());report['output_files']=sum(1 for f in (a.output/name).rglob('*') if f.is_file())
        report['profile']=profile
        if row['status']!='complete':report['probe_issue']=row.get('error') or row['status']
    report.update(wall_seconds=time.perf_counter()-started,peak_rss_KiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    receipt.write_text(json.dumps(report,indent=2,allow_nan=False));print('PERFORMANCE_RECEIPT',receipt,flush=True)
if __name__=='__main__':main()
