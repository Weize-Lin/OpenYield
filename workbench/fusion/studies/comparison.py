"""One report schema for paired, recorded experiments. Pure standard library."""
from math import fsum
from .sources import Source, ROOT, HISTORY, REVISIONS, LABELS
from .statistics_core import average, metrics, analyze_pairs, require, intervals, EvidenceError


def cost_summary(rows):
    q = [r['queries'] for r in rows]
    seconds = [r['seconds'] for r in rows if r.get('seconds') is not None]
    formal = [r['formal'] for r in rows if r.get('formal') is not None]
    maxima = [r['max_share_pct'] for r in rows if r.get('max_share_pct') is not None]
    targets = [r['target_share'] for r in rows if r.get('target_share') is not None]
    return dict(queries=sum(q), mean=average(q), min=min(q), max=max(q), formal_mean=average(formal),
                seconds=fsum(seconds) if seconds else None, seconds_covered=len(seconds),
                max_share_pct=max(maxima) if maxima else None,
                target_share_pct=100*average(targets) if targets else None,
                solver_attempts=None, training_seconds=None)


def decision(stats, sensitivity, model):
    flags = []
    if stats['influential']:
        flags.append('sensitive_to_single_seed')
    if sensitivity and sensitivity['reverses']:
        flags.append('reference_order_reversal')
    if stats['bootstrap'] and stats['bootstrap']['interval'][0] <= 0 <= stats['bootstrap']['interval'][1]:
        flags.append('interval_contains_zero')
    if stats['worse']:
        flags.append('regression_observed')
    if stats['unmatched']:
        flags.append('incomplete_pairs')
    if not model:
        outcome = '保留默认 AIS'
        next_step = '保留候选，在未参与筛选的种子和固定模型上复验，再核对电路测量。'
    elif stats['mean_gain'] > 0 and not stats['influential'] and not sensitivity['reverses']:
        outcome = '优先复验累计版'
        next_step = '先用相同机器核对内存与耗时，再用独立的真实电路数据复验。'
    else:
        outcome = '暂缓替换'
        next_step = '先复核不利种子、成本和参考来源。'
    return dict(label=outcome, next_step=next_step, issues=flags, automatic_adoption=False,
                scope='仅作描述性比较。没有事先约定正式替换标准，平台不会修改算法。')


def comparison(kind='efial', group='C', candidate=None, root=ROOT, baseline=None):
    source = Source(root)
    if kind == 'efial':
        baseline = baseline or 'bounded256'
        candidate = candidate or 'cumulative'
        require((baseline,candidate)==HISTORY,'wrong_version','variants','请选择旧 256 点与累计版')
        data = source.efial(group)
        ref = data['reference']['model_p']
        primary = 'relative_pct'
        description = '把 max_anchor_history 从 256 改为 0。0 表示保留全部已发现的失效点。'
        title = f'EFIAL · {group} 组'
        basis = '配对表逐对确认先导参数、按目标工艺直接抽取的样本和首批正式参数一致。后续中心随历史集合变化。'
        variants = {v:dict(revision=REVISIONS[v], file='yield_estimation/model_lib/EFIAL.py',
                           max_anchor_history=256 if v=='bounded256' else 0,
                           pilot_fraction=.4, target_fraction=.1) for v in HISTORY}
        caveat = '同一个 v3 模型上的结果。参考区间只反映模型抽样波动，尚缺真实电路的独立复验。'
        status = '已核对逐轮终值、阶段和配对表。服务器上的逐点权重未纳入本报告。'
    elif kind == 'ais':
        from .math_cases import analytic
        baseline = baseline or 'ais'
        candidate = candidate or 'ais_target60'
        require(baseline=='ais' and candidate in ('ais_target60','ais_width1'),
                'wrong_version','variants','请选择默认 AIS 和登记的候选配置')
        data = analytic(source, group, 'confirm')
        ref = data['reference']['p']
        primary = 'absolute_pp'
        description = ('每批 640 条中，按正常规律抽取的样本从 128 条增至 384 条。每个中心周围从 4 条减至 2 条。'
                       if candidate=='ais_target60' else '正常抽样配额保持 20%，中心附近的抽样核宽从 0.5σ 加宽至 1σ。')
        title = 'AIS · '+('单侧失效' if group=='one_side' else '双侧失效')
        basis = '两种配置使用同一题型和同一组复测种子。抽样策略会改变后续参数，配对仅按种子进行。'
        variants = {v:dict(revision=data['revision'],file='yield_estimation/model_lib/AIS.py',
                           **data['parameters'][v]) for v in (baseline,candidate)}
        caveat = '数学题按解析公式给出参考概率。复测结果用于探索候选，未在真实电路上验证。'
        status = '逐种子终值和成本已与独立复算摘要核对。逐样本核查另需原始批次文件。'
    else:
        raise EvidenceError('unknown_study','study','仅支持已登记的 EFIAL 和 AIS 案例')
    a,b = (data['variants'][v] for v in (baseline,candidate))
    seeds = data['seeds']
    result = analyze_pairs(a,b,seeds,ref,primary)
    require(not result['unmatched'],'missing_pairs',title,'存在无法配对的记录，停止给出整体建议')
    sens = None
    if kind=='efial':
        sens=intervals([a[s]['estimate'] for s in seeds],[b[s]['estimate'] for s in seeds],
                       data['reference']['model_ci'],ref)
    costs = {k:cost_summary(list(v.values())) for k,v in [('baseline',a),('candidate',b)]}
    costs['query_change']=costs['candidate']['queries']-costs['baseline']['queries']
    costs['limits']='未统一核对硬件与计时边界。记录秒数仅供查阅，不能据此估算加速比。'
    conditions = data['conditions']
    output = dict(kind=kind, group=group, title=title, baseline=baseline, candidate=candidate,
                  baseline_label=LABELS[baseline], candidate_label=LABELS[candidate],
                  description=description, variants=variants, conditions=conditions, reference=data['reference'],
                  p=ref, basis=basis, seeds=seeds, comparison=result, sensitivity=sens, costs=costs,
                  stages=data.get('stages', []), caveat=caveat, status=status,
                  recommendation=decision(result,sens,kind=='efial'),
                  verification=dict(endpoints='matched', weights='not_replayed_here',
                                    circuit='not_verified', scope='descriptive'),
                  units=dict(estimate='probability',absolute_pp='percentage_points',
                             relative_pct='percent',seconds='recorded_seconds',queries='parameter_sets'))
    if kind=='ais':
        from .decision_probe import experiment
        probe=experiment(source,group,candidate)
        output['finite_reference']=dict(summaries=probe['summaries'],reference_model=probe['reference_model'],
                                        scope=probe['scope'],tolerance=probe['tolerance'])
    if 'mc' in data['variants']:
        output['mc']=metrics([data['variants']['mc'][s]['estimate'] for s in seeds],ref)
    return source.finish(output)
