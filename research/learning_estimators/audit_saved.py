"""Read-only trace audit; independent Gaussian density; bounded OPT fit replay."""
import os
os.environ.update(OMP_NUM_THREADS='2',OPENBLAS_NUM_THREADS='2',MKL_NUM_THREADS='2',CUDA_VISIBLE_DEVICES='')
import argparse,json,gzip,ast,hashlib,csv,time,traceback
from pathlib import Path
import numpy as np
from scipy.special import logsumexp
from scipy.stats import norm
P=argparse.ArgumentParser();P.add_argument('--root',type=Path,required=True);P.add_argument('--source',type=Path,required=True);P.add_argument('--output',type=Path,required=True);a=P.parse_args();a.output.mkdir(exist_ok=False)
plan=json.loads((a.root/'plan.json').read_text());tree=ast.parse((a.source/'research/surrogate/common.py').read_text())
mu=np.asarray(next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='MEANS' for t in n.targets)))
sig=.05*abs(mu);d=len(mu);jac=np.log(sig).sum();positive=np.arange(1,d,3)
def f(x):
 z=(x-mu)/sig;v=norm.logpdf(z).sum(axis=1)-jac
 v-=norm.logsf(-mu[positive]/sig[positive]).sum();v[(x[:,positive]<=0).any(axis=1)]=-np.inf
 return v
def q(z,centers,logbeta,scale=1):
 result=np.full(len(z),-np.inf)
 for lo in range(0,len(centers),256):
  c=centers[lo:lo+256];v=np.maximum(0,(z*z).sum(1)[:,None]+(c*c).sum(1)[None]-2*z@c.T)
  result=np.logaddexp(result,logsumexp(-v/(2*scale**2)+logbeta[lo:lo+256][None],axis=1))
 return result-d*np.log(scale)-d/2*np.log(2*np.pi)-jac
def write(name,rows):
 if not rows:return
 keys=list(dict.fromkeys(k for x in rows for k in x))
 with (a.output/name).open('w',newline='') as out:
  w=csv.DictWriter(out,fieldnames=keys);w.writeheader();w.writerows(rows)
def digest(v):return hashlib.sha256(v.tobytes()).hexdigest()
runs=[];batches=[];stages=[];splits=[];coverage=[];directions=[];replays=[];errors=[];started=time.time()
for task in plan['tasks']:
 if task['action']!='new':continue
 name=task['algorithm'];path=a.root/task['relative_output'];base=dict(id=task['id'],algorithm=name,group=task['group'],seed=task['seed']);print('AUDIT_START',task['id'],flush=True)
 try:
  config=json.loads((path/'run_config.json').read_text());settings=config['profile']['paper_settings'];summary=json.loads((path/'run_summary.json').read_text());assert summary['source_revision']==plan['source']
  with np.load(path/'queries.npz') as z:x=z['parameters'];snm=z['snm_v']
  with np.load(path/'contributions.npz') as z:lf=z['log_f'];lg=z['log_g'];indicator=z['indicator'];mask=z['support'];ft=z['from_target'];offsets=z['offsets']
  assert mask.all() and len(x)==len(lf)==100000 and np.array_equal(indicator,snm<task['threshold_v'])
  with gzip.open(path/'contribution_index.json.gz','rt') as stream:index=json.load(stream)
  qindex=json.loads((path/'query_index.json').read_text());assert len(index)==len(offsets)-1
  target=f(x);assert np.max(abs(target-lf))<1e-9
  contributions=indicator*np.exp(target-lg);pilot=40000;initial=np.flatnonzero(indicator[:pilot]);pool=initial.copy()
  if not len(pool):pool=np.array([np.argmin(snm[:pilot])])
  initial_z=(x[initial]-mu)/sig
  training=[]
  if name=='opt':
   with gzip.open(path/'paper_trace.jsonl.gz','rt') as stream:
    training=[v for line in stream if (v:=json.loads(line))['event']=='model_training']
  roundno=0;max_g=max_w=max_beta=max_centers=0.;initial_drop=None
  for k,record in enumerate(index):
   lo,hi=map(int,offsets[k:k+2]);qi=qindex[record['query_batch']];assert qi['start']==lo and qi['stop']==hi
   if record['stage']=='pilot':assert np.array_equal(ft[lo:hi],np.ones(hi-lo,bool));continue
   roundno+=1;snap=json.loads(record['proposal_json']);xx=x[lo:hi];zz=(xx-mu)/sig;ff=target[lo:hi];oldpool=pool.copy()
   if name=='efial':
    if snap.get('centers_file'):
     stored=np.load(path/snap['centers_file'],mmap_mode='r');centers=(stored[:snap['center_count']]-mu)/sig;ll=f(stored[:snap['center_count']]);saved=np.exp(ll-logsumexp(ll))
    else:centers=np.array(snap['centers_z']);saved=np.array(snap['weights'])
    expected=(x[pool]-mu)/sig
    dc=float(abs(centers-expected).max());max_centers=max(max_centers,dc);assert dc<1e-11
    logs=f(x[pool]);lb=logs-logsumexp(logs);db=float(abs(saved-np.exp(lb)).max());max_beta=max(max_beta,db);assert db<1e-11
    alpha=snap['target_samples']/(hi-lo);assert alpha==.1 and ft[lo:hi].sum()==10
    lq=q(zz,centers,lb,np.sqrt(settings['proposal_scale']));gg=np.logaddexp(np.log(alpha)+ff,np.log1p(-alpha)+lq)
    dg=float(abs(gg-lg[lo:hi]).max());dw=float(abs(np.exp(ff-gg)-np.exp(lf[lo:hi]-lg[lo:hi])).max());max_g=max(max_g,dg);max_w=max(max_w,dw)
    assert dg<1e-9 and dw<1e-8
    contributions[lo:hi]=indicator[lo:hi]*np.exp(ff-gg)
    batches.append(dict(**base,round=roundno,cost=hi,pool_before=len(pool),max_log_g_difference=dg,max_weight_difference=dw,kernel_ESS=float(1/np.sum(saved**2)),max_kernel_weight=float(saved.max()),initial_anchors_remaining=int(np.isin(pool,initial).sum())))
    if roundno in (1,100,600) and len(initial):
     values=[]
     for j in range(0,len(initial_z),128):
      iq=q(initial_z[j:j+128],centers,lb);ii=initial[j:j+128];values.extend(np.logaddexp(np.log(.1)+target[ii],np.log(.9)+iq)-target[ii])
     values=np.array(values);coverage.append(dict(**base,round=roundno,known_pilot_failures=len(initial),pool_size=len(pool),log_g_over_f_p10=float(np.quantile(values,.1)),log_g_over_f_median=float(np.median(values)),fraction_g_less_f=float(np.mean(values<0)),fraction_g_less_point2f=float(np.mean(values<np.log(.2))),mean_nearest_direction_cosine=None))
     bins=np.argmax(abs(initial_z),axis=1);signs=np.sign(initial_z[np.arange(len(initial_z)),bins])
     for dim,sign in sorted(set(zip(bins,signs))):
      take=(bins==dim)&(signs==sign);vv=values[take];directions.append(dict(**base,round=roundno,dominant_dimension=int(dim),sign=int(sign),known_failures=int(take.sum()),median_log_g_over_f=float(np.median(vv)),fraction_g_less_point2f=float(np.mean(vv<np.log(.2)))))
   else:
    assert ft[lo:hi].sum()==80 and not ft[lo+80:hi].any()
    tr=training[roundno-1];assert digest(x[pool])==tr['training_input_sha256'] and len(pool)==tr['rows']
    if task['seed']==2026112801 and roundno in (1,2,100,600):
     import sys
     sys.path.insert(0,str(a.source));import torch
     torch.set_num_threads(2)
     from yield_estimation.model_lib.OPT import _NFlowsProposal
     start=time.time();flow=_NFlowsProposal((x[pool]-mu)/sig,tr['model_seed'],settings)
     state=hashlib.sha256(b''.join(key.encode()+v.detach().cpu().numpy().tobytes() for key,v in flow._flow.state_dict().items())).hexdigest();same=state==tr['model_state_sha256']
     def independent_flow_log(zz):
      with torch.no_grad():
       v,jacobian=flow._flow._transform(torch.tensor(zz,dtype=torch.float32))
       return (-.5*(v*v).sum(1)-d/2*np.log(2*np.pi)+jacobian).cpu().numpy().astype(float)
     zzpool=(x[pool]-mu)/sig;before=float(-norm.logpdf(zzpool).sum(1).mean());after=float(-independent_flow_log(zzpool).mean())
     lq=independent_flow_log(zz)-jac;gg=np.logaddexp(np.log(.8)+ff,np.log(.2)+lq)
     dg=float(abs(gg-lg[lo:hi]).max())
     replays.append(dict(**base,round=roundno,training_rows=len(pool),same_model_state_hash=same,replay_seconds=time.time()-start,identity_training_NLL=before,trained_NLL=after,NLL_improvement=before-after,max_log_g_difference=dg))
    for tag,select in (('target',ft[lo:hi]),('flow',~ft[lo:hi])):
     cc=contributions[lo:hi][select];ii=indicator[lo:hi][select];w=np.exp(ff[select]-lg[lo:hi][select])
     splits.append(dict(**base,round=roundno,component=tag,draws=int(select.sum()),failures=int(ii.sum()),contribution_sum=float(cc.sum()),contribution_square_sum=float((cc*cc).sum()),mean_weight=float(w.mean()),mean_z_norm=float(np.linalg.norm(zz[select],axis=1).mean())))
   new=np.flatnonzero(indicator[lo:hi])+lo
   if len(new):pool=np.r_[pool,new][-settings['max_anchor_history' if name=='efial' else 'max_failure_history']:]
   if initial_drop is None and len(oldpool)>len(pool):initial_drop=dict(round=roundno,old=int(len(oldpool)),new=int(len(pool)),pilot_kept=int(np.isin(pool,initial).sum()))
  final=float(contributions.mean());assert abs(final-summary['estimate'])<1e-10
  for cost in (40000,50000,100000):
   cc=contributions[:cost];formal=contributions[pilot:cost];stages.append(dict(**base,cost=cost,estimate=float(cc.mean()),formal_only_estimate=float(formal.mean()) if len(formal) else None,formal_draws=len(formal),max_contribution_fraction=float(cc.max()/cc.sum()) if cc.sum() else None,contribution_ESS=float(cc.sum()**2/(cc*cc).sum()) if (cc*cc).sum() else 0))
  runs.append(dict(**base,status='checked',pilot_failures=len(initial),formal_rounds=roundno,initial_pool_size=len(initial),final_pool_size=len(pool),initial_pilot_remaining=int(np.isin(pool,initial).sum()),initial_drop=json.dumps(initial_drop),max_log_f_difference=float(abs(target-lf).max()),max_log_g_difference=max_g if name=='efial' else None,max_weight_difference=max_w if name=='efial' else None,max_beta_difference=max_beta if name=='efial' else None,max_center_difference=max_centers if name=='efial' else None,independent_final_estimate=final,stored_estimate=summary['estimate'],final_difference=abs(final-summary['estimate'])))
 except Exception as exc:errors.append(dict(**base,error=repr(exc),traceback=traceback.format_exc()));print('AUDIT_ERROR',task['id'],repr(exc),flush=True)
 for filename,rows in (('runs.csv',runs),('efial_batches.csv',batches),('stages.csv',stages),('opt_components.csv',splits),('efial_known_failure_coverage.csv',coverage),('opt_replayed_training.csv',replays),('efial_direction_coverage.csv',directions),('errors.csv',errors)):write(filename,rows)
 print('AUDIT_END',task['id'],len(runs),len(errors),flush=True)
(a.output/'receipt.json').write_text(json.dumps(dict(executed_source=plan['source'],checked_runs=len(runs),errors=errors,seconds=time.time()-started,efial_batch_count=len(batches),opt_component_rows=len(splits),replay_count=len(replays)),indent=2))
print('AUDIT_COMPLETE',a.output,flush=True)

