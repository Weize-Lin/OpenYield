"""Build a portable frozen collection bundle from a clean committed source tree."""
import argparse,hashlib,json,subprocess,sys,zipfile
from pathlib import Path
from .common import file_sha,load_json,write_json

def build(plan,output):
    root=Path(__file__).resolve().parents[3];plan=Path(plan).resolve();output=Path(output).resolve()
    git=lambda *args:subprocess.check_output(['git',*args],cwd=root)
    if git('status','--porcelain','--untracked-files=no').strip():raise ValueError('Commit tracked changes before freezing executable source')
    commit=git('rev-parse','HEAD').decode().strip()
    files=[p.decode() for p in git('ls-files','-z').split(b'\0') if p]
    manifest={rel:file_sha(root/rel) for rel in files}
    write_json(plan/'source.lock.json',dict(commit=commit,files=manifest,source_kind='verified committed archive, not a live dirty checkout'))
    names=['data_plan.json','circuit.json','resources.json','source.lock.json','acceptance_policy.json','algorithm_queries.json']
    write_json(plan/'approval.json',dict(files={name:file_sha(plan/name) for name in names},collection_authorized=False,
        note='This file binds prepared materials, not resource authorization. Start also requires explicitly approved server preflight SHA.'))
    output.mkdir(parents=True,exist_ok=True);target=output/'mc_database.pyz'
    with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        z.writestr('__main__.py',(root/'yield_estimation/evaluation/surrogate/bundle_main.py').read_bytes())
        for rel in files:z.write(root/rel,'source/'+rel)
        for path in plan.iterdir():
            if path.is_file():z.write(path,'plan/'+path.name)
    sha=file_sha(target);write_json(output/'operator.json',dict(bundle_sha256=sha,source_commit=commit,
        approval_manifest_sha256=file_sha(plan/'approval.json'),new_rows=load_json(plan/'data_plan.json')['new_rows']))
    import shutil
    shutil.copy2(root/'yield_estimation/evaluation/surrogate/MC建库操作.ps1',output/'MC建库操作.ps1')
    print(json.dumps(dict(bundle=str(target),bytes=target.stat().st_size,sha256=sha,source_commit=commit,new_solver_calls=0)))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--plan',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();build(a.plan,a.output)
