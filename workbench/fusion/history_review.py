"""Build a read-only projection alongside untouched past analyses."""
from collections import Counter, defaultdict
from yield_estimation.evaluation.cohorts import method_key, run_key

COUNT_FIELDS = ('algorithm_requests','xyce_submitted','xyce_returned','formal_draws')


def cost_coverage(runs, planned):
    result={}
    for key in COUNT_FIELDS:
        values=[(r.get('cost') or {}).get(key) for r in runs]
        known=[v for v in values if type(v) is int and v>=0]
        result[key]=dict(value=sum(known) if known else None, covered=len(known),
                         planned=planned, complete=bool(known) and len(known)==planned,
                         source='runs[].cost.'+key)
    return result


def method_review(method, indexes, rows):
    n=method.get('total_runs')
    matched=[rows[i] for i in indexes]
    reasons=[]
    if not indexes or len(indexes)!=n or type(n) is not int:
        reasons.append('策略或预算与原表无法唯一对应')
        matched=[]
        indexes=[]
    seeds=[r.get('seed') for r in matched]
    if len(seeds)!=len(set(seeds)) or None in seeds:
        reasons.append('种子缺失或重复')
    if method.get('no_estimate_runs'):
        reasons.append('部分轮次没有可用估计')
    if method.get('errors_with_unverified_or_different_source'):
        reasons.append('参考与实验的来源未完全对齐')
    costs=cost_coverage(matched,n)
    requests=costs['algorithm_requests']
    if not requests['complete']:
        reasons.append('查询成本未完整记录')
    if method.get('known_query_cost_runs') is not None and (
        method['known_query_cost_runs']!=requests['covered'] or
        (requests['covered'] and method.get('total_parameter_queries')!=requests['value'])):
        reasons.append('原汇总与逐轮请求数冲突')
    return dict(indexes=indexes, costs=costs, issues=reasons, estimator=method.get('estimator'))


def review_group(group, status):
    rows=group.get('runs') or []
    methods=group.get('methods') or []
    reference=group.get('reference') or {}
    available=reference.get('status')=='available' and reference.get('estimate') is not None
    by_key=defaultdict(list)
    for i,r in enumerate(rows):
        try:
            by_key[run_key(r)].append(i)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    keys=[]
    for m in methods:
        try:
            keys.append(method_key(m))
        except (KeyError, TypeError, ValueError):
            keys.append(None)
    counts=Counter(keys)
    costs=[method_review(m,by_key[k] if k and counts[k]==1 else [],rows) for k,m in zip(keys,methods)]
    warnings=Counter(w for r in rows for w in r.get('warnings',[]))
    reasons=[]
    if status!='complete':reasons.append('该任务未完整结束')
    if not available:reasons.append('没有可用的独立参考，误差未评分')
    elif not reference.get('provenance_complete'):reasons.append('参考来源未核实')
    if len(methods)<2:reasons.append('本组只有一份方法配置')
    if warnings.get('uploaded_proposal_unverified'):reasons.append('上传算法的抽样密度待独立核对')
    if warnings.get('low_observed_weight_mass'):reasons.append('权重质量偏低，需检查抽样覆盖')
    for m in costs:
        reasons.extend(m['issues'])
    curves=sum(bool((r.get('convergence') or {}).get('points')) for r in rows)
    ready=available and len(methods)>=2
    # A useful browsing category is not a new authorization to rank.
    ranked=bool((group.get('checks') or {}).get('ranking_eligible'))
    no_estimate=sum(not r.get('estimate_available') for r in rows)
    incomplete=status!='complete'
    budgets=[(m.get('budget_tier') or {}).get('budget') for m in methods]
    small=bool(budgets) and all(type(n) is int and 0<n<=4 for n in budgets)
    flags=dict(all=True, reference=ready, no_reference=not available, small=small,
               incomplete=incomplete, alerts=bool(warnings or no_estimate or incomplete or any(m['issues'] for m in costs)))
    first=next((i for i,r in enumerate(rows) if r.get('warnings') or not r.get('estimate_available')),0)
    return dict(methods=costs, reasons=list(dict.fromkeys(reasons)), warnings=dict(warnings),
                filters=flags, evidence_index=first if rows else None,
                status=dict(execution=status, reference=reference.get('status'), ranking_eligible=ranked,
                            runs=len(rows), estimates=len(rows)-no_estimate, curves=curves,
                            returned_known=sum(type((r.get('cost') or {}).get('xyce_returned')) is int for r in rows),
                            statistical_replay='not_checked_here',circuit_verification='see_separate_check'))


def review(job):
    return [review_group(g,job['status']) for g in (job.get('analysis') or {}).get('groups',[])]
