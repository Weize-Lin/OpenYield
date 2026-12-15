"""Read existing full archives once; retain actual inputs, original labels and provenance.

No solver, no curve reclassification, no extraction of large raw files.
"""
import argparse, csv, hashlib, io, json, time, tarfile
from pathlib import Path, PurePosixPath
import numpy as np


def sha(data):
    return hashlib.sha256(data).hexdigest()


def table(data):
    lines=data.decode('utf8').splitlines()
    parts=[s[1:].split() for s in lines if s.startswith('+')]
    return parts[0],np.asarray(parts[1:],dtype='<f8')


def inventory(archive_root, metadata, output):
    output.mkdir(parents=True,exist_ok=False)
    started=time.monotonic(); rows=[]; stats=[]; all_x=[]; seen={}; problems=[]
    archives=['mc_hold_snm_100_trial','mc_hold_snm_10k_seed2026112702','hold256_10seeds_20261128']
    baseline=None
    for name in archives:
        summaries=json.loads((metadata/(name+'_summaries.json')).read_text(encoding='utf8'))
        runs={str(PurePosixPath(r['path']).parent):r['data'] for r in summaries
              if r['path'].endswith('/run_summary.json') and r['data'].get('algorithm')=='repository_MC'}
        blobs={r:{} for r in runs}; curves={r:set() for r in runs}; sizes={r:{} for r in runs}
        with tarfile.open(archive_root/(name+'.tar.gz'),'r|gz') as archive:
            for member in archive:
                if not member.isfile():continue
                root=next((r for r in runs if member.name.startswith(r+'/')),None)
                if root is None:continue
                rel=member.name[len(root)+1:]
                category=PurePosixPath(rel).suffix
                sizes[root][category]=sizes[root].get(category,0)+member.size
                if '/solver_attempts/' in rel:continue
                if rel.endswith('.prn'):curves[root].add(str(PurePosixPath(rel).parent))
                if (rel=='samples.csv' or rel.endswith('/samples.npy') or rel.endswith('_table.data')
                        or rel.endswith('.data.csv') or rel.endswith('.solver_attempts.json')):
                    blobs[root][rel]=archive.extractfile(member).read()
        for root,summary in runs.items():
            signature={k:summary.get(k) for k in ('case','corner','vdd','temperature_c','relative_std',
                'u0_positive','threshold_mv','resolved_circuit','model_sha256','xyce_sha256',
                'nominal_parameters_per_cell','bitcell_parameter_order','measurement','failure_operator')}
            if baseline is None:baseline=signature
            if signature!=baseline:raise ValueError('Target conditions differ: '+root)
            files=blobs[root]; counts={}; attempt_seconds=0.; n_attempts=0
            for rel,b in files.items():
                if rel.endswith('.solver_attempts.json'):
                    for call in json.loads(b).get('calls',[]):
                        for a in call.get('attempts',[]):
                            attempt_seconds+=a.get('wall_seconds') or 0; n_attempts+=1
            labels=list(csv.DictReader(io.StringIO(files['samples.csv'].decode('utf8'))))
            for label in labels:
                batch=label['batch']; index=int(label['xyce_run']); sample=int(label['sample'])
                parts={p:b for p,b in files.items() if p.startswith(batch+'/')}
                npy=parts[batch+'/samples.npy'];draws=np.load(io.BytesIO(npy),allow_pickle=False)
                tb=next(p for p in parts if p.endswith('_table.data'));order,x=table(parts[tb])
                if x.shape[1]!=18 or x.shape!=draws.shape or not np.array_equal(x,draws):
                    raise ValueError('Actual input table != stored draws: '+root+'/'+batch)
                measurement=next(p for p in parts if p.endswith('.data.csv'))
                measured=list(csv.DictReader(io.StringIO(parts[measurement].decode('utf8'))))
                m=next(r for r in measured if int(r['Run'])==index)
                snm=float(m['hold_snm']); original=float(label['hold_snm_v'])
                if snm!=original:raise ValueError('Measurement and original value differ')
                if label['outcome']!=('margin_failure' if snm<.32765 else 'pass'):
                    raise ValueError('Original label and stored requirement differ')
                attempts_file=next((p for p in parts if p.endswith('.solver_attempts.json')),None)
                attempts=[] if attempts_file is None else [a for c in json.loads(parts[attempts_file]).get('calls',[]) for a in c.get('attempts',[])]
                finished=bool(attempts) and attempts[-1].get('native_exit_code')==0
                key=sha(x[index].astype('<f8').tobytes());duplicate=seen.get(key)
                uid=root.rsplit('outputs/',1)[-1]+':'+str(sample)
                row=dict(id=uid,parameter_sha256=key,duplicate_of=duplicate,
                         snm_v=snm,original_label=label['outcome'],seed=summary['seed'],
                         solver_native_exit_code=attempts[-1].get('native_exit_code') if attempts else None,
                         solver_completed_rows=None,measurement_present=True,curve_present=batch in curves[root],
                         source_archive=name+'.tar.gz',source_run=root,batch=batch,xyce_run=index,
                         input_file=root+'/'+tb,input_sha256=sha(parts[tb]),draw_file=root+'/'+batch+'/samples.npy',
                         draw_sha256=sha(npy),measurement_file=root+'/'+measurement,measurement_sha256=sha(parts[measurement]),
                         label_file=root+'/samples.csv',label_sha256=sha(files['samples.csv']),
                         source_revision=summary['git_revision'],source_modified=summary['git_tracked_files_modified'],
                         model_sha256=summary['model_sha256'],solver_sha256=summary['xyce_sha256'],
                         requirement_source=root+'/run_summary.json#threshold_mv',threshold_mv=summary['threshold_mv'],
                         numerical_attempts=len(attempts),eligible=bool(finished and np.isfinite(snm)))
                rows.append(row);all_x.append(x[index]);counts[row['original_label']]=counts.get(row['original_label'],0)+1
                if duplicate:
                    previous=rows[next(i for i,r in enumerate(rows[:-1]) if r['id']==duplicate)]
                    if previous['snm_v']!=snm:problems.append(dict(id=uid,reason='Repeated input has different SNM',previous=duplicate))
                else:seen[key]=uid
            stats.append(dict(run=root,rows=len(labels),original_labels=counts,solver_attempts=n_attempts,
                              solver_wall_seconds=attempt_seconds,logical_bytes_by_suffix=sizes[root],
                              source_revision=summary['git_revision'],source_modified=summary['git_tracked_files_modified']))
    np.save(output/'parameters.npy',np.asarray(all_x))
    with (output/'records.jsonl').open('w',encoding='utf8') as f:
        for r in rows:f.write(json.dumps(r,ensure_ascii=False)+'\n')
    with (output/'records.csv').open('w',encoding='utf8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    summary=dict(total_records=len(rows),unique_inputs=len(seen),eligible_unique_inputs=sum(r['eligible'] and not r['duplicate_of'] for r in rows),
                 duplicate_records=sum(bool(r['duplicate_of']) for r in rows),conflicts=problems,
                 unavailable=sum(not r['eligible'] for r in rows),target=baseline,runs=stats,
                 seconds=time.monotonic()-started,new_solver_calls=0)
    (output/'inventory.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in summary.items() if k not in ('target','runs')},ensure_ascii=False))
    for s in stats:print(json.dumps({k:v for k,v in s.items() if k!='logical_bytes_by_suffix'},ensure_ascii=False))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--archive-root',type=Path,required=True);p.add_argument('--metadata',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();inventory(a.archive_root,a.metadata,a.output)
