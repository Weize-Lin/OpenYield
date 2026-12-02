"""Read-only investigation of the recorded, native ACS implementation.

The mathematical oracle is not a circuit model. Original ACS and distributions
are called unchanged. Target log-density shape is adapted explicitly to (n,).
The saved-density replay is shared with the previously accepted AIS audit.
"""
import argparse
import ast
import csv
import json
import math
from pathlib import Path
import tarfile

from .ais_audit import _close, _sha, audit_saved_math


def inspect_source(source=None):
    source = Path(source) if source else Path(__file__).resolve().parents[2] / 'yield_estimation/model_lib/ACS.py'
    text = source.read_text()
    tree = ast.parse(text)
    cluster_calls = [node.lineno for node in ast.walk(tree)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                     and node.func.attr == 'cluster']
    return dict(source=str(source), sha256=_sha(source), cluster_call_lines=cluster_calls,
                clustering_executed=bool(cluster_calls),
                actual_proposal='one Gaussian per accumulated failed sample; target-density mixture weights')


def audit_archive(archive):
    """Audit ACS summaries; do not manufacture initialization or weights."""
    archive = Path(archive)
    rows = []
    with tarfile.open(archive) as stream:
        members = [m for m in stream.getmembers() if m.isfile()]
        names = [m.name for m in members]
        for member in members:
            if not member.name.endswith('/run_summary.json'):
                continue
            if member.size > 8 * 1024 * 1024:
                raise ValueError('Run summary exceeds size limit')
            summary = json.load(stream.extractfile(member))
            if summary.get('algorithm') != 'repository_ACS_configured_proposal':
                continue
            estimate = summary.get('pfail_estimate')
            original = (summary.get('original_estimate') or {}).get('pfail')
            exponent = summary.get('log10_pfail')
            phases = summary.get('phase_samples', {})
            requested = summary.get('algorithm_requested_samples')
            returned = summary.get('simulator_returned_samples')
            submitted = summary.get('simulator_submitted_samples')
            formal = summary.get('diagnostics', {}).get('estimation_draws_evaluated')
            numeric = (isinstance(estimate, (int, float)) and not isinstance(estimate, bool)
                       and math.isfinite(estimate) and estimate > 0)
            agreement = (numeric and original is not None and exponent is not None
                         and _close(estimate, original) and _close(estimate, 10 ** exponent))
            prefix = member.name.rsplit('/', 1)[0] + '/'
            raw = [n for n in names if n.startswith(prefix)
                   and (n.endswith(('initialization.json', 'estimation_draws.csv', 'samples.npy'))
                        or n.endswith('.npz'))]
            profile = summary.get('research', {}).get('estimator', {})
            rows.append(dict(seed=summary.get('seed'), source=member.name,
                source_revision=summary.get('git_revision'), estimate=estimate,
                original_estimate=original, log10_pfail=exponent,
                numeric_status=summary.get('diagnostics', {}).get('numeric_status'),
                arithmetic_agrees=bool(agreement),
                accounting_agrees=(type(requested) is int and requested == returned == submitted
                    and requested == sum(phases.values()) and formal == phases.get('estimation')),
                requested=requested, returned=returned, formal=formal, phase_samples=phases,
                weight_diagnostics=summary.get('sampling_diagnostics'),
                initial_failures=profile.get('initial_failures'), initial_pool=profile.get('initial_pool'),
                proposal=profile.get('proposal'), raw_algorithm_files=raw))
    if not rows:
        raise ValueError('No native ACS summaries found')
    rows.sort(key=lambda r: r['seed'])
    valid = [r['estimate'] for r in rows if isinstance(r['estimate'], (int, float)) and math.isfinite(r['estimate'])]
    mean = sum(valid)/len(valid) if valid else None
    return dict(schema_version=1, evidence_scope='server_summary_only', archive=str(archive.resolve()),
        archive_sha256=_sha(archive), runs=len(rows), requested=sum(r['requested'] for r in rows),
        formal=sum(r['formal'] for r in rows), mean_pfail=mean,
        summary_arithmetic_agrees=all(r['arithmetic_agrees'] for r in rows),
        accounting_agrees=all(r['accounting_agrees'] for r in rows),
        raw_replay_status='insufficient_evidence' if any(not r['raw_algorithm_files'] for r in rows) else 'not_run',
        curve_verification=dict(source_revision='821243371f9d3c0703ad96ede98d9fc7bf824b8f',
            scope='published prior result, not rerun by this audit', acs_original_labels_supported=2560),
        next_step='取得同一种子的逐批中心、比例、方差、参数、密度和正式累计记录。已有保持曲线检查另按来源保留。',
        rows=rows)


def run_math(output, seeds=range(8), budget=256, settings=None):
    import contextlib
    import io
    import os
    import numpy as np
    import torch
    from scipy.special import logsumexp
    from scipy.stats import norm
    from yield_estimation.model_lib.ACS import ACS
    from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
    from yield_estimation.tool.Distribution.normal_v1 import norm_dist
    from yield_estimation.tool.Distribution.defensive_mixture import DefensiveMixture
    from yield_estimation.evaluation.mnis_run import sampling_diagnostics

    if type(budget) is not int or budget < 16:
        raise ValueError('Budget must be an integer >=16')
    seeds = list(seeds)
    if not seeds or len(set(seeds)) != len(seeds) or any(type(s) is not int for s in seeds):
        raise ValueError('Seeds must be nonempty unique integers')
    settings = list(settings if settings is not None else [(1e-5, 0.), (1., 0.), (1., .5)])
    if any(not math.isfinite(v) or v <= 0 or not 0 <= f < 1 for v, f in settings):
        raise ValueError('Variance must be positive and mixture fraction must be in [0,1)')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    source = inspect_source()
    root = Path(__file__).resolve().parents[2]
    dependencies = {str(p.relative_to(root)): _sha(p) for p in [
        root/'yield_estimation/model_lib/ACS.py', root/'yield_estimation/model_lib/_recorded_algorithm.py',
        root/'yield_estimation/tool/Distribution/gmm_v2.py', root/'yield_estimation/tool/Distribution/normal_v1.py']}
    original_dir = Path.cwd()
    torch.set_num_threads(1)
    rows = []

    class BatchVectorGaussian(norm_dist):
        """Explicit target interface adapter; same N(0,I), stable batch axis."""
        def log_pdf(self, x):
            return np.asarray(super().log_pdf(x)).reshape(-1)

    class MathematicalOracle:
        def run_mc_simulation(self, **kwargs):
            return kwargs['vars'][:, 0].reshape(-1, 1), None, None, None

    truth = float(norm.sf(1))
    try:
        for variance, fraction in settings:
            for seed in seeds:
                directory = output/f'seed{seed}_var{variance}_mix{fraction}'
                directory.mkdir()
                os.chdir(directory)
                target = BatchVectorGaussian(np.zeros(18), np.eye(18))
                algorithm = ACS(MathematicalOracle(), 18, 1, False, target, variance,
                    1, 4, 1, 10, seed=seed,
                    initialization_bounds=np.vstack([3*np.ones(18), -3*np.ones(18)]))
                algorithm.indicator = lambda y: np.asarray(y) > 1
                algorithm._save_result = lambda *args, **kwargs: None
                proposals = []
                construct = algorithm._construct_mixture_norm

                def capture(*args, **kwargs):
                    proposal = construct(*args, **kwargs)
                    proposals.append(dict(means=proposal.model.mu.detach().numpy()[0].tolist(),
                        weights=proposal.model.pi.detach().numpy().ravel().tolist(),
                        variances=proposal.model.var.detach().numpy()[0].tolist(), target_fraction=fraction))
                    return proposal

                algorithm._construct_mixture_norm = capture
                if fraction:
                    algorithm._research_proposal = lambda q: DefensiveMixture(target, q, fraction, 18)
                status = 'complete'
                error = None
                try:
                    with contextlib.redirect_stdout(io.StringIO()):
                        algorithm.start_estimate(budget, strict_budget=True)
                except AlgorithmBudgetReached:
                    status = 'budget_stopped'
                except Exception as exc:
                    status = 'error'
                    error = type(exc).__name__ + ': ' + str(exc)
                records = [r for r in getattr(algorithm, 'estimation_records', []) if r['status'] == 'evaluated']
                initial_records = [r for r in getattr(algorithm, 'request_records', []) if r['phase'] == 'initialization']
                candidates = np.vstack([r['samples'] for r in initial_records]) if initial_records else np.empty((0,18))
                labels = candidates[:,0] > 1
                selected = candidates[np.flatnonzero(labels)[0]] if labels.any() else None
                initial = dict(parameters=candidates.tolist(), failures=labels.tolist(),
                    selected=None if selected is None else selected.tolist(),
                    selected_standardized_radius=None if selected is None else float(np.linalg.norm(selected)),
                    rule='first_discovered_failure', original_source_sha256=source['sha256'])
                (directory/'initialization.json').write_text(json.dumps(initial, indent=2))
                (directory/'proposals.json').write_text(json.dumps(proposals, separators=(',',':')))
                for index, record in enumerate(getattr(algorithm, 'request_records', [])):
                    np.savez(directory/f'request_{index:04d}.npz', **record)
                for index, record in enumerate(records):
                    np.savez(directory/f'estimation_{index:04d}.npz', **record)
                formal = sum(len(r['samples']) for r in records)
                logs = np.concatenate([r['log_f']-r['log_g'] for r in records]) if records else np.array([])
                failed = np.concatenate([r['indicator'] for r in records]) if records else np.array([],dtype=bool)
                independent = (float(np.exp(logsumexp(logs[failed])-math.log(formal)))
                    if failed.any() else (0. if formal else None))
                diagnostics = sampling_diagnostics(records)
                last = getattr(algorithm, 'last_estimate', None)
                estimate = last['pfail'] if last else None
                last_proposal = proposals[-1] if proposals else None
                centers = np.asarray(last_proposal['means']) if last_proposal else np.empty((0,18))
                row = dict(seed=seed, variance=variance, target_fraction=fraction, records=str(directory),
                    internal_nominal_fraction=0.,effective_target_fraction=fraction,
                    status=status, error=error, estimate=estimate, independent=independent,
                    actual=getattr(algorithm,'submitted_samples',0), formal=formal,
                    phases=getattr(algorithm,'phase_samples',{}), failures=int(failed.sum()),
                    weights_zero=int((np.exp(logs)==0).sum()),
                    initial_standardized_radius=initial['selected_standardized_radius'],
                    final_component_count=len(centers),
                    final_center_radius_min=float(np.linalg.norm(centers,axis=1).min()) if len(centers) else None,
                    final_center_radius_max=float(np.linalg.norm(centers,axis=1).max()) if len(centers) else None,
                    final_center_radius_mean=float(np.linalg.norm(centers,axis=1).mean()) if len(centers) else None,
                    log10_mean_weight=diagnostics['log10_mean_weight'], weight_ess=diagnostics['weight_ess'],
                    largest_failure_weight=float(np.exp(logs[failed]).max()) if failed.any() else 0.,
                    largest_contribution_fraction=(float(np.exp(logs[failed]).max()/np.exp(logs[failed]).sum())
                        if failed.any() else None),
                    source_sha256=source['sha256'])
                (directory/'summary.json').write_text(json.dumps(row, indent=2, allow_nan=False))
                (directory/'config.json').write_text(json.dumps(dict(problem='N(0,I18), x0>1',
                    target_adapter='BatchVectorGaussian: scalar output reshaped to (n,), no distribution change',
                    seeds=[seed], budget=budget, initial_failures=1, initial_batch=4, estimation_batch=1,
                    variance=variance,target_fraction=fraction), indent=2))
                rows.append(row)
    finally:
        os.chdir(original_dir)
    groups = []
    for variance, fraction in settings:
        matching = [r for r in rows if r['variance']==variance and r['target_fraction']==fraction]
        valid = [r for r in matching if r['estimate'] is not None]
        groups.append(dict(variance=variance,target_fraction=fraction,runs=len(matching),valid=len(valid),
            mean=float(np.mean([r['estimate'] for r in valid])) if valid else None,
            median=float(np.median([r['estimate'] for r in valid])) if valid else None,
            minimum=min(r['estimate'] for r in valid) if valid else None,
            maximum=max(r['estimate'] for r in valid) if valid else None,
            mae=float(np.mean([abs(r['estimate']-truth) for r in valid])) if valid else None,
            zero_weights=sum(r['weights_zero'] for r in valid),
            per_seed=[dict(seed=r['seed'],estimate=r['estimate'],weight_ess=r['weight_ess'],
                largest_failure_weight=r['largest_failure_weight'],
                largest_contribution_fraction=r['largest_contribution_fraction']) for r in matching]))
    report = dict(schema_version=1,algorithm='repository_ACS',evidence_scope='known_answer_math_no_xyce',
        truth=truth,problem='x ~ N(0,I18), failure iff x[0]>1', budget=budget,seeds=seeds,
        initial_batch=4,initial_failures=1,estimation_batch=1,
        internal_nominal_fraction=0.,effective_target_fraction='same as explicit target_fraction',
        source=source,source_fingerprints=dependencies,groups=groups,rows=rows,
        target_interface='A batch-vector adapter is used explicitly because native norm_dist squeezes one-row density.')
    report['source_unchanged']=all(_sha(root/name)==value for name,value in dependencies.items())
    (output/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    if all(r['estimate'] is not None for r in rows):
        replay = audit_saved_math(output)
        report['density_replay']=dict(path=str(output/'independent_density_replay.json'),
            all_passed=replay['all_passed'],precision_warning_cases=replay['precision_warning_cases'])
        center_audit=audit_centers(output)
        report['center_accumulation_audit']=dict(path=str(output/'center_and_accumulation_audit.json'),
            cases=len(center_audit['cases']))
        (output/'report.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    return report


def audit_centers(output):
    """Replay ACS mixture proportions and cumulative counts from recorded data."""
    import numpy as np
    output=Path(output)
    report=json.loads((output/'report.json').read_text())
    cases=[]
    for row in report['rows']:
        directory=Path(row['records'])
        proposals=json.loads((directory/'proposals.json').read_text())
        initial=np.asarray(json.loads((directory/'initialization.json').read_text())['selected'])
        batches=[];draw_rows=[]
        count=0;contribution=0.;weight_mass=0.;maximum_error=0.;largest_log_weight=-math.inf
        for i,(filename,proposal) in enumerate(zip(sorted(directory.glob('estimation_*.npz')),proposals)):
            with np.load(filename,allow_pickle=False) as record:
                log_weights=record['log_f']-record['log_g']
                weights=np.exp(log_weights)
                count+=len(weights)
                contribution+=float((weights*record['indicator']).sum())
                weight_mass+=float(weights.sum())
                largest_log_weight=max(largest_log_weight,float(log_weights.max()))
                for j,weight in enumerate(weights):
                    draw_rows.append(dict(batch=i,draw=j,estimation_index=count-len(weights)+j+1,
                        parameters_file=filename.name,parameters_row=j,
                        failure=bool(record['indicator'][j]),measurement=float(record['delays'][j]),
                        log_target=float(record['log_f'][j]),log_proposal=float(record['log_g'][j]),
                        log_weight=float(log_weights[j]),weight=float(weight),
                        weighted_failure_contribution=float(weight) if record['indicator'][j] else 0.,
                        batch_denominator=len(weights),cumulative_denominator=count))
            means=np.asarray(proposal['means']);proportions=np.asarray(proposal['weights'])
            log_f=-.5*(18*math.log(2*math.pi)+np.sum(means**2,axis=1))
            expected=np.exp(log_f-np.logaddexp.reduce(log_f))
            error=float(np.max(np.abs(expected-proportions)))
            maximum_error=max(maximum_error,error)
            batches.append(dict(batch=i,formal_draws_cumulative=count,
                pooled_pfail=contribution/count,mean_weight=weight_mass/count,
                component_count=len(means),component_weights_sum=float(proportions.sum()),
                component_weights_zero=int((proportions==0).sum()),
                component_weight_replay_max_error=error,
                weighted_center_radius=float(np.sum(proportions*np.linalg.norm(means,axis=1)))))
        centers=np.asarray(proposals[-1]['means']);proportions=np.asarray(proposals[-1]['weights'])
        cases.append(dict(seed=row['seed'],variance=row['variance'],target_fraction=row['target_fraction'],
            original_estimate=row['estimate'],arithmetic_replay_error=abs(row['estimate']-contribution/count),
            initial_radius=row['initial_standardized_radius'],final_component_count=len(centers),
            final_component_weight_ess=float(1/np.sum(proportions**2)),
            max_displacement_from_initial=float(np.linalg.norm(centers-initial,axis=1).max()),
            final_center_radius_min=float(np.linalg.norm(centers,axis=1).min()),
            final_center_radius_max=float(np.linalg.norm(centers,axis=1).max()),
            max_component_weight_replay_error=maximum_error,
            mean_sample_weight=weight_mass/count,max_sample_weight=math.exp(largest_log_weight)))
        (directory/'batch_audit.json').write_text(json.dumps(batches,indent=2,allow_nan=False))
        with (directory/'estimation_weights.csv').open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(draw_rows[0]))
            writer.writeheader();writer.writerows(draw_rows)
    result=dict(schema_version=1,evidence_scope='mathematical_center_and_accumulation_replay',cases=cases)
    (output/'center_and_accumulation_audit.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    return result


def coordinate_scale_check(archive, initialization):
    """Map a fixed mathematical z into server physical coordinates, no oracle."""
    archive=Path(archive);initialization=Path(initialization)
    with tarfile.open(archive) as stream:
        summary=None;member_name=None
        for member in stream.getmembers():
            if member.isfile() and member.name.endswith('/run_summary.json'):
                candidate=json.load(stream.extractfile(member))
                if candidate.get('algorithm')=='repository_ACS_configured_proposal':
                    summary=candidate;member_name=member.name;break
    if summary is None:raise ValueError('No ACS summary supplies physical parameter coordinates')
    z=json.loads(initialization.read_text())['selected']
    means=summary['nominal_parameters'];sigma=[abs(x)*summary['relative_std'] for x in means]
    if len(z)!=len(means) or not all(s>0 and math.isfinite(s) for s in sigma):
        raise ValueError('Standardized point and physical target dimensions must agree with positive sigma')
    proposal=summary['research']['estimator']['proposal']
    variance=proposal['legacy_variance'];width=math.sqrt(variance)
    center=[m+s*v for m,s,v in zip(means,sigma,z)]
    names=summary['bitcell_parameter_order']
    log_p=-.5*(len(z)*math.log(2*math.pi)+sum(v*v for v in z))-sum(math.log(s) for s in sigma)
    log_q_legacy=-.5*len(z)*math.log(2*math.pi*variance)
    log_q_diagonal=-.5*len(z)*math.log(2*math.pi)-sum(math.log(s) for s in sigma)
    standardized_log_p=-.5*(len(z)*math.log(2*math.pi)+sum(v*v for v in z))
    standardized_unit_log_q=-.5*len(z)*math.log(2*math.pi)
    standardized_legacy_log_q=-.5*len(z)*math.log(2*math.pi*variance)
    return dict(schema_version=1,evidence_scope='deterministic_coordinate_check_no_oracle',
        archive_sha256=_sha(archive),summary_source=member_name,
        point_source=str(initialization.resolve()),point_source_sha256=_sha(initialization),
        point_policy='Same fixed z from the known-answer exercise; not the server selected failure point',
        standardized_point=z,physical_point=center,
        positive_u0_normalization='Target means/sigma=20 for u0; normalizer differs from 1 by ~1e-89 and is negligible here',
        dimensions=[dict(parameter=name,nominal=m,target_sigma=s,legacy_proposal_sigma=width,
            legacy_relative_width=width/s,target_diagonal_relative_width=1.,
            legacy_standardized_variance=variance/(s*s)) for name,m,s in zip(names,means,sigma)],
        log_weight_at_center_physical_legacy=log_p-log_q_legacy,
        log_weight_at_center_physical_target_diagonal=log_p-log_q_diagonal,
        log_weight_at_center_standardized_unit_proposal=standardized_log_p-standardized_unit_log_q,
        log_weight_at_center_standardized_legacy=standardized_log_p-standardized_legacy_log_q,
        diagonal_coordinate_log_weight_error=abs((log_p-log_q_diagonal)-(standardized_log_p-standardized_unit_log_q)),
        conclusion='Identical numeric variance in physical coordinates and standardized coordinates gives different relative widths. Target-diagonal mapping preserves the density ratio.')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    mathematical=sub.add_parser('math')
    mathematical.add_argument('--output',type=Path,required=True)
    mathematical.add_argument('--seeds',type=int,default=8)
    mathematical.add_argument('--budget',type=int,default=256)
    archive=sub.add_parser('archive')
    archive.add_argument('--archive',type=Path,required=True)
    archive.add_argument('--output',type=Path,required=True)
    coordinates=sub.add_parser('coordinates')
    coordinates.add_argument('--archive',type=Path,required=True)
    coordinates.add_argument('--initialization',type=Path,required=True)
    coordinates.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    if args.command=='math':
        result=run_math(args.output,range(args.seeds),args.budget)
    else:
        if args.output.exists():raise FileExistsError('Existing audit outputs are preserved')
        result=(audit_archive(args.archive) if args.command=='archive'
                else coordinate_scale_check(args.archive,args.initialization))
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({k:result[k] for k in ['evidence_scope','groups','mean_pfail','summary_arithmetic_agrees','density_replay'] if k in result},indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
