"""Join the two releases of analytic endpoints and the independent audit by full key."""
from .sources import DIAG, MATH, SIDES, add, close, exact_keys
from .statistics_core import number, metrics, require, average


def analytic(src, case, batch):
    require(batch in ('base','confirm') and case in SIDES,'unknown_case','case','未登记的数学题或批次')
    data = src.json(MATH)
    doc = data['math'][batch]
    diag = src.json(DIAG)[batch]
    plan = diag['plan']
    seeds = plan['seeds']
    require(data['revision']=='6e02779' and plan['cases']==list(SIDES), 'wrong_version',MATH,'数学题批次身份错误')
    cap = number(doc['cap'],MATH,1,True)
    require(cap==plan['budget'] and len(seeds)==len(set(seeds)), 'invalid_plan',batch,'预算或种子清单不一致')
    close(plan['probability'],doc['reference'],batch+'/reference')
    ref = doc['reference']
    info = {}
    for n,record in enumerate(diag['records']):
        at = f'{DIAG}#/{batch}/records/{n}'
        require(len(record)==len(diag['fields']), 'invalid_row', at,'复算记录字段数不一致')
        row = dict(zip(diag['fields'],record))
        if row['case']==case:
            add(info,(row['id'],row['seed']),dict(row,locator=at),at)
    variants={}
    expected=set(diag['parameters'])
    if batch=='confirm':
        require(expected=={p['id'] for p in plan['profiles']},'wrong_identity',batch,'方法清单不一致')
    exact_keys(info,{(v,s) for v in expected for s in seeds},DIAG)
    for j,g in enumerate(doc['groups']):
        if g['case']!=case:
            continue
        v=g['id']
        at=f'{MATH}#/math/{batch}/groups/{j}'
        add(variants,v,{},at)
        require(g['planned']==len(seeds),'invalid_plan',at,'计划轮数不匹配')
        for k,r in enumerate(g['runs']):
            where=at+'/runs/'+str(k)
            require(len(r)==3,'invalid_row',where,'缺少种子、估计或计费字段')
            seed=number(r[0],where,0,True)
            require((v,seed) in info,'unmatched_seed',where,f'{v} 的种子 {seed} 未登记')
            detail=info[v,seed]
            value=number(r[1],where,0)
            queries=number(r[2],where,1,True)
            close(100*abs(value-ref),detail['error_pp'],where+'/error_pp')
            formal=number(detail['formal'],where,1,True)
            pilot=number(detail['pilot'],where,0,True)
            require(formal+pilot==detail['denominator']<=queries<=cap,'cost_mismatch',where,'核对分母、先导和总查询数')
            if v.startswith('ais'):
                params=diag['parameters'][v]
                size=params['centers']*params['gaussian_per_center']+params['target_per_round']
                require(size==640 and formal%size==0,'batch_mismatch',where,'正式样本与当时固定配额不一致')
            share=detail['largest_share']
            item=dict(seed=seed, variant=v, estimate=value, absolute_pp=detail["error_pp"], queries=queries, locator=where,
                      formal=formal,pilot=pilot,denominator=detail['denominator'],status='checked',
                      stop=detail['stop'], target_share=detail['target_share'],
                      max_share_pct=None if share is None else 100*share,
                      largest_index=detail['largest_index'], diagnostic_locator=detail['locator'])
            add(variants[v],seed,item,where)
        exact_keys(variants[v],seeds,at)
    exact_keys(variants,expected,MATH)
    return dict(conditions=dict(source='analytic',case=case,batch=batch,reference='normal_tail_formula',
                                budget=cap,protocol='algorithm_draws',plan_sha256=diag['plan_sha256'],
                                implementation_sha256=diag['ais_sha256'], dimensions=18, active=6,
                                operator='>' if case=='one_side' else 'absolute_value_above'),
                revision=data['revision'],seeds=seeds, variants=variants,parameters=diag['parameters'],
                reference=dict(p=ref,id='analytic-'+case,source='normal_tail_formula',
                               formula='Z=sum(z_1,...,z_6)/sqrt(6); '+
                               ('P(Z > q)' if case=='one_side' else 'P(|Z| > q)'),
                               audit=diag['source'],audit_sha256=diag['source_lf_sha256']))


def math_summary(src, case, batch):
    record=analytic(src,case,batch)
    p=record['reference']['p']
    rows=[]
    for name,runs in record['variants'].items():
        xs=[r['estimate'] for r in runs.values()]
        wins=None
        if name.startswith('ais_'):
            wins=sum(abs(r['estimate']-p)<abs(record['variants']['ais'][s]['estimate']-p)-1e-12
                     for s,r in runs.items())
        rows.append(dict(id=name, **metrics(xs,p), planned=len(record['seeds']),wins=wins,
                         mean_queries=average(r['queries'] for r in runs.values()),runs=list(runs.values())))
    return src.finish(dict(kind='analytic',rows=rows,reference=record['reference'], conditions=record['conditions']))
