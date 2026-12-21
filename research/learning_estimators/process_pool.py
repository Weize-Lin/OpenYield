"""Bounded independent subprocess slots; parent alone owns suite state."""
import os,time,subprocess,shutil,csv
from pathlib import Path
from research.surrogate.common import load_json,write_json,file_sha
from yield_estimation.evaluation._process_limits import stop_group

def run(output,approval,verify,source):
    if approval!=file_sha(output/'plan.json'):raise ValueError('Frozen plan approval differs')
    plan=verify(output);limits=plan['resources'];slots=limits['concurrency']
    if slots not in (2,4):raise ValueError('Supported process slots are 2 or 4')
    if shutil.disk_usage(output).free<limits['min_start_free_bytes']:raise ValueError('Start disk reserve not met')
    state=load_json(output/'task_status.json');byid={x['id']:x for x in state}
    clock=output/'execution_clock.json'
    if not clock.exists():write_json(clock,dict(started_epoch=time.time(),deadline_epoch=time.time()+limits['total_timeout_seconds']))
    deadline=time.monotonic()+max(0,load_json(clock)['deadline_epoch']-time.time())
    for x in state:
        if x['state']=='running':x['state']='interrupted_previous_controller'
        elif x['state'].startswith('not_started_after_') or x['state']=='not_started_resource_limit':x['state']='not_started'
    pending=[t for t in plan['tasks'] if t['action']=='new' and byid[t['id']]['state']=='not_started']
    for t in pending:
        if (output/t['relative_output']).exists():raise RuntimeError('Partial output retained; inspect before resume: '+t['id'])
    active={};reason=None
    def save():
        temp=output/'task_status.json.tmp';write_json(temp,state);temp.replace(output/'task_status.json')
        temp=output/'task_results.csv.tmp'
        with temp.open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=['id','state','elapsed_seconds','estimate','query_cost','summary'],extrasaction='ignore');writer.writeheader();writer.writerows(state)
        temp.replace(output/'task_results.csv')
    def finish(key,status,code):
        p,stream,t,started,_=active.pop(key);stream.close();x=byid[key]
        summary_file=output/t['relative_output']/'run_summary.json'
        try:summary=load_json(summary_file) if summary_file.exists() else None
        except (ValueError,OSError) as error:
            summary=None;status='invalid_summary';x['detail']=str(error)
        final=summary.get('status','missing_summary') if status=='complete' and summary else ('missing_summary' if status=='complete' else status)
        x.update(estimate=summary.get('estimate') if summary else None,query_cost=summary.get('total_queries') if summary else None,state=final,exit_code=code,elapsed_seconds=time.monotonic()-started,summary=t['relative_output']+'/run_summary.json' if summary else None)
        save();print('END',key,final,flush=True)
    def halt(status):
        grace=min(limits['task_kill_grace_seconds'],limits['experiment_kill_grace_seconds']/max(1,len(active)))
        for key,(p,stream,t,started,cutoff) in list(active.items()):
            stop_group(p,grace);finish(key,status,p.returncode)
    save()
    try:
        while pending or active:
            now=time.monotonic()
            if now>=deadline:reason='suite_timeout'
            elif shutil.disk_usage(output).free<limits['min_running_free_bytes'] or sum(f.stat().st_size for f in output.rglob('*') if f.is_file())>=limits['max_output_bytes']:reason='resource_limit'
            if reason:halt(reason);break
            while pending and len(active)<slots:
                t=pending.pop(0);key=t['id'];entry=byid[key];stream=(output/(key+'.log')).open('x')
                env=dict(os.environ,OPENYIELD_NUM_THREADS=str(limits['threads_per_worker']))
                try:p=subprocess.Popen([os.sys.executable,'-B','-m','research.learning_estimators.benchmark','worker','--output',str(output),'--task',key],cwd=source,env=env,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
                except BaseException as error:
                    if isinstance(error,KeyboardInterrupt):
                        stream.close();entry['state']='cancelled';raise
                    stream.write(repr(error));stream.close();entry.update(state='process_start_failed',detail=str(error));save();continue
                started=time.monotonic();active[key]=(p,stream,t,started,min(deadline,started+limits['task_timeout_seconds']))
                entry.update(state='running',pid=p.pid);save();print('START',key,'PID',p.pid,flush=True)
            for key,(p,stream,t,started,cutoff) in list(active.items()):
                code=p.poll()
                memory_limit=limits.get('memory_limit_bytes_per_worker')
                try:rss=int(next(line.split()[1] for line in Path('/proc/'+str(p.pid)+'/status').read_text().splitlines() if line.startswith('VmRSS:')))*1024
                except (OSError,StopIteration):rss=0
                if code is None and memory_limit and rss>memory_limit:
                    stop_group(p,limits['task_kill_grace_seconds']);finish(key,'memory_limit',137);continue
                if code is not None:finish(key,'complete' if code==0 else 'process_failed',code)
                elif time.monotonic()>=cutoff:
                    stop_group(p,limits['task_kill_grace_seconds']);finish(key,'task_timeout',124)
            if active:time.sleep(.2)
    except KeyboardInterrupt:reason='cancel';halt('cancelled')
    finally:
        if active:halt('controller_error')
        for t in pending:byid[t['id']]['state']='not_started_after_'+(reason or 'controller_error')
        save()
    print('STATUS',output/'task_status.json',flush=True)

