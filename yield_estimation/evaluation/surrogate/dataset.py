"""Freeze input identities and train/validation/test groups before fitting."""
import argparse,csv,json,time
from pathlib import Path
import numpy as np
from .common import MEANS,file_sha,input_sha,load_json,read_records,write_json


def freeze(reused,output,*,total=100000,seed=2026120801,batch_size=128,split_seed=2026120802):
    from yield_estimation.evaluation.common import IndependentProcess
    reused=Path(reused);output=Path(output);output.mkdir(parents=True,exist_ok=False)
    records=read_records(reused/'records.jsonl');old=np.load(reused/'parameters.npy',allow_pickle=False)
    if len(old)!=len(records):raise ValueError('Old parameter/record count differs')
    indices=[i for i,r in enumerate(records) if r['eligible'] and not r['duplicate_of']]
    if len(indices)>70000:raise ValueError('Historical development data cannot fill independent final test')
    used={r['parameter_sha256'] for r in records};new_count=total-len(indices)
    sampler=IndependentProcess(np.array(MEANS),.05,seed)
    batches=[];new=[]
    for first in range(0,new_count,batch_size):
        values=sampler.sample(min(batch_size,new_count-first))
        for x in values:
            key=input_sha(x)
            if key in used:raise ValueError('Duplicate frozen input; stop rather than silently redraw')
            used.add(key)
        new.append(values);batches.append(dict(id=len(batches),first=first,count=len(values)))
    new=np.vstack(new);np.save(output/'new_inputs.npy',new)
    np.save(output/'reused_inputs.npy',old[indices])
    valid_records=[records[i] for i in indices]
    with (output/'reused_records.jsonl').open('w',encoding='utf8') as f:
        for r in valid_records:f.write(json.dumps(r,ensure_ascii=False)+'\n')
    # Historical records enter training only. Both validation and final test are new.
    rng=np.random.default_rng(split_seed);order=rng.permutation(new_count)
    split=np.full(new_count,'train',dtype='<U10')
    split[order[:10000]]='validation';split[order[10000:30000]]='test'
    with (output/'splits.csv').open('w',newline='',encoding='utf8') as f:
        w=csv.writer(f);w.writerow(['id','input_sha256','split','origin'])
        for r,x in zip(valid_records,old[indices]):w.writerow([r['id'],input_sha(x),'train','reused'])
        for i,(x,s) in enumerate(zip(new,split)):w.writerow([f'new-{i+1:06d}',input_sha(x),s,'new'])
    files={p.name:file_sha(p) for p in output.iterdir() if p.is_file()}
    import scipy,sys
    plan=dict(schema_version=1,task='hold_snm_mc_database',total_rows=total,reused_rows=len(indices),new_rows=new_count,
              input_generation_dependencies=dict(python=sys.version.split()[0],numpy=np.__version__,scipy=scipy.__version__),
              seed=seed,batch_size=batch_size,sampler='evaluation.run.IndependentProcess.sample',
              sampling_schedule='normal full batch, then positive-u0 truncnorm using same dedicated Generator',
              frozen_array_required_on_resume=True,means=MEANS,relative_std=.05,u0_positive=True,
              threshold_mv=327.65,batches=batches,split_seed=split_seed,
              split_counts={'train':70000,'validation':10000,'test':20000},
              missing_policy='Retain original slot and error; no zero fill, no replacement parameter',
              files=files)
    write_json(output/'data_plan.json',plan)
    return plan


def assemble(plan_dir,collection,output):
    """Construct compact table; require one traceable record for every frozen input."""
    plan_dir=Path(plan_dir);collection=Path(collection);output=Path(output)
    from .common import verify_files
    plan=load_json(plan_dir/'data_plan.json');verify_files(plan_dir,plan['files'])
    old=read_records(plan_dir/'reused_records.jsonl');xold=np.load(plan_dir/'reused_inputs.npy')
    new=np.load(plan_dir/'new_inputs.npy');values=np.full(len(new),np.nan);states=['not_started']*len(new)
    provenance=[None]*len(new)
    for batch in plan['batches']:
        p=collection/'batches'/f"{batch['id']:05d}"/'rows.jsonl'
        if not p.exists():continue
        records=read_records(p)
        if len(records)!=batch['count']:raise ValueError('Batch record count differs')
        for j,r in enumerate(records):
            i=batch['first']+j
            if r['id']!=f'new-{i+1:06d}' or r['input_sha256']!=input_sha(new[i]):
                raise ValueError('Input-to-measurement mapping differs')
            values[i]=np.nan if r['snm_v'] is None else r['snm_v'];states[i]=r['state'];provenance[i]=r
    output.mkdir(parents=True,exist_ok=False)
    np.save(output/'parameters.npy',np.vstack([xold,new]));np.save(output/'snm_v.npy',np.r_[[r['snm_v'] for r in old],values])
    import shutil
    shutil.copy2(plan_dir/'splits.csv',output/'splits.csv')
    with (output/'records.jsonl').open('w',encoding='utf8') as f:
        for r in old:f.write(json.dumps(dict(r,state='measured'))+'\n')
        for i,r in enumerate(provenance):
            f.write(json.dumps(r or dict(id=f'new-{i+1:06d}',input_sha256=input_sha(new[i]),state=states[i],snm_v=None))+'\n')
    hashes={p.name:file_sha(p) for p in output.iterdir() if p.is_file()}
    write_json(output/'dataset.json',dict(rows=plan['total_rows'],finite_rows=int(np.isfinite(values).sum()+len(old)),
        plan_sha256=file_sha(plan_dir/'data_plan.json'),files=hashes,units='V',
        missing_new_rows=int(np.isnan(values).sum()),final_test_has_not_been_scored=True))


if __name__=='__main__':
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='action',required=True)
    f=sub.add_parser('freeze');f.add_argument('--reused',type=Path,required=True);f.add_argument('--output',type=Path,required=True)
    a=sub.add_parser('assemble');a.add_argument('--plan',type=Path,required=True);a.add_argument('--collection',type=Path,required=True);a.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.action=='freeze':
        r=freeze(args.reused,args.output);print(json.dumps({k:r[k] for k in ['total_rows','reused_rows','new_rows','batch_size','split_counts']}))
    else:assemble(args.plan,args.collection,args.output)
