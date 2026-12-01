"""Batch audit of saved hold-SNM runs. Reads evidence only; no circuit imports.

Run plan entries contain project-relative run directories. Missing wave/deck
records stay in the denominator of coverage, never become circuit failures.
"""
import argparse,collections,csv,hashlib,json,sys,time
from pathlib import Path
import numpy as np
import sample_audit as io
import verify_saved_6t_read as verifier


def load(p):return json.loads(Path(p).read_text())
def sha(p):return io.sha(p)
def vector_hash(x):return hashlib.sha256(np.asarray(x,dtype='<f8').tobytes()).hexdigest()


def phases(run,method,summary):
    mapping={};issues=[]
    requests=sorted(run.glob('request_[0-9]*.npz'))
    if requests:
        offset=0
        for p in requests:
            with np.load(p,allow_pickle=False) as data:
                samples=data['samples'];phase=str(data['phase'].item());batch=f'batch_{offset:04d}'
                saved=np.load(run/batch/'samples.npy',allow_pickle=False)
                if not np.array_equal(samples,saved):issues.append('Request/input matrix differs: '+p.name)
                for row in range(len(samples)):mapping[(batch,row)]=(phase,p.name)
                offset+=len(samples)
        return mapping,issues
    if method in ('mc','repository_MC'):
        for b in run.glob('batch_*'):
            if b.is_dir():
                for row in range(len(np.load(b/'samples.npy',allow_pickle=False))):mapping[(b.name,row)]=('estimation','MC run configuration/source; no initialization stage')
        return mapping,issues
    if method=='mnis':
        init=load(run/'initialization.json');initial=init['simulated_rows'];recheck=summary['phase_samples']['recheck']
        formal=[]
        for p in sorted(run.glob('estimation_[0-9]*.npz')):
            with np.load(p,allow_pickle=False) as d:
                formal.extend((vector_hash(x),p.name) for x in d['samples'][d['support']])
        cursor=0
        for b in sorted((x for x in run.glob('batch_*') if x.is_dir()),key=lambda x:int(x.name.split('_')[-1])):
            offset=int(b.name.split('_')[-1]);a=np.load(b/'samples.npy',allow_pickle=False)
            for row,x in enumerate(a):
                absolute=offset+row
                if absolute<initial:phase,basis='initialization','initialization.json simulated_rows + original ordered MNIS loop'
                elif absolute<initial+recheck:phase,basis='recheck','summary phase count + original ordered MNIS loop'
                else:
                    phase='estimation';basis=formal[cursor][1]
                    if vector_hash(x)!=formal[cursor][0]:issues.append('Formal/input order differs: '+b.name)
                    cursor+=1
                mapping[(b.name,row)]=(phase,basis)
        if cursor!=len(formal):issues.append('Formal record count differs from physical inputs')
        return mapping,issues
    return mapping,['No saved stage mapping for '+method]


def classify_record(record,result=None):
    """Split insufficient evidence without changing the original comparison."""
    if record['comparison']!='证据不足':return record['comparison']
    if record.get('missing_files'):return '缺材料未核验'
    result=result or {}
    if any('No such file or directory' in x.get('detail','') or 'FileNotFoundError' in x.get('detail','') for x in result.get('issues',[])):
        return '缺材料未核验'
    e=result.get('evidence',{})
    if (result.get('timing_observation')=='boundary_unresolved'
        and e.get('simulation',{}).get('state')=='completed_by_saved_evidence'
        and e.get('threshold_binding',{}).get('state')=='bound'):
        return '材料齐全但边界无法确定'
    return '其他证据不足'


class ResumeRecords:
    """Only reuse contiguous completed observations with unchanged sources."""
    def __init__(self,path,material_root,config):
        self.path=Path(path);self.root=Path(material_root).resolve();self.checked={};self.count=0;self.exhausted=False
        expected=load(config)['tool_hashes'];repo=Path(__file__).resolve().parents[1]
        for name in ['tools/hold_polyline_geometry.py','tools/verify_saved_6t_read.py','tools/verify_saved_operation.py','tools/sample_audit.py','tools/check_saved_read_control.py','workbench/fusion/sample_verification.py']:
            if sha(repo/name)!=expected[name]:raise ValueError('Previous verification dependency changed: '+name)
        self.stream=self.path.open()
    def verify_hashes(self,obj,run):
        if isinstance(obj,dict):
            if isinstance(obj.get('file'),str) and isinstance(obj.get('sha256'),str):
                path=Path(obj['file']);path=path if path.is_absolute() else run/path;path=path.resolve()
                if not path.is_relative_to(self.root):raise ValueError('Prior source outside material root')
                digest=obj['sha256']
                if str(path) in self.checked:
                    if self.checked[str(path)]!=digest:raise ValueError('Prior evidence has inconsistent hashes')
                else:
                    if sha(path)!=digest:raise ValueError('Prior source changed: '+str(path))
                    self.checked[str(path)]=digest
            for value in obj.values():self.verify_hashes(value,run)
        elif isinstance(obj,list):
            for value in obj:self.verify_hashes(value,run)
    def next(self,current,original):
        if self.exhausted:return None
        line=self.stream.readline()
        if not line:self.exhausted=True;return None
        saved=json.loads(line);r=saved['record'];self.count+=1
        for key in ['id','run','method','seed','sample','batch','row','phase','original_label','original_v','threshold_v']:
            if r[key]!=current[key]:raise ValueError('Prior record identity differs at '+key+' for '+current['id'])
        if int(r['id'])!=self.count or not r['curve_checked'] or r['comparison']=='程序错误':raise ValueError('Prior prefix is not contiguous completed curve evidence')
        evidence=saved['evidence']
        if evidence['original_record']!=original:raise ValueError('Original label record changed')
        self.verify_hashes(evidence,self.root/r['run'])
        return saved
    def finish(self):
        if self.stream.readline():raise ValueError('Prior prefix contains extra records outside current plan')
        self.stream.close()


def run_audit(material_root,plan,output,previous=None,resume_records=None,resume_config=None):
    started=time.perf_counter();output.mkdir(parents=True,exist_ok=False)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'workbench/fusion'))
    # A portable bundle also places sample_verification.py beside this script.
    from sample_verification import index_run
    entries=load(plan);entries=entries['runs'] if isinstance(entries,dict) else entries
    expected_total=sum(sum(x.get('labels',{}).values()) for x in entries)
    if not expected_total:expected_total=sum(len(list(csv.DictReader((material_root/x['run']/'samples.csv').open()))) for x in entries)
    last_progress=time.perf_counter()
    restored=ResumeRecords(resume_records,material_root,resume_config) if resume_records else None
    reuse_count=0
    old=set()
    if previous:
        for r in load(previous)['results']:
            s=r['selection'];old.add((s['run'],s['batch'],s['row']))
    groups=collections.defaultdict(collections.Counter);coverage=[];missing=set();curves_seen={};inputs_seen={};timings=[];counts=collections.Counter();all_sources={};row_number=0
    fields=['id','run','method','seed','sample','batch','row','phase','phase_basis','original_label','original_v','threshold_v','comparison','curve_checked','geometry_v','numeric_stability_change_v','thinning_sensitivity_v','reason','repeat_of_previous23','duplicate_curve_of','duplicate_input_of','native_exit','missing_files','verification_status','reused_prior_verification']
    with (output/'samples.csv').open('w',newline='') as stream,(output/'all_records.jsonl').open('w') as details,(output/'checked_curve_evidence.partial.json').open('w') as complete_stream:
        complete_stream.write('[\n');complete_count=0
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader()
        for entry in entries:
            run=material_root/entry['run'];config=load(run/'run_config.json');summary=load(run/'run_summary.json');method=entry.get('method',summary.get('algorithm','unknown'))
            print('RUN_START',method,config.get('seed'),'reading saved input index...',flush=True)
            t_run=time.perf_counter();phase_map,phase_issues=phases(run,method,summary)
            native,_=index_run(run);native_map={(c['original']['batch'],c['row'],c['original']['sample']):c for c in native}
            labels=list(csv.DictReader((run/'samples.csv').open()));batches={};cache={};folder_for_cache=None;run_counts=collections.Counter()
            for original in labels:
                row_number+=1;batch=original['batch'];row=int(original['xyce_run']);identifier=str(row_number)
                record=dict(id=identifier,run=entry['run'],method=method,seed=config.get('seed'),sample=original['sample'],batch=batch,row=row,
                    phase=phase_map.get((batch,row),('unknown','missing stage mapping'))[0],phase_basis=phase_map.get((batch,row),('unknown','missing stage mapping'))[1],
                    original_label=original['outcome'],original_v=float(original['hold_snm_v']),threshold_v=config.get('threshold_mv')/1000,
                    comparison='证据不足',curve_checked=False,geometry_v=None,numeric_stability_change_v=None,thinning_sensitivity_v=None,reason='',
                    reused_prior_verification=False,repeat_of_previous23=(entry['run'],batch,row) in old,duplicate_curve_of=None,duplicate_input_of=None,native_exit=None,missing_files=[])
                audit=dict(original_record=original,stage_issues=phase_issues)
                saved=restored.next(record,original) if restored else None
                if saved is not None:
                    record=saved['record'];record['reused_prior_verification']=True;audit=saved['evidence'];reuse_count+=1
                    result=audit['verifier_result'];runroot=material_root/record['run']
                    all_sources.update(restored.checked)
                    values=result['evidence']['input_row']['actual_values'];inputs_seen.setdefault(vector_hash(values),record['id'])
                    wave=Path(result['sources']['waveform']['file'])
                    if cache and str(folder_for_cache)!=str(wave.parent):cache.clear()
                    folder_for_cache=wave.parent
                    if wave not in cache:cache[wave]=io.parse_prn(wave,with_locations=True)
                    header,blocks=cache[wave][:2];data=blocks[record['row']]
                    fingerprint=hashlib.sha256(data[:,[header.index(k) for k in ('{U}','V(V1)','V(V2)')]].tobytes()).hexdigest()
                    if record['duplicate_curve_of']!=curves_seen.get(fingerprint):raise ValueError('Prior curve duplicate mapping changed')
                    curves_seen.setdefault(fingerprint,record['id'])
                    if complete_count:complete_stream.write(',\n')
                    complete_stream.write(json.dumps(dict(record=record.copy(),evidence=audit,seconds=None,reused_prior=True),ensure_ascii=False,allow_nan=False));complete_count+=1
                else:
                    try:
                        if cache and str(folder_for_cache)!=str(run/batch):cache.clear()
                        folder_for_cache=run/batch
                        c=native_map[(batch,row,original['sample'])];folder=run/batch
                        if batch not in batches:
                            ledger=load(folder/'batch_evidence.json');a=np.load(folder/'samples.npy',allow_pickle=False);table=folder/Path(ledger['actual_table']['path']).name
                            parsed=[line[1:].split() for line in table.read_text().splitlines() if line.startswith('+')];exported=np.asarray(parsed[1:],float)
                            common=[]
                            for role,path in [('draw_matrix',folder/'samples.npy'),('actual_table',table)]:
                                h=sha(path);all_sources[str(path)]=h
                                if h!=ledger[role]['sha256']:common.append('Recorded input hash mismatch: '+role)
                            if not np.array_equal(a,exported):common.append('Saved matrix differs from actual export')
                            call=load(next(folder.glob('*.solver_attempts.json')));attempt=call['calls'][-1]['attempts'][-1]
                            batches[batch]=(ledger,a,common,attempt)
                        ledger,a,common,attempt=batches[batch]
                        record['native_exit']=attempt.get('native_exit_code');record['duplicate_input_of']=inputs_seen.get(vector_hash(a[row]));inputs_seen.setdefault(vector_hash(a[row]),identifier)
                        expected=[x for x in ledger['samples'] if x.get('zero_based_run')==row and str(x.get('sample'))==original['sample'] and x.get('batch')==batch]
                        identity=list(common)
                        if len(expected)!=1 or (expected[0].get('original_judgment') or {}).get('saved_csv_record')!=original:identity.append('Original label/row does not match saved batch judgment')
                        binding=verifier.resolve_threshold(c,run);audit['threshold_binding']=binding;audit['input_common_checks']=dict(matrix_export_equal=not common,shape=list(a.shape));audit['attempt_state']=attempt.get('state')
                        audit['solver_completed_rows']=ledger.get('solver_completed_rows')
                        if identity or phase_issues:record['comparison']='存在冲突';record['reason']='输入/原标签/阶段对应冲突：'+'; '.join(identity+phase_issues)
                        elif binding['state']=='conflict':record['comparison']='存在冲突';record['reason']='核验条件冲突：原门限来源不一致'
                        # Native adapter cannot name a netlist omitted from the local
                        # package. Use the ledger only to list that missing original.
                        required=[folder/Path(ledger['netlist']['path']).name,folder/Path(ledger['waveform']['path']).name]
                        needed=[p for p in required if not p.is_file()]
                        record['missing_files']=[str(p.relative_to(material_root)) for p in needed];missing.update(record['missing_files'])
                        if record['comparison']=='存在冲突':pass
                        elif needed:
                            record['reason']='缺少原始曲线和/或网表，不能独立判定裕量；已检查现有输入、门限及原标签对应'
                        else:
                            t=time.perf_counter();result=verifier.verify(c,run,cache);seconds=time.perf_counter()-t;timings.append(seconds)
                            audit['verifier_result']=result;g=result.get('evidence',{}).get('margin',{}).get('geometry',{})
                            record.update(comparison=result['comparison'],curve_checked='volts' in g,geometry_v=g.get('volts'),numeric_stability_change_v=g.get('numerical_stability_change_v'),thinning_sensitivity_v=g.get('thinning_sensitivity_v'),reason='; '.join(i['detail'] for i in result['issues']) or '保存折线几何、实际输入及原条件支持原判断')
                            wave=required[1];header,blocks=cache[wave][:2];data=blocks[row]
                            fingerprint=hashlib.sha256(data[:,[header.index(k) for k in ('{U}','V(V1)','V(V2)')]].tobytes()).hexdigest()
                            record['duplicate_curve_of']=curves_seen.get(fingerprint);curves_seen.setdefault(fingerprint,identifier)
                            for source in result.get('sources',{}).values():all_sources[source['file']]=source['sha256']
                            if complete_count:complete_stream.write(',\n')
                            complete_stream.write(json.dumps(dict(record=record.copy(),evidence=audit,seconds=seconds),ensure_ascii=False,allow_nan=False));complete_count+=1
                    except Exception as exc:
                        record.update(comparison='程序错误',reason=type(exc).__name__+': '+str(exc));audit['exception']=record['reason']
                record['verification_status']=classify_record(record,audit.get('verifier_result'))
                if isinstance(record['missing_files'],list):record['missing_files']=';'.join(record['missing_files'])
                writer.writerow(record);details.write(json.dumps(dict(record=record,evidence=audit),ensure_ascii=False,allow_nan=False)+'\n')
                group=groups[(method,record['original_label'],record['phase'])];group['总数']+=1;group['已核验数']+=int(record['curve_checked']);group[record['comparison']]+=1
                if record['verification_status']!=record['comparison']:group[record['verification_status']]+=1;counts[record['verification_status']]+=1
                counts[record['comparison']]+=1;run_counts[record['comparison']]+=1;counts['records']+=1;counts['curve_checked']+=int(record['curve_checked']);counts['repeated23']+=int(record['repeat_of_previous23']);counts['duplicate_curve']+=record['duplicate_curve_of'] is not None
                now=time.perf_counter()
                if now-last_progress>=5 or counts['records']==expected_total:
                    stream.flush();details.flush();complete_stream.flush()
                    print(f"AUDIT_PROGRESS {counts['records']}/{expected_total} ({100*counts['records']/expected_total:.1f}%) | restored={reuse_count} curves={counts['curve_checked']} missing={counts['缺材料未核验']} boundary={counts['材料齐全但边界无法确定']} errors={counts['程序错误']} elapsed={now-started:.1f}s",flush=True);last_progress=now
            coverage.append(dict(run=entry['run'],method=method,seed=config.get('seed'),samples=len(labels),available_curve_batches=sum(bool(list(b.glob('*.prn'))) for b in run.glob('batch_*') if b.is_dir()),counts=dict(run_counts),phase_issues=phase_issues,seconds=time.perf_counter()-t_run))
            stream.flush();details.flush();print('RUN',method,config.get('seed'),len(labels),dict(run_counts),round(coverage[-1]['seconds'],3),flush=True)
        complete_stream.write('\n]\n')
    if restored:restored.finish()
    (output/'checked_curve_evidence.partial.json').rename(output/'checked_curve_evidence.json')
    grouped=[]
    columns=['总数','已核验数','支持原判断','存在冲突','定义不同','证据不足','程序错误','不支持','缺材料未核验','材料齐全但边界无法确定','其他证据不足']
    for (method,label,phase),n in sorted(groups.items()):grouped.append(dict(algorithm=method,original_label=label,phase=phase,**{key:n[key] for key in columns}))
    with (output/'grouped_counts.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(grouped[0]));w.writeheader();w.writerows(grouped)
    for key in ['支持原判断','存在冲突','定义不同','证据不足','程序错误','不支持','缺材料未核验','材料齐全但边界无法确定','其他证据不足']:counts.setdefault(key,0)
    unchanged=all(Path(p).is_file() and sha(p)==h for p,h in all_sources.items())
    summary=dict(counts=dict(counts),runs=coverage,unique_curves=len(curves_seen),grouped=grouped,missing_files=sorted(missing),seconds=time.perf_counter()-started,
        reused_prior_records=reuse_count,newly_processed_records=counts['records']-reuse_count,resume_records=str(resume_records) if resume_records else None,
        checked_curve_seconds_scope='newly computed observations in this execution only; prior per-record timings unavailable',
        checked_curve_seconds=sum(timings),mean_checked_curve_seconds=float(np.mean(timings)) if timings else None,input_files_unchanged=unchanged,checked_hash_files=len(all_sources),new_solver_calls=0,
        tool_hashes={name:sha(Path(verifier.__file__).parent/name) for name in ['audit_saved_hold.py','hold_polyline_geometry.py','verify_saved_6t_read.py','verify_saved_operation.py','sample_audit.py','check_saved_read_control.py']},
        note='Coverage counts all original rows. Only records with saved curves receive independent geometric observations. Rechecks/repeats are reported separately; no yield estimate is computed.')
    (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    (output/'missing_files.json').write_text(json.dumps(sorted(missing),indent=2)+'\n')
    print('TOTAL',json.dumps({k:v for k,v in summary.items() if k not in ('runs','grouped','missing_files')},ensure_ascii=False),flush=True)
    if not unchanged:raise RuntimeError('Input hashes changed')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--material-root',type=Path,required=True);p.add_argument('--runs-json',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True);p.add_argument('--previous23',type=Path)
    p.add_argument('--resume-records',type=Path);p.add_argument('--resume-config',type=Path)
    a=p.parse_args()
    if a.resume_records and not a.resume_config:p.error('--resume-config required for dependency verification')
    run_audit(a.material_root.resolve(),a.runs_json,a.output_dir.resolve(),a.previous23,a.resume_records,a.resume_config)
