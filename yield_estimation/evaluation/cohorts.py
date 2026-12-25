"""Shared, dependency-free cohort key for native analysis and legacy views."""
import json

BUDGET_FIELDS = ('budget_protocol','budget','draw_cap','xyce_cap','estimation_cap','time_limit_s',
                 'legacy_budget_basis')


def signature(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def run_key(row):
    planned = row.get('planned')
    if planned is not None:
        budget = {key: planned.get(key) for key in BUDGET_FIELDS}
        if planned.get('execution'):
            budget.update(time_limit_s=planned['execution']['task_timeout_seconds'],
                          execution_limits=planned['execution'])
        strategy = {'estimator_profile': planned['profile']}
        target = 'different' if row['target_status']=='different' else 'planned_target'
    else:
        budget = {key:row['cost'].get(key) for key in BUDGET_FIELDS}
        strategy = row['strategy']
        target = row['target_status']
    return row['estimator'], target, signature(budget), signature(strategy)


def method_key(method):
    return (method['estimator'], method['target_cohort'], signature(method['budget_tier']),
            signature(method['strategy']))
