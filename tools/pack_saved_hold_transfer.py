"""Interactive zipapp: package only frozen saved evidence; never run a solver."""
from pathlib import Path
import hashlib,io,json,os,shutil,socket,sys,tarfile,time,zipfile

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

if __name__=='__main__':
    with zipfile.ZipFile(sys.argv[0]) as z:plan=json.loads(z.read('plan.json'))
    pack(plan,Path(sys.argv[0]).with_suffix('.files'))
