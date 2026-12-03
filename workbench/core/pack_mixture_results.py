"""Archive already finished local mixture experiments; never invoke a solver."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import zipfile

from .pack_algorithm_evidence import PacketError, _absolute, _open_directory, _write_atomic, pack_evidence


TERMINAL = frozenset({'complete','stopped','budget_stopped','initialization_insufficient',
                      'no_estimation_samples','error','failed','cancelled','interrupted','timeout'})
SAFE_ID = re.compile(r'[A-Za-z0-9_-]+\Z')


def inspect_plan(experiment_dir):
    directory = _absolute(experiment_dir)
    raw_plan = (directory/'experiment.json').read_bytes()
    raw_summary = (directory/'experiment_summary.json').read_bytes()
    plan = json.loads(raw_plan)
    summary = json.loads(raw_summary)
    expected = []
    for seed in plan['seeds']:
        if type(seed) is not int:
            raise PacketError('invalid_seed','Seeds must be integers')
        for estimator in plan['estimators']:
            ident=estimator['id']; algorithm=estimator['algorithm']
            if not SAFE_ID.fullmatch(ident) or algorithm not in ('acs','hscs'):
                raise PacketError('invalid_estimator','This archive plan accepts explicitly named ACS/HSCS runs')
            expected.append((ident,seed,algorithm))
    keys=[(ident,seed) for ident,seed,_ in expected]
    if len(set(keys)) != len(keys):
        raise PacketError('duplicate_plan','Duplicate estimator/seed in experiment plan')
    trials=summary.get('trials',[])
    by_key={}
    for trial in trials:
        key=(trial['estimator_id'],trial['seed'])
        if key in by_key:
            raise PacketError('duplicate_trial','Duplicate estimator/seed in experiment summary')
        by_key[key]=trial
    if set(by_key) != set(keys):
        raise PacketError('plan_summary_mismatch','Trial list does not match the frozen experiment plan')
    pending=[]
    for ident,seed,algorithm in expected:
        trial=by_key[(ident,seed)]
        expected_run=f'{ident}/seed_{seed}/{algorithm}'
        if trial.get('run') != expected_run:
            raise PacketError('run_path_mismatch','Trial path differs from the planned relative run path')
        if trial.get('status') not in TERMINAL:
            pending.append(dict(estimator=ident,seed=seed,status=trial.get('status')))
    return dict(directory=directory,plan=plan,summary=summary,expected=expected,by_key=by_key,
        pending=pending,plan_sha256=hashlib.sha256(raw_plan).hexdigest(),
        experiment_summary_sha256=hashlib.sha256(raw_summary).hexdigest())


def export_finished(experiment_dir, output, max_mib=20, expected_trials=12, expected_revision=None):
    state=inspect_plan(experiment_dir)
    if len(state['expected']) != expected_trials:
        raise PacketError('unexpected_trial_count','Expected '+str(expected_trials)+' planned trials')
    if state['pending']:
        return dict(status='waiting',expected_trials=expected_trials,
            finished_trials=expected_trials-len(state['pending']),pending=state['pending'])
    directory=state['directory'];output=_absolute(output)
    common=Path(os.path.commonpath([str(directory),str(output)]))
    if common==directory or common==output:
        raise PacketError('overlapping_paths','Experiment source and packet output must not overlap')
    # Check every existing path component before creating any output.
    input_fd=_open_directory(directory);os.close(input_fd)
    output_fd=_open_directory(output,create=True,exclusive_leaf=True)
    rows=[]
    try:
        for ident,seed,algorithm in state['expected']:
            trial=state['by_key'][(ident,seed)]
            source=directory/trial['run']
            packet_dir=output/f'{ident}_seed{seed}'
            try:
                feedback=pack_evidence(source,packet_dir,max_mib)
            except (PacketError,OSError) as exc:
                feedback=dict(status='rejected',code=exc.code if isinstance(exc,PacketError) else type(exc).__name__,
                    detail=str(exc),evidence_status='evidence_incomplete',missing_files=['run_summary.json or run directory'])
                # The parent output is already new and securely opened. Leave explicit per-trial feedback.
                packet_fd=_open_directory(packet_dir,create=True,exclusive_leaf=True)
                try:
                    _write_atomic(packet_fd,'feedback.json',(json.dumps(feedback,ensure_ascii=False,indent=2)+'\n').encode())
                finally:os.close(packet_fd)
            row=dict(estimator=ident,algorithm=algorithm,seed=seed,
                trial_status=trial['status'],source_run=str(source),packet_dir=str(packet_dir),
                packet_status=feedback['status'],evidence_status=feedback['evidence_status'],
                file_count=feedback.get('file_count'),source_bytes=feedback.get('source_bytes'),
                archive_bytes=feedback.get('archive_bytes'),archive_sha256=feedback.get('archive_sha256'),
                missing_files=feedback.get('missing_files',[]),missing_fields=feedback.get('missing_fields',{}),
                rejection_code=feedback.get('code'))
            if feedback['status']=='packed':
                manifest=json.loads((packet_dir/'manifest.json').read_text())
                summary_entry=next((f for f in manifest['files'] if f['path']=='run_summary.json'),None)
                if summary_entry:
                    with zipfile.ZipFile(packet_dir/'algorithm_evidence.zip') as archive:
                        summary_bytes=archive.read('run_summary.json')
                    captured=json.loads(summary_bytes)
                    row.update(source_summary_sha256=hashlib.sha256(summary_bytes).hexdigest(),
                        source_revision=captured.get('git_revision'),
                        source_revision_matches=(captured.get('git_revision')==expected_revision if expected_revision else None),
                        actual_submitted=captured.get('simulator_submitted_samples'),
                        actual_returned=captured.get('simulator_returned_samples'),
                        formal_draws=captured.get('diagnostics',{}).get('estimation_draws_evaluated'),
                        phase_samples=captured.get('phase_samples'),
                        estimate=captured.get('pfail_estimate'))
            rows.append(row)
        index=dict(schema_version=1,
            scope='new local physical mixture experiment; not reconstruction of historical server trials',
            source_experiment=str(directory),source_plan_sha256=state['plan_sha256'],
            source_experiment_summary_sha256=state['experiment_summary_sha256'],
            expected_revision=expected_revision,expected_trials=expected_trials,
            packed=sum(r['packet_status']=='packed' for r in rows),
            rejected=sum(r['packet_status']!='packed' for r in rows),
            evidence_incomplete=sum(r['evidence_status']=='evidence_incomplete' for r in rows),
            source_revision_mismatches=sum(r.get('source_revision_matches') is False for r in rows),
            max_mib_per_packet=max_mib,total_archive_bytes=sum(r.get('archive_bytes') or 0 for r in rows),
            actual_submitted=sum(r.get('actual_submitted') or 0 for r in rows),
            actual_returned=sum(r.get('actual_returned') or 0 for r in rows),
            formal_draws=sum(r.get('formal_draws') or 0 for r in rows),
            solver_runs_started_by_exporter=0,rows=rows)
        index['status']='archived' if index['packed']==expected_trials and not index['evidence_incomplete'] and not index['source_revision_mismatches'] else 'archived_with_gaps'
        _write_atomic(output_fd,'index.json',(json.dumps(index,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode())
        lines=['# 新真实混合实验的算法证据小包','',
            '这组小包记录本地新运行，实验开始前固定了源码、配置、种子和预算，原结果保留在自己的任务目录中。',
            '',f"- 源码：`{expected_revision}`。",f"- 已发布 {index['packed']} 包；拒绝 {index['rejected']} 项；证据缺项 {index['evidence_incomplete']} 项。",
            f"- 实际提交 {index['actual_submitted']}，返回 {index['actual_returned']}，正式估计 {index['formal_draws']}。",
            '- 每个目录中的 READY 表示归档已经发布；算法、电路及数据的独立检查由对应审计报告记录。',
            '- 只收集算法白名单文件，没有运行求解，也没有复制波形、网表或模型。',
            '', '| 方法 | 种子 | ZIP 字节 | 证据字段状态 | 源码 |','|---|---:|---:|---|---|']
        lines += [f"| {r['estimator']} | {r['seed']} | {r.get('archive_bytes') or 0} | {r['evidence_status']} | {(r.get('source_revision') or '缺失')[:12]} |" for r in rows]
        _write_atomic(output_fd,'README.md',('\n'.join(lines)+'\n').encode())
        return index
    finally:os.close(output_fd)


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--experiment-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--max-mib',type=float,default=20)
    parser.add_argument('--expected-trials',type=int,default=12)
    parser.add_argument('--expected-revision')
    args=parser.parse_args(argv)
    result=export_finished(args.experiment_dir,args.output,args.max_mib,args.expected_trials,args.expected_revision)
    print(json.dumps({k:v for k,v in result.items() if k not in ('rows','pending')},ensure_ascii=False,indent=2))
    return 0 if result['status'] in ('archived','archived_with_gaps') else 3


if __name__=='__main__':raise SystemExit(main())
