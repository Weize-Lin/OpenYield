"""Current algorithm parameters. Each implementation owns its default values.

Historical explicit profiles remain readable through research_settings.py.
The current input is algorithm + configuration_name + parameters.
"""
from copy import deepcopy
import importlib
import json
import math


def normalize_parameters(name, parameters):
    if name not in ('mc', 'mnis', 'ais', 'acs', 'hscs', 'efial', 'fusis', 'opt'):
        raise ValueError('Choose mc, mnis, ais, acs, hscs, efial, fusis or opt')
    module = importlib.import_module('yield_estimation.model_lib.' + name.upper())
    defaults = deepcopy(module.DEFAULT_PARAMETERS)
    if name in ('efial','fusis','opt'):return module.normalize_parameters(parameters)
    if not isinstance(parameters, dict):
        raise ValueError('parameters must be an object')
    unknown = set(parameters) - set(defaults)
    if unknown:
        raise ValueError(f'Unknown {name} parameters: {sorted(unknown)}')
    values = dict(defaults, **parameters)
    for key, value in values.items():
        default = defaults[key]
        if isinstance(default, int):
            if type(value) is not int or value < 1:
                raise ValueError(f'{name}.{key} must be a positive integer')
        elif isinstance(default, float):
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f'{name}.{key} must be a finite number')
            if key in ('center_blend', 'target_fraction'):
                if not 0 <= value <= 1 or (key == 'target_fraction' and value == 1):
                    raise ValueError(f'{name}.{key} is outside its allowed interval')
            elif key == 'pilot_fraction':
                if not 0 < value < 1:
                    raise ValueError('mnis.pilot_fraction must be between zero and one')
            elif value <= 0:
                raise ValueError(f'{name}.{key} must be positive')
    if name in ('ais', 'acs', 'hscs'):
        # Reuse the existing validation of sphere schedules, quotas and search tolerances.
        from yield_estimation.model_lib.paper_settings import normalize_paper_settings
        normalize_paper_settings(name, execution_settings(name, values))
    return values


def execution_settings(name, parameters):
    """Adapt to the existing production loops; not a user-selectable method layer."""
    settings = deepcopy(parameters)
    if name == 'mnis':
        settings.update(search_rule='target_pilot', formal_batch=settings['batch_size'])
    elif name == 'ais':
        settings.update(method='r_mixture', formal_batch=settings['centers'] * settings['gaussian_per_center']
                        + settings['target_per_round'])
    elif name == 'acs':
        settings.update(method='balanced_mixture', formal_batch=settings['gaussian_per_round']
                        + settings['target_per_round'])
    elif name in ('efial','fusis','opt'):
        settings['formal_batch']=settings['batch_size']
    return settings


def current_profile(profile, budget):
    """Resolve once, save defaults explicitly, and validate subsequent frozen replays."""
    name = profile['algorithm']
    allowed = {'id', 'algorithm', 'configuration_name', 'parameters', 'mode', 'paper_settings',
               'initial_batch', 'initial_failures', 'estimation_batch'}
    unknown = set(profile) - allowed
    if unknown:
        raise ValueError(f'Current {name} configuration does not accept {sorted(unknown)}')
    label = profile.get('configuration_name', profile['id'])
    if not isinstance(label, str) or not label.strip() or len(label) > 120:
        raise ValueError('configuration_name must contain 1 to 120 characters')
    parameters = normalize_parameters(name, profile.get('parameters', {}))
    result = dict(id=profile['id'], algorithm=name, configuration_name=label,
                  parameters=parameters, mode='reference' if name == 'mc' else 'variant')
    if name != 'mc':
        settings = execution_settings(name, parameters)
        result.update(paper_settings=settings,
                      initial_batch=settings.get('pilot_batch_size',settings.get('sphere_batch', settings.get('batch_size'))),
                      initial_failures=settings.get('centers', 1),
                      estimation_batch=settings['formal_batch'])
    for key in ('mode', 'paper_settings', 'initial_batch', 'initial_failures', 'estimation_batch'):
        if key in profile and profile[key] != result.get(key):
            raise ValueError(f'Frozen {name} {key} conflicts with resolved parameters')
    if name == 'mnis':
        if budget < 2:
            raise ValueError('MNIS requires at least two total samples')
        pilot_count = min(budget - 1, max(1, int(round(budget * parameters['pilot_fraction']))))
        remaining = budget - pilot_count
        if remaining == 1 and round(remaining * parameters['target_fraction']) == 1:
            raise ValueError('MNIS formal quota needs a Gaussian sample; increase budget or reduce target_fraction')
    return result


def report_lines(summary):
    """Explain the actual current run rather than the archived diagnostic settings."""
    parameters = summary['resolved_parameters']
    lines = [f"# {summary['display_name']}", "",
             f"状态：{summary['status']}；失效概率估计：{summary['pfail_estimate']}", "",
             f"实际请求：{summary['algorithm_requested_samples']}；分阶段：{summary['phase_samples']}",
             f"正式样本：{summary['diagnostics']['estimation_draws_evaluated']}",
             "", "## 实际配置", "", "```json",
             json.dumps(parameters, ensure_ascii=False, indent=2), "```", ""]
    if summary.get('algorithm_internal_model') is not None:
        lines += [f"目标工艺先导：{summary['diagnostics']['pilot_draws_evaluated']}；正式样本：{summary['formal_samples']}；共同贡献分母：{summary['contributing_samples']}。",
                  '先导与正式贡献各计一次；每轮分布冻结后计算密度，再更新模型。训练和内部预测成本另记。']
    elif 'pilot_fraction' in parameters:
        lines += [f"先导样本：{summary['diagnostics']['pilot_draws_evaluated']}；"
                  f"最终贡献分母：{summary['contributing_samples']}；"
                  f"正式样本中来自目标工艺：{summary['target_mixture_draws']}。",
                  "先导每条贡献为0或1；正式样本按实际完整混合分布计算f/g。完整正式配额结束后输出估计。"]
    else:
        lines += ["初始化、复测和搜索计入预算；正式样本按产生它们的当轮混合分布计算f/g。"]
    lines += ["", "run_config.json保存本次完整配置；estimation_*.npz保存参数、测量、阶段和密度；"
              "paper_trace.jsonl保存选点和更新过程。"]
    if summary.get('algorithm_internal_model') is not None:
        lines += ["", "## 算法内部模型", json.dumps(summary['algorithm_internal_model'],ensure_ascii=False,indent=2)]
    if parameters.get('surrogate_backend'):
        lines += ["FUSIS使用软概率名义稳态目标与有限MH链；未宣称链样本是精确独立抽样。独立验证留出不参与拟合。"]
    return lines
