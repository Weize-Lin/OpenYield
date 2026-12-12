"""Bounded, resumable real MC acquisition. Only the explicit 'run' action calls Xyce."""
import argparse,contextlib,csv,json,os,signal,subprocess,sys,time,tarfile
from pathlib import Path
import numpy as np
from .common import file_sha,input_sha,load_json,write_json,verify_files

GIB=1024**3

def allocated(root):
    return sum(p.stat().st_blocks*512 for p in Path(root).rglob('*') if p.is_file() and not p.is_symlink())

def preflight(plan_dir,source_root,solver):
    plan_dir=Path(plan_dir);source_root=Path(source_root);solver=Path(solver)
    plan=load_json(plan_dir/'data_plan.json');resources=load_json(plan_dir/'resources.json')
    lock=load_json(plan_dir/'source.lock.json')
    verify_files(plan_dir,plan['files']);verify_files(source_root,lock['files'])
    if file_sha(solver)!=resources['solver_sha256']:raise ValueError('Solver identity changed')
    model=source_root/'tran_models/models_TT.spice'
    if file_sha(model)!=resources['model_sha256']:raise ValueError('Model identity changed')
    import scipy
    versions=dict(python=sys.version.split()[0],numpy=np.__version__,scipy=scipy.__version__)
    if versions!=resources['dependencies']:raise ValueError('Frozen Python dependencies changed: '+str(versions))
    disk=os.statvfs(plan_dir)
    free=disk.f_bavail*disk.f_frsize
    if free<resources['min_start_free_bytes']:raise RuntimeError('Insufficient start disk reserve')
    return dict(state='preflight_passed',source_commit=lock['commit'],source_manifest_sha256=file_sha(plan_dir/'source.lock.json'),
                plan_sha256=file_sha(plan_dir/'data_plan.json'),resources_sha256=file_sha(plan_dir/'resources.json'),
                solver_sha256=file_sha(solver),model_sha256=file_sha(model),dependencies=versions,
                free_bytes=free,checked_unix=time.time(),affinity_cpus=len(os.sched_getaffinity(0)),
                requested_workers=1,solver_version_query=False)


def archive_batch(folder):
    """Keep raw staging AND verified compressed copy; never delete evidence automatically."""
    raw=folder/'raw'
    files={str(p.relative_to(raw)):file_sha(p) for p in raw.rglob('*') if p.is_file()}
    if any(p.is_symlink() for p in raw.rglob('*')):raise ValueError('Unexpected symbolic link in batch')
    target=folder/'raw.tar.gz';temporary=folder/'raw.tar.gz.partial'
    with tarfile.open(temporary,'w:gz',compresslevel=1) as a:
        for rel in files:a.add(raw/rel,arcname=rel,recursive=False)
    import hashlib
    with tarfile.open(temporary,'r:gz') as a:
        actual={m.name:hashlib.sha256(a.extractfile(m).read()).hexdigest() for m in a if m.isfile()}
    if actual!=files:raise RuntimeError('Batch archive content verification failed')
    temporary.replace(target)
    write_json(folder/'archive_manifest.json',dict(files=files,archive_sha256=file_sha(target),raw_staging_retained=True))


def worker(plan_dir,output,index):
    from yield_estimation.evaluation.common import build_evaluation_case,evaluation_circuit_options,RecordedAccessTestbench
    plan=load_json(plan_dir/'data_plan.json');batch=plan['batches'][index]
    x=np.load(plan_dir/'new_inputs.npy',mmap_mode='r')[batch['first']:batch['first']+batch['count']]
    folder=output/'batches'/f'{index:05d}';raw=folder/'raw';raw.mkdir()
    config=load_json(plan_dir/'circuit.json');config.update(seed=plan['seed'],budget=len(x),batch_size=len(x))
    lock=load_json(plan_dir/'source.lock.json');resources=load_json(plan_dir/'resources.json')
    summary={};state='measured';error=None;values=None
    (raw/'samples.csv').write_text('sample,batch,xyce_run,hold_snm_v,outcome\n')
    write_json(raw/'run_config.json',config)
    try:
        options=evaluation_circuit_options(config)
        means,target,bench=build_evaluation_case(config,options,raw,summary)
        if not np.array_equal(means,np.asarray(plan['means'])):raise ValueError('Model nominal input order differs')
        bench.enable_waveform=False  # Raw .prn remains; disable only optional automatic PNG.
        recorder=RecordedAccessTestbench(bench,raw,config)
        result=recorder.run_mc_simulation(operation='hold_snm',target_row=0,target_col=0,mc_runs=len(x),vars=x)
        values=np.asarray(result[0]).ravel()
        if recorder.evidence_recording_errors:raise RuntimeError('Required batch evidence could not be saved')
        from .inventory_mc import table
        input_table=raw/'batch_0000/mc_hold_snm_table.data'
        _,actual=table(input_table.read_bytes())
        if not np.array_equal(actual,x):raise ValueError('Actual solver input table differs from frozen parameters')
        evidence=list(raw.rglob('*.solver_attempts.json'))
        attempts=[a for p in evidence for c in load_json(p).get('calls',[]) for a in c.get('attempts',[])]
        if not attempts or attempts[-1].get('native_exit_code')!=0 or attempts[-1].get('effective_exit_code')!=0:
            raise RuntimeError('Required successful solver attempt record is unavailable; preserve measurement separately')
    except BaseException as exc:
        state='measurement_error';error=f'{type(exc).__name__}: {exc}'
    finally:
        with (raw/'samples.csv').open() as f:labels=list(csv.DictReader(f))
        label_by_index={int(r['xyce_run']):r for r in labels}
        attempts=[];observed_solver=None
        for p in raw.rglob('*.solver_attempts.json'):
            for c in load_json(p).get('calls',[]):
                attempts.extend(c.get('attempts',[]));observed_solver=c.get('executable_sha256')
        last=attempts[-1] if attempts else {}
        rows=[]
        for j,v in enumerate(x):
            label=label_by_index.get(j,{})
            rows.append(dict(id=f"new-{batch['first']+j+1:06d}",input_sha256=input_sha(v),
                snm_v=float(values[j]) if values is not None and state=='measured' else None,
                original_measurement_v=float(label['hold_snm_v']) if label.get('hold_snm_v') else None,
                original_label=label.get('outcome'),original_label_source='raw/samples.csv',
                source_commit=lock['commit'],source_manifest_sha256=file_sha(plan_dir/'source.lock.json'),
                config_sha256=file_sha(plan_dir/'circuit.json'),model_sha256=summary.get('model_sha256'),
                solver_sha256=observed_solver,threshold_mv=config['threshold_mv'],
                state=state,error=error,solver_native_exit_code=last.get('native_exit_code'),
                solver_completed_rows=None,numerical_attempts=len(attempts) if attempts else None,batch_index=index,xyce_run=j,
                raw_input='raw/batch_0000/mc_hold_snm_table.data',
                raw_curve='raw/batch_0000/mc_hold_snm_1x1_rc1_tb.sp.prn',
                raw_measurement='raw/batch_0000/mc_hold_snm_1x1_rc1_tb.sp.data.csv',
                requirement_source='raw/run_config.json#threshold_mv'))
        write_json(raw/'run_summary.json',dict(summary,status=state,error=error,submitted=len(x),
            solver_processes=len(attempts) if attempts else None,parameter_attempts=len(x)*len(attempts) if attempts else None))
        with (folder/'rows.jsonl').open('w',encoding='utf8') as f:
            for r in rows:f.write(json.dumps(r)+'\n')
        archive_batch(folder)
        write_json(folder/'result.json',dict(state=state,error=error,submitted=len(x),
            returned=len(x) if values is not None and state=='measured' else 0,solver_processes=len(attempts) if attempts else None,
            parameter_attempts=len(x)*len(attempts) if attempts else None,rows_sha256=file_sha(folder/'rows.jsonl')))
    return 0 if state=='measured' else 1


def run(plan_dir,output,solver,approval_sha):
    import fcntl
    plan_dir=Path(plan_dir).resolve();output=Path(output).resolve()
    source=Path(__file__).resolve().parents[3];resource=load_json(plan_dir/'resources.json')
    # The approved fingerprint binds inputs, source, config, dependency versions and limits.
    approval=load_json(plan_dir/'approval.json')
    if file_sha(plan_dir/'approval.json')!=approval_sha:raise ValueError('Approval hash differs')
    for rel,digest in approval['files'].items():
        if file_sha(plan_dir/rel)!=digest:raise ValueError('Approved material changed: '+rel)
    identity=preflight(plan_dir,source,solver)
    output.mkdir(parents=True,exist_ok=True);(output/'batches').mkdir(exist_ok=True)
    with (output/'controller.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        state_path=output/'state.json'
        old=load_json(state_path) if state_path.exists() else {}
        if old and old['approval_sha256']!=approval_sha:raise ValueError('Resume approval differs')
        used_seconds=old.get('charged_runtime_seconds',0.)+old.get('reserved_inflight_seconds',0.)
        remaining=resource['total_seconds']-used_seconds
        deadline=time.monotonic()+remaining;started=time.monotonic();stop=[False]
        def terminate(signum,frame):stop[0]=True
        signal.signal(signal.SIGTERM,terminate);signal.signal(signal.SIGINT,terminate)
        state=dict(old,approval_sha256=approval_sha,identity=identity,state='running',pid=os.getpid(),batches=old.get('batches',{}))
        write_json(output/'execution_identity.json',identity)
        plan=load_json(plan_dir/'data_plan.json')
        env=dict(os.environ,PATH=str(Path(solver).parent)+os.pathsep+os.environ.get('PATH',''),
                 CUDA_VISIBLE_DEVICES='',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1',MPLBACKEND='Agg')
        for b in plan['batches']:
            key=str(b['id']);folder=output/'batches'/f"{b['id']:05d}"
            previous=state['batches'].get(key)
            if previous:
                # Never regenerate or repeat a started batch, even if its previous parent crashed.
                if previous['state']=='running':previous['state']='interrupted_requires_review'
                continue
            if stop[0] or time.monotonic()>=deadline:
                state['state']='paused' if stop[0] else 'time_limit';break
            if os.statvfs(output).f_bavail*os.statvfs(output).f_frsize<resource['min_running_free_bytes']:
                state['state']='disk_reserve_stop';break
            if allocated(output)>resource['max_output_allocated_bytes']:
                state['state']='output_limit';break
            folder.mkdir(exist_ok=False)
            state['batches'][key]=dict(state='running',first=b['first'],count=b['count'])
            limit=min(resource['batch_seconds'],deadline-time.monotonic())
            state['charged_runtime_seconds']=used_seconds+time.monotonic()-started
            state['reserved_inflight_seconds']=limit+resource['batch_grace_seconds'];write_json(state_path,state)
            command=[sys.executable,'-m','yield_estimation.evaluation.surrogate.collect','worker',
                     '--plan',str(plan_dir),'--output',str(output),'--index',key]
            with (folder/'console.log').open('w') as log:
                child=subprocess.Popen(command,env=env,cwd=source,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
                end=time.monotonic()+limit;reason=None
                while child.poll() is None:
                    if stop[0]:reason='cancelled'
                    elif time.monotonic()>=end:reason='timeout'
                    elif os.statvfs(output).f_bavail*os.statvfs(output).f_frsize<resource['min_running_free_bytes']:reason='disk_reserve_stop'
                    if reason:
                        os.killpg(child.pid,signal.SIGTERM)
                        try:child.wait(timeout=min(resource['batch_grace_seconds'],resource['total_grace_seconds']))
                        except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
                        break
                    time.sleep(1)
            result_path=folder/'result.json'
            if result_path.exists():result=load_json(result_path)
            else:
                result=dict(state=reason or 'worker_error',error='Worker did not finish evidence assembly',submitted=b['count'],returned=0,
                            solver_processes=None,parameter_attempts=None)
                # Do not replace partial measured records; preserve raw and attempt evidence.
                if not (folder/'rows.jsonl').exists():
                    values=np.load(plan_dir/'new_inputs.npy',mmap_mode='r')[b['first']:b['first']+b['count']]
                    with (folder/'rows.jsonl').open('w') as f:
                        for j,x in enumerate(values):f.write(json.dumps(dict(id=f"new-{b['first']+j+1:06d}",input_sha256=input_sha(x),snm_v=None,state=result['state']))+'\n')
                write_json(result_path,result)
            state['batches'][key]=dict(result,first=b['first'],count=b['count'])
            state['reserved_inflight_seconds']=0.
            state['charged_runtime_seconds']=used_seconds+time.monotonic()-started;write_json(state_path,state)
            print(f"BATCH {b['id']+1}/{len(plan['batches'])} {result['state']}; charged_seconds={state['charged_runtime_seconds']:.1f}",flush=True)
            if reason in ('cancelled','disk_reserve_stop'):
                state['state']=reason;break
        else:state['state']='finished_with_all_planned_slots'
        state['charged_runtime_seconds']=used_seconds+time.monotonic()-started
        state['not_started_batches']=[b['id'] for b in plan['batches'] if str(b['id']) not in state['batches']]
        write_json(state_path,state)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['preflight','run','worker','status']);p.add_argument('--plan',type=Path,required=True)
    p.add_argument('--output',type=Path);p.add_argument('--solver',type=Path);p.add_argument('--index',type=int);p.add_argument('--approval-sha')
    a=p.parse_args()
    if a.action=='preflight':print(json.dumps(preflight(a.plan,Path(__file__).resolve().parents[3],a.solver),indent=2))
    elif a.action=='run':run(a.plan,a.output,a.solver,a.approval_sha)
    elif a.action=='worker':sys.exit(worker(a.plan,a.output,a.index))
    else:print(json.dumps(load_json(a.output/'state.json'),indent=2))
