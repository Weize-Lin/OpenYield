"""Frozen local CPU plan. Uses the existing compact production-model runner."""
import os
_threads=os.environ.get('OPENYIELD_NUM_THREADS','1')
os.environ.update(OMP_NUM_THREADS=_threads,OPENBLAS_NUM_THREADS=_threads,MKL_NUM_THREADS=_threads,CUDA_VISIBLE_DEVICES='')
import argparse,sys,time,subprocess,resource,shutil
from pathlib import Path
from research.surrogate.common import file_sha,load_json,write_json,verify_files,verify_historical_sources
from research.surrogate import threshold_expanded as E
from research.surrogate import threshold_study as T
from yield_estimation.evaluation.algorithm_config import current_profile
from yield_estimation.evaluation._process_limits import run_limited,forward_termination
R=Path(__file__).resolve().parents[2]

def prepare(output,old):
    old=old.resolve();output=output.resolve()
    if output.exists():raise FileExistsError('Choose an unused experiment output; previous records are retained')
    base=load_json(old/'plan.json');verify_historical_sources(R,base['core_hashes'],base['source'])
    if file_sha(T.BASE/'fixed_model.joblib')!=base['model_sha']:raise ValueError('Fixed response model changed')
    profiles={name:current_profile(dict(id=name,algorithm=name,configuration_name='source engineering adaptation',parameters={'batch_size':1000} if name=='fusis' else {}),100000) for name in ('efial','fusis','opt')}
    tasks=[]
    for group,threshold in base['thresholds_v'].items():
        for name in ('mc','mnis','ais','acs','hscs','efial','fusis','opt'):
            for seed in base['seeds']:
                row=dict(id=f'{group}_{name}_{seed}',group=group,algorithm=name,seed=seed,threshold_v=threshold,budget=100000)
                if name in profiles:row.update(action='new',profile=profiles[name],relative_output=f'runs/{group}/{name}/{seed}')
                else:
                    d=old/'runs'/group/name/str(seed);summary=load_json(d/'run_summary.json');config=load_json(d/'run_config.json')
                    if summary['estimate'] is None or summary['status'] not in ('complete','budget_exhausted') or config['threshold_v']!=threshold or config['seed']!=seed or config['budget']!=100000 or config['profile']!=base['profiles'][name] or config['model_sha']!=base['model_sha']:raise ValueError('Old task conditions differ: '+str(d))
                    native_files=['run_summary.json','run_config.json','curve.csv','checkpoints.json','query_index.json']
                    if name!='mc':native_files+=['contribution_index.json.gz']
                    raw_names=['queries.npz']+(['contributions.npz'] if name!='mc' else [])
                    raw={n:dict(bytes=(d/n).stat().st_size,sha256=None,verification_scope='retained original; not reread during aggregate-only reuse') for n in raw_names}
                    row.update(action='reuse',directory=str(d),raw_evidence=raw,reuse_scope='frozen per-seed summary and convergence; no raw-draw recalculation',contribution_policy='unit target-MC indicators from queries' if name=='mc' else 'saved IS densities and query mapping',files={n:file_sha(d/n) for n in native_files})
                tasks.append(row)
    hashes={str(f.relative_to(R)):file_sha(f) for folder in ('yield_estimation','research/surrogate','research/learning_estimators') for f in (R/folder).rglob('*.py')}
    import torch,sklearn,scipy,numpy,importlib.metadata
    plan=dict(schema_version=1,source=subprocess.check_output(['git','rev-parse','HEAD'],cwd=R,text=True).strip(),source_modified=bool(subprocess.check_output(['git','status','--porcelain','--untracked-files=no'],cwd=R,text=True).strip()),working_tree_status=subprocess.check_output(['git','status','--porcelain'],cwd=R,text=True).splitlines(),source_modified_scope='tracked changes; editor .vscode is not executed or archived',core_hashes=hashes,model_sha=base['model_sha'],references=load_json(old/'references.json'),reference_sha=file_sha(old/'references.json'),tasks=tasks,new_tasks=180,reused_tasks=300,max_new_queries=18000000,excluded=[dict(algorithm='bibd',planned_slots=60,status='not_applicable',reason='original BI-BD needs cross-corner joint observations/priors; fixed TT single-corner case has none; senior MC wrapper is not ported')],dependencies=dict(python=sys.version,numpy=numpy.__version__,scipy=scipy.__version__,sklearn=sklearn.__version__,torch=torch.__version__,nflows=importlib.metadata.version('nflows')),resources=dict(concurrency=1,task_timeout_seconds=28800,task_kill_grace_seconds=30,total_timeout_seconds=2160000,experiment_kill_grace_seconds=60,min_start_free_bytes=20*1024**3,min_running_free_bytes=10*1024**3,max_output_bytes=12*1024**3),configuration_note='FUSIS formal batch 1000 instead of source default 100: 60 rather than 600 refits; intentional update-frequency setting, requires batch resource approval. Other new defaults retained.',prediction_scope='fixed v3 response function; no Xyce; internal learned-model predictions do not consume oracle budget')
    output.mkdir(parents=True);write_json(output/'plan.json',plan);write_json(output/'task_status.json',[dict(id=t['id'],state='reuse_frozen' if t['action']=='reuse' else 'not_started') for t in tasks]);return plan

def verify(output,check_reuse=True):
    plan=load_json(output/'plan.json');verify_files(R,plan['core_hashes'])
    if plan['source_modified']:raise ValueError('Draft plan used modified source; freeze again from a clean commit')
    import torch,sklearn,scipy,numpy,importlib.metadata
    deps=dict(python=sys.version,numpy=numpy.__version__,scipy=scipy.__version__,sklearn=sklearn.__version__,torch=torch.__version__,nflows=importlib.metadata.version('nflows'))
    if deps!=plan['dependencies']:raise ValueError('Frozen Python/dependency identity changed')
    if file_sha(T.BASE/'fixed_model.joblib')!=plan['model_sha']:raise ValueError('Response model identity changed')
    if check_reuse:
        for t in plan['tasks']:
            if t['action']=='reuse':verify_files(Path(t['directory']),t['files'])
    return plan

def worker(output,identifier):
    plan=verify(output,check_reuse=False);task=next(t for t in plan['tasks'] if t['id']==identifier and t['action']=='new')
    import joblib
    import torch
    from threadpoolctl import threadpool_limits,threadpool_info
    threads=int(plan['resources'].get('threads_per_worker',1));torch.set_num_threads(threads);torch.set_num_interop_threads(threads)
    with threadpool_limits(limits=threads):
        result=E.one(joblib.load(T.BASE/'fixed_model.joblib'),task['profile'],task['seed'],task['threshold_v'],output/task['relative_output'],task['budget'])
        result['execution_threads']=dict(requested=threads,torch=torch.get_num_threads(),interop=torch.get_num_interop_threads(),native=[dict(api=x['internal_api'],threads=x['num_threads']) for x in threadpool_info()])
    result['worker_peak_rss_KiB']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result['source_revision']=plan['source'];result['backend']='fixed_v3_prediction';result['model_sha']=plan['model_sha']
    write_json(output/task['relative_output']/'run_summary.json',result)

def _run(output,approval):
    if approval!=file_sha(output/'plan.json'):raise ValueError('Approval hash does not identify this frozen plan')
    plan=verify(output);limits=plan['resources']
    if shutil.disk_usage(output).free<limits['min_start_free_bytes']:raise ValueError('Start disk reserve not met')
    state=load_json(output/'task_status.json')
    for item in state:
        if item['state'].startswith('not_started_after_') or item['state']=='not_started_resource_limit':item['state']='not_started'
        elif item['state']=='running':item['state']='interrupted_previous_controller'
    write_json(output/'task_status.json',state)
    byid={t['id']:t for t in state}
    clock_file=output/'execution_clock.json'
    if not clock_file.exists():
        write_json(clock_file,dict(started_epoch=time.time(),deadline_epoch=time.time()+limits['total_timeout_seconds'],scope='one wall-clock deadline across controller resumes; paused time counts'))
    clock=load_json(clock_file)
    deadline=time.monotonic()+max(0.,clock['deadline_epoch']-time.time());interrupted=False
    for task in plan['tasks']:
        if task['action']!='new':continue
        entry=byid[task['id']]
        if entry['state']!='not_started':continue
        d=output/task['relative_output']
        if d.exists():raise RuntimeError('Partial task retained; inspect before resuming: '+str(d))
        if time.monotonic()>=deadline:entry['state']='not_started_after_suite_timeout';continue
        if shutil.disk_usage(output).free<limits['min_running_free_bytes'] or sum(f.stat().st_size for f in output.rglob('*') if f.is_file())>=limits['max_output_bytes']:
            entry['state']='not_started_resource_limit';continue
        entry['state']='running';write_json(output/'task_status.json',state);print('START',task['id'],flush=True)
        try:
            with (output/(task['id']+'.log')).open('w') as stream:
                code,status=run_limited([sys.executable,'-m','research.learning_estimators.benchmark','worker','--output',str(output),'--task',task['id']],stream,R,limits,deadline)
            summary=load_json(d/'run_summary.json') if (d/'run_summary.json').exists() else None
            entry.update(state=summary['status'] if status=='complete' and summary else status,exit_code=code,summary=task['relative_output']+'/run_summary.json' if summary else None)
        except KeyboardInterrupt:entry['state']='cancelled';interrupted=True
        finally:write_json(output/'task_status.json',state)
        print('END',task['id'],entry['state'],flush=True)
        if interrupted:break
    if interrupted:
        for item in state:
            if item['state']=='not_started':item['state']='not_started_after_cancel'
        write_json(output/'task_status.json',state)
    write_json(output/'task_status.json',state)
    print('STATUS',str(output/'task_status.json'),flush=True)

def run(output,approval):
    with forward_termination(True):
        plan=load_json(output/'plan.json')
        if plan['resources'].get('concurrency',1)>1:
            from research.learning_estimators.process_pool import run
            return run(output,approval,verify,R)
        return _run(output,approval)

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=('prepare','verify','run','worker'));p.add_argument('--output',type=Path,required=True);p.add_argument('--reuse',type=Path,default=E.O);p.add_argument('--approval-sha');p.add_argument('--task');a=p.parse_args();out=a.output.resolve()
    if a.action=='prepare':plan=prepare(out,a.reuse);print('DRAFT' if plan['source_modified'] else 'FROZEN','180 new, 300 reused, 60 BI-BD inapplicable; plan SHA256',file_sha(out/'plan.json'))
    elif a.action=='verify':verify(out);print('SOURCE_MODEL_DEPENDENCIES_AND_REUSE_OK')
    elif a.action=='worker':worker(out,a.task)
    else:run(out,a.approval_sha)
if __name__=='__main__':main()
