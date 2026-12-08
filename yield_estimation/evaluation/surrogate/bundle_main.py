"""Self-contained operator: materialize frozen source, inspect/start/status/package."""
import argparse,hashlib,json,os,pathlib,subprocess,sys,tarfile,time,zipfile

def digest(p):
    h=hashlib.sha256()
    with pathlib.Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()

app=pathlib.Path(sys.argv[0]).resolve();identity=digest(app);work=app.with_suffix('.work')
p=argparse.ArgumentParser();p.add_argument('action',choices=['preflight','start','status','stop','package']);p.add_argument('--approval-sha');a=p.parse_args()
if a.action=='preflight':
    work.mkdir(exist_ok=True)
    with zipfile.ZipFile(app) as z:
        for item in z.infolist():
            if not item.filename.startswith(('source/','plan/')):continue
            target=(work/item.filename).resolve()
            if work.resolve() not in target.parents:raise ValueError('Invalid bundle member')
            if target.exists():
                if digest(target)!=hashlib.sha256(z.read(item)).hexdigest():raise ValueError('Existing frozen file differs')
            else:
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(z.read(item))
    sys.path.insert(0,str(work/'source'))
    from yield_estimation.evaluation.surrogate.collect import preflight
    plan=work/'plan';resource=json.loads((plan/'resources.json').read_text())
    result=preflight(plan,work/'source',pathlib.Path(sys.executable).parent/'Xyce')
    result.update(bundle_sha256=identity)
    (work/'preflight.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2));print('PREFLIGHT_SHA256',digest(work/'preflight.json'))
    print('No Xyce or collection started. Start needs approval.json hash AND this current preflight hash.')
elif a.action=='start':
    if not a.approval_sha or digest(work/'preflight.json')!=a.approval_sha:raise ValueError('Approved preflight hash differs')
    result=json.loads((work/'preflight.json').read_text())
    if result['bundle_sha256']!=identity:raise ValueError('Bundle changed after preflight')
    pidfile=work/'worker_pid.json'
    if pidfile.exists():
        previous=json.loads(pidfile.read_text());pid=previous['pid']
        if pathlib.Path(f'/proc/{pid}').exists():raise RuntimeError('Existing worker PID is live; do not repeat Start')
    plan=work/'plan';sha=digest(plan/'approval.json');output=work/'collection'
    command=[sys.executable,'-m','yield_estimation.evaluation.surrogate.collect','run','--plan',str(plan),
        '--output',str(output),'--solver',str(pathlib.Path(sys.executable).parent/'Xyce'),'--approval-sha',sha]
    env=dict(os.environ,PYTHONPATH=str(work/'source'),CUDA_VISIBLE_DEVICES='',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',MKL_NUM_THREADS='1')
    with (work/'controller.log').open('a') as log:
        child=subprocess.Popen(command,cwd=work/'source',env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
            start_new_session=True,preexec_fn=lambda:os.nice(10))
    pidfile.write_text(json.dumps(dict(pid=child.pid,bundle_sha256=identity,started_unix=time.time()))+'\n')
    print('DETACHED_WORKER_PID',child.pid,'LOG',work/'controller.log')
elif a.action=='status':
    f=work/'collection/state.json'
    if f.exists():
        state=json.loads(f.read_text());counts={}
        for b in state.get('batches',{}).values():counts[b['state']]=counts.get(b['state'],0)+1
        print(json.dumps(dict(state=state['state'],batches=counts,charged_runtime_seconds=state['charged_runtime_seconds'],
                              not_started=len(state.get('not_started_batches',[]))),indent=2))
    else:print('No collection state yet')
    f=work/'controller.log'
    if f.exists():print('\n'.join(f.read_text(errors='replace').splitlines()[-12:]))
elif a.action=='stop':
    pid=json.loads((work/'worker_pid.json').read_text())['pid'];proc=pathlib.Path(f'/proc/{pid}/cmdline')
    if not proc.exists():print('Worker is no longer live')
    elif str(work/'plan').encode() not in proc.read_bytes():raise ValueError('PID no longer belongs to this collection')
    else:os.kill(pid,15);print('Sent stop to this controller only; keep all output')
else:
    state=work/'collection/state.json'
    if state.exists() and json.loads(state.read_text()).get('state')=='running':raise RuntimeError('Do not package a live collection')
    target=work/'results.tar.gz';temporary=work/'results.tar.gz.partial'
    needed=sum(f.stat().st_size for f in (work/'collection').rglob('*') if f.is_file())
    free=os.statvfs(work).f_bavail*os.statvfs(work).f_frsize
    if free<needed*1.1+10*1024**3:raise RuntimeError('Not enough packaging space plus 10 GiB reserve; download per-batch archives instead')
    # Batch archives are compressed already. Do not duplicate their raw staging in downloads.
    # All uncompressed raw contents remain covered by per-batch verified archive manifests.
    with tarfile.open(temporary,'w:gz',compresslevel=1) as archive:
        for root in ('plan','collection'):
            for path in (work/root).rglob('*'):
                if not path.is_file():continue
                rel=path.relative_to(work)
                if 'raw' in rel.parts and root=='collection':
                    parent=path
                    while parent.name!='raw':parent=parent.parent
                    # A killed/partial batch may not have an archive. Include all
                    # its original files rather than losing interrupted evidence.
                    if (parent.parent/'raw.tar.gz').is_file() and (parent.parent/'archive_manifest.json').is_file():continue
                archive.add(path,arcname=str(rel),recursive=False)
        for name in ('controller.log','preflight.json','worker_pid.json'):
            if (work/name).is_file():archive.add(work/name,arcname=name,recursive=False)
    temporary.replace(target);h=digest(target);(work/'results.sha256').write_text(h+'  results.tar.gz\n')
    print('RESULT',target,'BYTES',target.stat().st_size,'SHA256',h)
