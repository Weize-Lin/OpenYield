"""Replay saved bounded physical probes without another simulator call."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path


def audit(base,output):
    import numpy as np
    from scipy.special import logsumexp
    from workbench.fusion.tools.analyze_research_study import target_logpdf,proposal_logpdf
    base,output=Path(base).resolve(),Path(output).resolve()
    if output==base or base in output.parents or output in base.parents:raise ValueError('Use an output separate from input evidence')
    output.mkdir(parents=True,exist_ok=False)
    experiment=json.loads((base/'experiment/experiment_summary.json').read_text())
    rows=[]
    for entry in experiment['trials']:
        folder=base/'experiment'/entry['run'];summary_path=folder/'run_summary.json'
        summary=json.loads(summary_path.read_text());initial=json.loads((folder/'initialization.json').read_text())
        mu=np.asarray(summary['nominal_parameters']);sigma=np.abs(mu)*summary['relative_std']
        n=0;logs=[];zero_weights=0;maxp=0.;maxq=0.;labels_ok=True
        for path in sorted(folder.glob('estimation_*.npz')):
            with np.load(path,allow_pickle=False) as record:
                assert str(record['status'])=='evaluated'
                x=record['samples'];p=target_logpdf(x,mu,sigma);q=proposal_logpdf(x,json.loads(str(record['proposal_json'])))
                maxp=max(maxp,float(np.max(np.abs(p-record['log_f']))));maxq=max(maxq,float(np.max(np.abs(q-record['log_g']))))
                labels=np.asarray(record['delays']).reshape(-1)<summary['threshold_mv']*1e-3
                labels_ok &= bool(np.array_equal(labels,record['indicator']))
                n+=len(x);weights=p-q;zero_weights+=int((np.exp(weights)==0).sum());logs.extend(weights[labels].tolist())
        value=float(np.exp(logsumexp(logs)-math.log(n))) if logs else 0.
        formal=summary['diagnostics']['estimation_draws_evaluated'];claimed=summary['pfail_estimate']
        estimates_agree=math.isclose(value,claimed,rel_tol=1e-5,abs_tol=1e-300)
        selected=initial['selection']['selected_ids'];selected_rows=[c for c in initial['candidates'] if c['id'] in selected]
        rows.append(dict(estimator=entry['estimator_id'],algorithm=entry['algorithm'],seed=entry['seed'],status=entry['status'],
            actual=entry['xyce_submitted'],returned=entry['xyce_returned'],formal=n,phases=summary['phase_samples'],
            estimate=claimed,recomputed=value,formal_failure_contributions=len(logs),zero_weights=zero_weights,
            max_log_p_error=maxp,max_log_q_error=maxq,strict_density_agreement=max(maxp,maxq)<1e-9,
            selected_ids=selected,selected_radii=[c['standardized_radius'] for c in selected_rows],initialization=initial,
            passed=labels_ok and n==formal and estimates_agree and maxp<1e-9 and maxq<1e-5,
            source=str(summary_path),summary_sha256=hashlib.sha256(summary_path.read_bytes()).hexdigest()))
    pairs=[]
    for algorithm in ['acs','hscs']:
        for seed in [2026112801,2026112802]:
            a=next(r for r in rows if r['estimator']==algorithm+'_discovery_order' and r['seed']==seed)
            b=next(r for r in rows if r['estimator']==algorithm+'_nearest_standardized' and r['seed']==seed)
            ca,cb=a['initialization']['candidates'],b['initialization']['candidates']
            same_parameters=np.array_equal([c['parameters'] for c in ca],[c['parameters'] for c in cb])
            same_measurements=np.allclose([c['measurement'] for c in ca],[c['measurement'] for c in cb],rtol=0,atol=1e-12)
            same_labels=[c['failed'] for c in ca]==[c['failed'] for c in cb]
            pairs.append(dict(algorithm=algorithm,seed=seed,same_initial_parameters=bool(same_parameters),same_initial_measurements=bool(same_measurements),same_initial_labels=same_labels,
                first_selected_radius=a['selected_radii'],nearest_selected_radius=b['selected_radii'],
                first_estimate=a['estimate'],nearest_estimate=b['estimate'],first_formal=a['formal'],nearest_formal=b['formal']))
    result=dict(schema_version=1,kind='physical_mechanism_probe_replay',overall='pass' if all(r['passed'] for r in rows) and all(p['same_initial_parameters'] and p['same_initial_measurements'] and p['same_initial_labels'] for p in pairs) else 'fail',
        scope='8 bounded runs, cap32, two seeds; no general ranking or attribution to old256 server runs',
        actual=sum(r['actual'] for r in rows),returned=sum(r['returned'] for r in rows),formal=sum(r['formal'] for r in rows),new_solver_calls=0,ranking_eligible=False,rows=rows,pairs=pairs,
        log_target_absolute_tolerance=1e-9,log_proposal_absolute_tolerance=1e-5,estimate_relative_tolerance=1e-5)
    (output/'report.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    with (output/'summary.csv').open('w',newline='') as f:
        fields=['estimator','seed','actual','returned','formal','estimate','recomputed','formal_failure_contributions','zero_weights','max_log_p_error','max_log_q_error','selected_ids','selected_radii','passed']
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(rows)
    return result

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--input',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args(argv);r=audit(a.input,a.output);print(json.dumps({'overall':r['overall'],'actual':r['actual'],'formal':r['formal'],'pairs':r['pairs']}));return 0 if r['overall']=='pass' else 1
if __name__=='__main__':raise SystemExit(main())
