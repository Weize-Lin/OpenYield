"""Interactive zipapp: package only frozen saved evidence; never run a solver."""
from pathlib import Path
import argparse,hashlib,io,json,os,shutil,socket,subprocess,sys,tarfile,time,traceback,zipfile

def pack(plan,directory):
    root=Path(plan['project']).resolve();expected=plan.get('expected_host','memlab-gpu')
    if socket.gethostname().split('.')[0].lower()!=expected.lower():raise RuntimeError('Unexpected host: '+socket.gethostname())
    files=plan['files'];total=sum(x['bytes'] for x in files.values());free=shutil.disk_usage(root).free
    print('SERVER HOST:',socket.gethostname(),'FREE BYTES:',free,'SOURCE BYTES:',total,flush=True)
    if free<total+64*1024**2:raise RuntimeError('Insufficient current server space for transfer cache')
    directory.mkdir(exist_ok=False);partial=directory/'hold_missing.tar.gz.partial';target=directory/'hold_missing.tar.gz';started=time.monotonic();done=0;last=0.
    with tarfile.open(partial,'w:gz',compresslevel=6) as archive:
        for number,(name,spec) in enumerate(sorted(files.items()),1):
            p=root/name
            if p.is_symlink() or root not in p.resolve().parents or not p.is_file():raise RuntimeError('Missing/unsafe source '+name)
            before=p.stat()
            if before.st_size!=spec['bytes'] or before.st_mtime_ns!=spec['mtime_ns']:raise RuntimeError('Frozen source metadata changed: '+name)
            h=hashlib.sha256()
            with p.open('rb') as stream:
                for b in iter(lambda:stream.read(1024**2),b''):h.update(b)
            if h.hexdigest()!=spec['sha256']:raise RuntimeError('Historical source SHA mismatch: '+name)
            archive.add(p,arcname=name,recursive=False)
            if p.stat().st_size!=before.st_size or p.stat().st_mtime_ns!=before.st_mtime_ns:raise RuntimeError('Source changed during packaging: '+name)
            done+=spec['bytes'];now=time.monotonic()
            if number==1 or number==len(files) or now-last>=2:
                print(f'SERVER PACK: {number}/{len(files)} files; source bytes {done}/{total} ({100*done/total:.1f}%); elapsed {now-started:.1f}s',flush=True);last=now
        data=(json.dumps(plan,sort_keys=True)+'\n').encode();item=tarfile.TarInfo('_review/missing_plan.json');item.size=len(data);archive.addfile(item,io.BytesIO(data))
    partial.rename(target);h=hashlib.sha256();print('SERVER: hashing completed archive...',flush=True)
    with target.open('rb') as stream:
        for b in iter(lambda:stream.read(1024**2),b''):h.update(b)
    receipt=dict(files=len(files),source_bytes=total,archive_bytes=target.stat().st_size,archive_sha256=h.hexdigest(),pack_seconds=time.monotonic()-started,new_solver_calls=0)
    (directory/'hold_missing.sha256').write_text(h.hexdigest()+'  hold_missing.tar.gz\n')
    (directory/'pack_receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print('SERVER PACK COMPLETE:',json.dumps(receipt),flush=True);return receipt

def read_plan(app):
    with zipfile.ZipFile(app) as z:return json.loads(z.read('plan.json'))


def save_job(app,data):
    path=app.with_suffix('.job.json');temp=path.with_name(path.name+'.'+str(os.getpid())+'.tmp')
    temp.write_text(json.dumps(data,indent=2)+'\n');temp.replace(path)


def process_running(app,pid=None,worker_only=False):
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        if pid is not None and int(path.parent.name)!=pid:continue
        try:args=path.read_bytes().split(b'\0')
        except (OSError,PermissionError):continue
        if len(args)>1 and args[1].decode(errors='replace')==str(app) and (not worker_only or b'--worker' in args):return True
    return False


def worker(app):
    pid=os.getpid();save_job(app,dict(state='running',pid=pid))
    try:
        receipt=pack(read_plan(app),app.with_suffix('.files'))
        save_job(app,dict(state='complete',pid=pid,receipt=receipt))
    except Exception as exc:
        save_job(app,dict(state='failed',pid=pid,error=type(exc).__name__+': '+str(exc)))
        traceback.print_exc();raise


def ensure_and_watch(app,previous=None):
    directory=app.with_suffix('.files');job_file=app.with_suffix('.job.json');log_file=app.with_suffix('.pack.log')
    if job_file.is_file():
        state=json.loads(job_file.read_text())
        if state['state']=='complete':print('REUSING COMPLETED SERVER PACKAGE:',directory,flush=True);return
        if state['state']=='failed':raise RuntimeError('Previous packaging failed; original log kept: '+state.get('error','unknown'))
        if not process_running(app,state.get('pid'),worker_only=True):
            state['state']='interrupted';save_job(app,state)
            if directory.exists():
                saved=directory.with_name(directory.name+'.interrupted_'+str(time.time_ns()));directory.rename(saved)
                print('Interrupted cache retained:',saved,flush=True)
            job_file=None
    if not app.with_suffix('.job.json').is_file() or job_file is None:
        if previous and previous.is_file():
            if read_plan(previous)!=read_plan(app):raise RuntimeError('Previous request plan differs; no cache reused')
            old=previous.with_suffix('.files')
            while process_running(previous):
                size=(old/'hold_missing.tar.gz.partial').stat().st_size if (old/'hold_missing.tar.gz.partial').is_file() else 0
                print('Previous pack is still running; keeping it. Compressed bytes so far:',size,flush=True);time.sleep(3)
            if all((old/n).is_file() for n in ['hold_missing.tar.gz','hold_missing.sha256','pack_receipt.json']):
                directory.mkdir(exist_ok=False)
                for name in ['hold_missing.tar.gz','hold_missing.sha256','pack_receipt.json']:os.link(old/name,directory/name)
                save_job(app,dict(state='complete',reused_from=str(old)));print('REUSING PREVIOUS COMPLETE PACKAGE:',old,flush=True);return
            if old.exists():print('Previous incomplete cache kept:',old,'; starting one new pack, not a simulation.',flush=True)
        save_job(app,dict(state='starting',pid=None))
        with log_file.open('ab') as log:
            proc=subprocess.Popen([sys.executable,str(app),'--worker'],stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,start_new_session=True,close_fds=True)
        print('DETACHED PACK WORKER:',proc.pid,'; network disconnect will not stop it.',flush=True)
    offset=0;last=time.monotonic()
    while True:
        if log_file.is_file():
            with log_file.open() as f:
                f.seek(offset);text=f.read();offset=f.tell()
            if text:print(text,end='',flush=True);last=time.monotonic()
        state=json.loads(app.with_suffix('.job.json').read_text())
        if state['state']=='complete':
            if log_file.is_file():
                with log_file.open() as f:f.seek(offset);print(f.read(),end='',flush=True)
            print('SERVER PACKAGE READY:',directory,flush=True);return
        if state['state']=='failed':raise RuntimeError(state['error'])
        if not process_running(app,state.get('pid'),worker_only=True):
            latest=json.loads(app.with_suffix('.job.json').read_text())
            if latest['state'] in ('complete','failed'):continue
            state['state']='interrupted';save_job(app,state)
            raise RuntimeError('Pack worker stopped; cache/log kept. Resume explicitly to restart packaging.')
        if time.monotonic()-last>=5:print('PACK WORKER ACTIVE:',state.get('pid'),flush=True);last=time.monotonic()
        time.sleep(.25)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--worker',action='store_true');parser.add_argument('--ensure',action='store_true');parser.add_argument('--previous-app',type=Path);a=parser.parse_args();app=Path(sys.argv[0]).resolve()
    if a.worker:worker(app)
    elif a.ensure:ensure_and_watch(app,a.previous_app)
    else:parser.error('Use --ensure to start/rejoin the detached packaging job')
