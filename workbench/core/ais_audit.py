"""Read-only AIS evidence audit and a deterministic, known-answer math exercise.

No circuit generator or Xyce is called. The repository AIS source is not edited.
Heavy numerical dependencies are imported only by the mathematical exercise.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import tarfile


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _close(a, b):
    return math.isclose(float(a), float(b), rel_tol=1e-10, abs_tol=1e-300)


def audit_server_archive(archive):
    """Check reported AIS results without pretending absent raw records exist."""
    archive = Path(archive)
    rows = []
    with tarfile.open(archive) as stream:
        members = [m for m in stream.getmembers() if m.isfile()]
        names = [m.name for m in members]
        for member in members:
            if not member.name.endswith('/run_summary.json'):
                continue
            if member.size > 8 * 1024 * 1024:
                raise ValueError('Run summary exceeds the audit size limit')
            summary = json.load(stream.extractfile(member))
            if summary.get('algorithm') != 'repository_AIS_configured_proposal':
                continue
            diagnostics = summary.get('diagnostics', {})
            sampling = summary.get('sampling_diagnostics', {})
            estimate = summary.get('pfail_estimate')
            original = (summary.get('original_estimate') or {}).get('pfail')
            log10 = summary.get('log10_pfail')
            profile = summary.get('research', {}).get('estimator', {})
            proposal = profile.get('proposal', {})
            phase = summary.get('phase_samples', {})
            requested = summary.get('algorithm_requested_samples')
            returned = summary.get('simulator_returned_samples')
            submitted = summary.get('simulator_submitted_samples')
            count = diagnostics.get('estimation_draws_evaluated')
            prefix = member.name.rsplit('/', 1)[0] + '/'
            present = [n[len(prefix):] for n in names if n.startswith(prefix)]
            missing = []
            for label, predicate in [
                ('initialization.json', lambda n: n == 'initialization.json'),
                ('estimation_draws.csv', lambda n: n == 'estimation_draws.csv'),
                ('estimation_*.npz', lambda n: n.startswith('estimation_') and n.endswith('.npz')),
                ('batch parameters', lambda n: n.endswith('samples.npy')),
            ]:
                if not any(predicate(n) for n in present):
                    missing.append(label)
            numeric = isinstance(estimate, (int, float)) and not isinstance(estimate, bool) and math.isfinite(estimate) and estimate > 0
            agreement = numeric and original is not None and log10 is not None and _close(estimate, original) and _close(estimate, 10 ** log10)
            accounting = (type(requested) is int and requested == submitted == returned
                          and sum(phase.values()) == requested
                          and count == phase.get('estimation'))
            rows.append(dict(
                seed=summary.get('seed'), source=member.name,
                git_revision=summary.get('git_revision'), status=summary.get('status'),
                estimate=estimate, log10_pfail=log10, original_estimate=original,
                summary_arithmetic_agrees=bool(agreement),
                accounting_agrees=bool(accounting),
                numeric_status=diagnostics.get('numeric_status'),
                requested=requested, returned=returned, formal_count=count, phase_samples=phase,
                reported_margin_failures_all_phases=summary.get('margin_failures'),
                log10_mean_weight=sampling.get('log10_mean_weight'),
                weight_ess=sampling.get('weight_ess'),
                warnings=sampling.get('warnings', []),
                FOM=(summary.get('original_estimate') or {}).get('FOM'),
                initial_failures=profile.get('initial_failures'),
                initial_pool=profile.get('initial_pool'),
                proposal=proposal, missing_raw_evidence=missing,
            ))
    if not rows:
        raise ValueError('No repository AIS summaries were found in the archive')
    rows.sort(key=lambda row: row['seed'])
    count = len(rows)
    valid_values = [row['estimate'] for row in rows
                    if isinstance(row['estimate'], (int, float)) and math.isfinite(row['estimate'])]
    mean = sum(valid_values) / len(valid_values) if valid_values else None
    report = dict(
        schema_version=1, evidence_scope='server_summary_only',
        archive=str(archive.resolve()), archive_sha256=_sha(archive),
        ais_runs=count, ais_requested=sum(row['requested'] for row in rows),
        ais_formal=sum(row['formal_count'] for row in rows),
        available_estimates=len(valid_values),
        mean_pfail=mean, mean_pfail_percent=100 * mean if mean is not None else None,
        checks=[
            dict(id='summary_arithmetic', status='pass' if all(r['summary_arithmetic_agrees'] for r in rows) else 'fail',
                 detail='核对摘要中的原式、对数式和线性估计。逐条密度的独立重算需要原始记录。'),
            dict(id='sample_accounting', status='pass' if all(r['accounting_agrees'] for r in rows) else 'fail',
                 detail='核对提交、返回、阶段消耗和正式分母。'),
            dict(id='reported_underflow', status='pass' if all(r['numeric_status'] == 'representable' for r in rows) else 'review',
                 detail='记录的最终估计均可用浮点数表示；逐条是否下溢需要原始密度。'),
            dict(id='raw_density_replay', status='insufficient_evidence' if any(r['missing_raw_evidence'] for r in rows) else 'not_run',
                 detail='缺少初始化、参数和逐批抽样密度时，无法定位选中中心及其后续轨迹。'),
        ],
        next_step='按同一已运行种子补取初始化、逐条参数、逐批分布快照和测量，再检查中心、宽度及权重。',
        rows=rows,
    )
    return report


def run_math_audit(output, seeds=range(8), budget=256):
    """Run the unchanged AIS class on x~N(0,I18), failure iff x[0]>1.

    Three groups differ first by proposal variance, then by target mixture only.
    Instrumentation captures the proposal and request records; it changes no
    center-selection rule, simulation budget, labels or AIS accumulation.
    """
    import contextlib
    import io
    import os
    import numpy as np
    import torch
    from scipy.special import logsumexp
    from scipy.stats import norm
    from yield_estimation.model_lib.AIS import AIS
    from yield_estimation.model_lib._recorded_algorithm import AlgorithmBudgetReached
    from yield_estimation.tool.Distribution.normal_v1 import norm_dist
    from yield_estimation.tool.Distribution.defensive_mixture import DefensiveMixture
    from yield_estimation.evaluation.mnis_run import sampling_diagnostics

    if type(budget) is not int or budget < 16:
        raise ValueError('The mathematical exercise requires an integer budget >=16')
    seeds = list(seeds)
    if not seeds or len(set(seeds)) != len(seeds) or any(type(s) is not int for s in seeds):
        raise ValueError('Seeds must be nonempty unique integers')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    source = Path(__file__).resolve().parents[2] / 'yield_estimation/model_lib/AIS.py'
    source_sha = _sha(source)
    original_dir = Path.cwd()
    torch.set_num_threads(1)
    rows = []

    class MathematicalOracle:
        def run_mc_simulation(self, **kwargs):
            return kwargs['vars'][:, 0].reshape(-1, 1), None, None, None

    try:
        for variance, fraction in [(1e-5, 0), (1., 0), (1., .5)]:
            for seed in seeds:
                directory = output / f'seed{seed}_var{variance}_mix{fraction}'
                directory.mkdir()
                os.chdir(directory)
                target = norm_dist(np.zeros(18), np.eye(18))
                algorithm = AIS(target, MathematicalOracle(), 1, False, 18,
                    g_cal_num=variance, initial_failed_data_num=1,
                    num_generate_each_norm=1, sample_num_each_sphere=4, seed=seed,
                    initialization_bounds=np.vstack([3*np.ones(18), -3*np.ones(18)]))
                algorithm.indicator = lambda y: np.asarray(y) > 1
                algorithm.save_result = lambda *args, **kwargs: None
                proposals = []
                construct = algorithm._construct_mixture_norm

                def capture(*args, **kwargs):
                    proposal = construct(*args, **kwargs)
                    proposals.append(dict(
                        means=np.asarray(kwargs['minnorm_point']).tolist(),
                        weights=np.asarray(kwargs['betas']).tolist(),
                        variances=proposal.model.var.detach().numpy()[0].tolist(),
                        target_fraction=fraction,
                    ))
                    return proposal

                algorithm._construct_mixture_norm = capture
                if fraction:
                    algorithm._research_proposal = lambda q: DefensiveMixture(target, q, fraction, 18)
                with contextlib.redirect_stdout(io.StringIO()):
                    try:
                        algorithm.start_estimate(budget, strict_budget=True)
                    except AlgorithmBudgetReached:
                        pass
                records = algorithm.estimation_records
                logs = np.concatenate([r['log_f'] - r['log_g'] for r in records])
                labels = np.concatenate([r['indicator'] for r in records])
                contributions = logs[labels]
                independent = float(np.exp(logsumexp(contributions)-np.log(len(logs)))) if len(contributions) else 0.
                diagnostics = sampling_diagnostics(records)
                request_paths = []
                for index, record in enumerate(algorithm.request_records):
                    filename = directory / f'request_{index:04d}.npz'
                    np.savez(filename, **record)
                    request_paths.append(str(filename))
                for index, record in enumerate(records):
                    np.savez(directory / f'estimation_{index:04d}.npz', **record)
                (directory / 'proposals.json').write_text(json.dumps(proposals, indent=2))
                initialization = [r for r in algorithm.request_records if r['phase'] == 'initialization']
                candidates = np.vstack([r['samples'] for r in initialization])
                failures = candidates[:, 0] > 1
                selected = candidates[np.flatnonzero(failures)[0]]
                initial = dict(parameters=candidates.tolist(), failures=failures.tolist(),
                    selected=selected.tolist(), selected_standardized_radius=float(np.linalg.norm(selected)),
                    selection='first_discovered_failure', original_source_sha256=source_sha)
                (directory / 'initialization.json').write_text(json.dumps(initial, indent=2))
                item = dict(seed=seed, variance=variance, target_fraction=fraction,
                    actual=algorithm.submitted_samples, formal=len(logs), failures=int(labels.sum()),
                    estimate=float(algorithm.last_estimate['pfail']), independent=independent,
                    weights_zero=int((np.exp(logs)==0).sum()), max_logweight=float(logs.max()),
                    min_logweight=float(logs.min()), mean_weight=10**diagnostics['log10_mean_weight'],
                    ess=diagnostics['weight_ess'], initial_standardized_radius=float(np.linalg.norm(selected)),
                    final_standardized_radius=float(np.linalg.norm(proposals[-1]['means'][0])),
                    original_source_sha256=source_sha, records=str(directory))
                (directory / 'summary.json').write_text(json.dumps(item, indent=2))
                rows.append(item)
    finally:
        os.chdir(original_dir)
    truth = float(norm.sf(1))
    groups = []
    for variance, fraction in [(1e-5, 0), (1., 0), (1., .5)]:
        selected = [r for r in rows if r['variance'] == variance and r['target_fraction'] == fraction]
        groups.append(dict(variance=variance, target_fraction=fraction,
            mean=float(np.mean([r['estimate'] for r in selected])),
            mae=float(np.mean([abs(r['estimate']-truth) for r in selected])),
            zero_weights=sum(r['weights_zero'] for r in selected),
            max_replay_error=max(abs(r['estimate']-r['independent']) for r in selected)))
    report = dict(schema_version=1, evidence_scope='known_answer_math_no_xyce',
        problem='x ~ N(0,I18); failure iff x[0] > 1', truth=truth, budget=budget, seeds=seeds,
        original_ais_source_sha256=source_sha, groups=groups, rows=rows,
        interpretation='单一失效区域中已重现严重低估，并逐条核对了原式。该数学题采用标准高斯坐标，不替代服务器电路证据。')
    if _sha(source) != source_sha:
        raise RuntimeError('Original AIS source changed during the exercise')
    (output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    replay = audit_saved_math(output)
    report['independent_density_replay'] = dict(
        path=str(output / 'independent_density_replay.json'),
        all_passed=replay['all_passed'], precision_warning_cases=replay['precision_warning_cases'],
        log_density_absolute_tolerance=replay['log_density_absolute_tolerance'],
        estimate_relative_tolerance=replay['estimate_relative_tolerance'])
    (output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    return report


def audit_saved_math(output):
    """Independently rebuild diagonal-mixture densities from saved snapshots."""
    import numpy as np
    output = Path(output)
    report = json.loads((output / 'report.json').read_text())
    audits = []
    for row in report['rows']:
        directory = Path(row['records'])
        proposals = json.loads((directory / 'proposals.json').read_text())
        batches = sorted(directory.glob('estimation_*.npz'))
        if len(proposals) != len(batches):
            raise ValueError('Proposal snapshot and estimation batch counts differ')
        maximum_p_error = maximum_q_error = 0.
        contribution_logs = []
        formal = 0
        for filename, proposal in zip(batches, proposals):
            with np.load(filename, allow_pickle=False) as record:
                samples = record['samples']
                dimension = samples.shape[1]
                log_p = -.5 * (dimension * math.log(2*math.pi) + np.sum(samples**2, axis=1))
                centers = np.asarray(proposal['means'])
                variances = np.asarray(proposal['variances'])
                weights = np.asarray(proposal['weights'])
                components = np.log(weights)[None, :] - .5 * (
                    dimension * math.log(2*math.pi) + np.log(variances).sum(axis=1)[None, :]
                    + (((samples[:, None, :] - centers[None, :, :])**2) / variances[None, :, :]).sum(axis=2))
                log_q = np.logaddexp.reduce(components, axis=1)
                fraction = proposal['target_fraction']
                if fraction:
                    log_q = np.logaddexp(math.log(fraction)+log_p, math.log1p(-fraction)+log_q)
                maximum_p_error = max(maximum_p_error, float(np.max(np.abs(log_p-record['log_f']))))
                maximum_q_error = max(maximum_q_error, float(np.max(np.abs(log_q-record['log_g']))))
                labels = samples[:, 0] > 1
                if not np.array_equal(labels, record['indicator']):
                    raise ValueError('Saved mathematical labels disagree with x[0]>1')
                contribution_logs.extend((log_p-log_q)[labels].tolist())
                formal += len(samples)
        recomputed = (float(np.exp(np.logaddexp.reduce(contribution_logs)-math.log(formal)))
                      if contribution_logs else 0.)
        strict = maximum_p_error < 1e-9 and maximum_q_error < 1e-9 and _close(recomputed, row['estimate'])
        # Legacy scalar covariance is constructed with float32 torch.ones.
        # Keep its roundoff visible; the declared tolerance is not exact equality.
        passed = maximum_p_error < 1e-9 and maximum_q_error < 1e-5 and math.isclose(
            recomputed, row['estimate'], rel_tol=1e-5, abs_tol=1e-300)
        audits.append(dict(seed=row['seed'], variance=row['variance'], target_fraction=row['target_fraction'],
            formal=formal, max_log_target_error=maximum_p_error, max_log_proposal_error=maximum_q_error,
            density_recomputed_estimate=recomputed, original_estimate=row['estimate'],
            strict_agreement=strict, precision_warning=bool(passed and not strict), passed=passed))
    result = dict(schema_version=1, evidence_scope='independent_math_density_replay',
        log_density_absolute_tolerance=1e-5, estimate_relative_tolerance=1e-5,
        strict_log_tolerance=1e-9, cases=len(audits),
        precision_warning_cases=sum(a['precision_warning'] for a in audits),
        all_passed=all(a['passed'] for a in audits), rows=audits)
    (output / 'independent_density_replay.json').write_text(json.dumps(result, indent=2, allow_nan=False))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    archive = sub.add_parser('archive')
    archive.add_argument('--archive', type=Path, required=True)
    archive.add_argument('--output', type=Path, required=True)
    mathematical = sub.add_parser('math')
    mathematical.add_argument('--output', type=Path, required=True)
    mathematical.add_argument('--seeds', type=int, default=8)
    mathematical.add_argument('--budget', type=int, default=256)
    arguments = parser.parse_args(argv)
    if arguments.command == 'archive':
        if arguments.output.exists():
            raise FileExistsError('Use a new audit output; existing results are preserved')
        report = audit_server_archive(arguments.archive)
        arguments.output.parent.mkdir(parents=True, exist_ok=True)
        arguments.output.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')
    else:
        report = run_math_audit(arguments.output, range(arguments.seeds), arguments.budget)
    print(json.dumps({k: report[k] for k in ('evidence_scope', 'ais_runs', 'mean_pfail', 'truth', 'groups') if k in report}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
