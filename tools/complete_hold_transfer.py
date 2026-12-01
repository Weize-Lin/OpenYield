"""Verify/install frozen missing evidence, then run the full existing batch entry."""
from pathlib import Path,PurePosixPath
import argparse,collections,csv,hashlib,json,os,re,shutil,subprocess,sys,tarfile,time

def digest(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1024**2),b''):h.update(b)
    return h.hexdigest()

def install_archive(archive,plan,destination):
    files=plan['files'];seen=set();started=time.monotonic();last=0.;plan_seen=False
    print('LOCAL: verifying all archive members before installing...',flush=True)
    with tarfile.open(archive,'r|gz') as t:
        for m in t:
            name=PurePosixPath(m.name)
            if name.is_absolute() or '..' in name.parts or not m.isfile():raise ValueError('Unsafe archive member '+m.name)
            if m.name=='_review/missing_plan.json':
                if plan_seen or json.load(t.extractfile(m))!=plan:raise ValueError('Returned frozen plan differs')
                plan_seen=True;continue
            if m.name not in files or m.name in seen:raise ValueError('Unexpected/duplicate member '+m.name)
            h=hashlib.sha256()
            with t.extractfile(m) as f:
                for b in iter(lambda:f.read(1024**2),b''):h.update(b)
            if h.hexdigest()!=files[m.name]['sha256']:raise ValueError('Transferred SHA mismatch '+m.name)
            seen.add(m.name);now=time.monotonic()
            if len(seen)==1 or now-last>=2:print(f'LOCAL VERIFY: {len(seen)}/{len(files)} files; elapsed {now-started:.1f}s',flush=True);last=now
    if seen!=set(files) or not plan_seen:raise ValueError('Missing evidence or frozen plan in archive')
    for name,spec in files.items():
        target=destination/name
        if target.exists() and (not target.is_file() or target.is_symlink() or digest(target)!=spec['sha256']):raise ValueError('Existing evidence differs; refusing overwrite: '+str(target))
    print('LOCAL: all file hashes match; installing only absent evidence...',flush=True);installed=skipped=0;last=0.
    with tarfile.open(archive,'r|gz') as t:
        for m in t:
            if m.name not in files:continue
            target=destination/m.name
            if target.exists():skipped+=1;continue
            target.parent.mkdir(parents=True,exist_ok=True);h=hashlib.sha256()
            with t.extractfile(m) as f,target.open('xb') as output:
                for b in iter(lambda:f.read(1024**2),b''):h.update(b);output.write(b)
            if h.hexdigest()!=files[m.name]['sha256']:raise ValueError('Installed SHA mismatch '+m.name)
            stamp=files[m.name]['mtime_ns'];os.utime(target,ns=(stamp,stamp));installed+=1;now=time.monotonic()
            if installed==1 or now-last>=2:print(f'LOCAL INSTALL: {installed} added, {skipped} already identical; elapsed {now-started:.1f}s',flush=True);last=now
    print(f'LOCAL FILE VERIFICATION COMPLETE: {len(seen)} verified; {installed} installed; {skipped} unchanged',flush=True)
    return dict(verified=len(seen),installed=installed,already_identical=skipped,seconds=time.monotonic()-started)

def preflight(config):
    repo=Path(config['repo_wsl']);plan=json.loads(Path(config['plan_wsl']).read_text());runs=json.loads(Path(config['runs_wsl']).read_text())
    if len(runs)!=51 or len(plan['files'])!=25848:raise ValueError('Frozen run/file counts changed')
    for name,h in config['tool_hashes'].items():
        if digest(repo/name)!=h:raise ValueError('Workflow source changed: '+name)
    print('PREFLIGHT OK: 51 runs; 22800 original records; 25848 frozen missing files; no solver/GPU.',flush=True)
    return repo,plan

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',type=Path,required=True);p.add_argument('--preflight',action='store_true');p.add_argument('--archive',type=Path);p.add_argument('--expected-sha');p.add_argument('--output-dir',type=Path);p.add_argument('--export-dir',type=Path);p.add_argument('--resume-records',type=Path);p.add_argument('--resume-config',type=Path);a=p.parse_args()
    config=json.loads(a.config.read_text());repo,plan=preflight(config)
    if a.preflight:return
    if not a.archive or not a.output_dir or not a.expected_sha:raise ValueError('Archive, SHA and output directory required')
    start=time.monotonic();print('LOCAL: checking archive SHA-256...',flush=True)
    if digest(a.archive)!=a.expected_sha:raise ValueError('Archive SHA-256 differs')
    a.output_dir.mkdir(parents=True,exist_ok=False);receipt=install_archive(a.archive,plan,Path(config['materials_wsl']))
    (a.output_dir/'transfer_install.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print('Starting FULL 22800-record curve audit; there is no small-sample stop.',flush=True)
    cmd=[sys.executable,'-B',str(repo/'tools/audit_saved_hold.py'),'--material-root',config['materials_wsl'],'--runs-json',config['runs_wsl'],'--output-dir',str(a.output_dir/'audit'),'--previous23',config['previous23_wsl']]
    if a.resume_records:
        if not a.resume_config:raise ValueError('Resume needs original dependency config')
        cmd+=['--resume-records',str(a.resume_records),'--resume-config',str(a.resume_config)]
    env=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1');print('AUDIT COMMAND:',json.dumps(cmd),flush=True)
    with (a.output_dir/'full_audit_console.log').open('w') as log:
        process=subprocess.Popen(cmd,cwd=repo,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1)
        for line in process.stdout:print(line,end='',flush=True);log.write(line);log.flush()
        code=process.wait()
    if code:raise RuntimeError('Full audit failed; partial records retained, exit='+str(code))
    summary=json.loads((a.output_dir/'audit/summary.json').read_text())
    if summary['counts']['records']!=22800:raise ValueError('Incomplete full run: expected 22800 records')
    summary['transfer_install']=receipt;
    summary['resume_previous_jsonl']=str(a.resume_records) if a.resume_records else None
    summary['resume_previous_config']=str(a.resume_config) if a.resume_config else None
    previous_elapsed=None
    if a.resume_records:
        prior_log=a.resume_records.parent.parent/'full_audit_console.log'
        if prior_log.is_file():
            for line in prior_log.open():
                m=re.search(r'AUDIT_PROGRESS.*elapsed=([0-9.]+)s',line)
                if m:previous_elapsed=float(m[1])
    summary['resume_previous_elapsed_seconds']=previous_elapsed
    summary['resume_previous_records_sha256']=digest(a.resume_records) if a.resume_records else None
    summary['total_transfer_install_audit_seconds']=time.monotonic()-start
    (a.output_dir/'completion.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    text='# Hold材料补齐后的全量离线核验\n\n'+json.dumps(summary['counts'],ensure_ascii=False,indent=2)+'\n\n'
    text+='安装和核验耗时：'+str(summary['total_transfer_install_audit_seconds'])+'秒；不含前面的网络传输。\n\n'
    columns=['总数','已核验数','支持原判断','存在冲突','定义不同','缺材料未核验','材料齐全但边界无法确定','其他证据不足','程序错误']
    text+='|算法|'+'|'.join(columns)+'|\n|---|'+'|'.join(['---:']*len(columns))+'|\n'
    for method in sorted({x['algorithm'] for x in summary['grouped']}):
        items=[x for x in summary['grouped'] if x['algorithm']==method]
        text+='|'+method+'|'+'|'.join(str(sum(x[k] for x in items)) for k in columns)+'|\n'
    filters={'conflicts_and_errors.csv':lambda r:r['comparison'] in ('存在冲突','程序错误','定义不同'),
             'missing_material_records.csv':lambda r:r['verification_status']=='缺材料未核验',
             'boundary_unresolved_records.csv':lambda r:r['verification_status']=='材料齐全但边界无法确定'}
    with (a.output_dir/'audit/samples.csv').open(newline='') as stream:
        reader=csv.DictReader(stream);opened=[];writers={}
        try:
            for name in filters:
                f=(a.output_dir/name).open('w',newline='');opened.append(f);writers[name]=csv.DictWriter(f,fieldnames=reader.fieldnames);writers[name].writeheader()
            for row in reader:
                for name,predicate in filters.items():
                    if predicate(row):writers[name].writerow(row)
        finally:
            for f in opened:f.close()
    text+='\n算法/原标签/阶段完整统计见audit/grouped_counts.csv；具体冲突、定义差异、程序错误见conflicts_and_errors.csv，缺材料和边界记录分别保存。新仿真0，原标签/门限不变。\n'
    (a.output_dir/'REPORT.md').write_text(text)
    if a.export_dir:
        a.export_dir.mkdir(exist_ok=False)
        for name in ['REPORT.md','completion.json','transfer_install.json','conflicts_and_errors.csv','missing_material_records.csv','boundary_unresolved_records.csv']:
            shutil.copy2(a.output_dir/name,a.export_dir/name)
        for name in ['samples.csv','grouped_counts.csv','summary.json']:
            shutil.copy2(a.output_dir/'audit'/name,a.export_dir/name)
        print('WINDOWS_RESULT_COPY:',a.export_dir,flush=True)
    print('FULL AUDIT COMPLETE:',json.dumps(summary['counts'],ensure_ascii=False),flush=True);print('RESULT_DIRECTORY:',a.output_dir,flush=True)

if __name__=='__main__':main()
