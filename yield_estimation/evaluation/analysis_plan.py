"""Plan-derived run identities and pinned offline reference reports."""
import hashlib
import json
from pathlib import Path

from .outcomes import MeasurementRule


def run_location(experiment,profile,seed):
    if experiment.get('layout')=='runs_v2':
        return Path('runs')/profile['id']/profile['algorithm']/f'seed_{seed}'/'data'
    return Path(profile['id'])/f'seed_{seed}'/profile['algorithm']


def planned_trials(experiment):
    pairs = [(profile, seed) for profile in experiment['estimators'] for seed in experiment['seeds']]
    if experiment.get('execution', {}).get('order') == 'seed_major':
        pairs = [(profile, seed) for seed in experiment['seeds'] for profile in experiment['estimators']]
    for profile, seed in pairs:
        estimator = profile['id']
        relative = run_location(experiment,profile,seed)
        yield dict(estimator=estimator, seed=seed, run=relative.as_posix()), profile


def analysis_manifest(experiment, experiment_file, reference_runs):
    group = dict(id='experiment', runs=[entry for entry, _ in planned_trials(experiment)])
    references = []
    for name in reference_runs:
        directory = Path(name).resolve()
        raw = (directory / 'run_summary.json').read_bytes()
        seed = json.loads(raw).get('seed')
        if type(seed) is not int or seed in experiment['seeds']:
            raise ValueError('Reference seeds must be disjoint from the planned seeds')
        references.append(dict(run=str(directory), sha256=hashlib.sha256(raw).hexdigest(), seed=seed))
    if references:
        if len({ref['seed'] for ref in references}) != len(references):
            raise ValueError('Reference seeds must be distinct')
        group['reference_runs'] = references
    plan = dict(experiment=experiment_file.name, experiment_sha256=hashlib.sha256(experiment_file.read_bytes()).hexdigest(),
                reference_runs=references)
    plan_file = experiment_file.with_name('analysis_plan.json')
    plan_file.write_text(json.dumps(plan, indent=2) + '\n', encoding='utf-8')
    return dict(schema_version=1, groups=[group],
                execution_plan=dict(path=plan_file.name, sha256=hashlib.sha256(plan_file.read_bytes()).hexdigest()))


def load_planned_trials(manifest, base):
    if 'execution_plan' not in manifest:
        return {}
    frozen = manifest['execution_plan']
    raw = (base / frozen['path']).read_bytes()
    if hashlib.sha256(raw).hexdigest() != frozen['sha256']:
        raise ValueError('Frozen execution plan SHA-256 mismatch')
    plan = json.loads(raw)
    config_raw = (base / plan['experiment']).read_bytes()
    if hashlib.sha256(config_raw).hexdigest() != plan['experiment_sha256']:
        raise ValueError('Frozen experiment SHA-256 mismatch')
    experiment = json.loads(config_raw)
    groups = manifest['groups']
    if len(groups) != 1:
        raise ValueError('A frozen execution plan defines one analysis group')
    group, = groups

    def identity(entry):
        return entry['estimator'], entry['seed'], (base / entry['run']).resolve()

    planned = list(planned_trials(experiment))
    if [identity(entry) for entry in group['runs']] != [identity(entry) for entry, _ in planned]:
        raise ValueError('Analysis runs differ from frozen execution plan: missing, added, relocated or reordered run')
    if group.get('reference_runs', []) != plan['reference_runs']:
        raise ValueError('Analysis reference selection differs from frozen execution plan')
    shared = experiment['experiment']
    circuit = shared['circuit']
    rule = MeasurementRule(circuit['operation'], shared)
    target = dict(case=shared['case'], resolved_circuit=circuit, operation=circuit['operation'],
                  target=circuit['target'], relative_std=shared['relative_std'], u0_positive=shared['u0_positive'],
                  measurement=rule.metric, failure_operator=rule.operator, outcome_rule_version=rule.version,
                  threshold_field=rule.threshold_key, threshold=rule.threshold_value)
    if experiment.get('backend',{}).get('kind')=='predicted_snm':
        target.update(model_sha256=experiment['backend']['sha256'],
                      sampling_source='predicted_snm',prediction_spec_sha256=experiment['backend']['spec_sha256'])
    return {(entry['estimator'], entry['seed']): dict(profile=profile, target=target, budget=experiment['budget_per_algorithm'],
             budget_protocol=experiment['budget_unit'], xyce_cap=0 if experiment.get('backend',{}).get('kind')=='predicted_snm' else experiment['budget_per_algorithm'],
             draw_cap=experiment['max_algorithm_draws'], estimation_cap=profile.get('estimation_draws'), execution=experiment.get('execution'))
            for entry, profile in planned}
