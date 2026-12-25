"""Re-score frozen v3 endpoints and discrete budget checkpoints without loading v3."""
from .sources import (FIVE, GROUPS, HISTORY, THRESHOLD, SEVEN, REVISIONS, add, close, exact_keys)
from .statistics_core import (number, metrics, intervals, average, require, errors)


def endpoints(src, group):
    plan, refs=src.model_plan()
    require(group in GROUPS,'unknown_group','group','未知门槛组')
    p=refs[group]['model_p']
    table={alg:{} for alg in FIVE}
    for row,at in src.rows(THRESHOLD+'逐种子结果.csv'):
        if row['group']!=group:
            continue
        name=row['algorithm']
        require(name in FIVE and row['status'] in ('complete','budget_exhausted'),
                'invalid_endpoint',at,'方法或状态不符，不能使用该终值')
        seed=number(row['seed'],at,0,True)
        value=number(row['estimate'],at,0)
        err=errors(value,p)
        close(row['model_reference'],p,at+'/model_reference')
        close(row['absolute_error_pp'],err['absolute_pp'],at+'/absolute_error_pp')
        close(row['relative_error_percent'],err['relative_pct'],at+'/relative_error_percent')
        fields=('initialization_queries','recheck_queries','search_queries','formal_queries')
        phase={k:number(row[k],at,0,True) for k in fields}
        total=number(row['total_queries'],at,1,True)
        formal=number(row['formal_samples'],at,1,True)
        denom=number(row['contributing_samples'],at,1,True)
        require(total==sum(phase.values())==int(row['model_queries'])<=plan['budget'] and
                formal==phase['formal_queries'] and
                denom==formal+(phase['initialization_queries'] if name=='mnis' else 0),
                'cost_mismatch',at,'查询阶段、正式数量或统计分母不一致')
        add(table[name],seed,dict(algorithm=name,seed=seed,estimate=value,queries=total,formal=formal,
                                  denominator=denom,phase=phase,status=row['status'],stop=row['error'],
                                  max_share_pct=number(row['max_contribution_percent'],at,0),
                                  seconds=number(row['seconds'],at,0),locator=at,**err),at)
    for name in FIVE:
        exact_keys(table[name],plan['seeds'],THRESHOLD+'逐种子结果.csv/'+name)
    return table


def seven(src):
    plan,refs=src.model_plan()
    src.extension(plan)
    methods=(*FIVE,'efial','opt')
    observed={}
    for row,at in src.rows(SEVEN):
        key=(row['group'],row['algorithm'])
        add(observed,key,(row,at),at)
    exact_keys(observed,{(g,k) for g in GROUPS for k in methods},SEVEN)
    cells=[]
    for group in GROUPS:
        frozen=endpoints(src,group)
        frozen['efial']=src.efial(group)['variants']['cumulative']
        for name in methods:
            row,at=observed[group,name]
            n=number(row['available'],at,0,True)
            size=number(row['planned'],at,1,True)
            require(size==len(plan['seeds']) and n<=size,'invalid_coverage',at,'覆盖数与计划不一致')
            cell=dict(group=group,id=name,available=n,planned=size,locator=at,scope='summary',
                      revision=plan['source'] if name in FIVE else REVISIONS['cumulative' if name=='efial' else 'bounded256'])
            for key,col in [('mean_pct','mean_estimate_percent'),('mae_pp','MAE_pp'),('mre_pct','MRE_percent'),
                            ('sd_pp','std_pp'),('mean_queries','mean_total_queries'),('mean_formal','mean_formal_samples'),
                            ('recorded_seconds','total_recorded_seconds'),('max_share_pct','max_contribution_percent')]:
                cell[key]=number(row[col],at,0) if row[col] else None
            if name in frozen:
                rows=list(frozen[name].values())
                truth=metrics([r['estimate'] for r in rows],refs[group]['model_p'])
                for key,v in (('mean_pct',100*truth['mean']),('mae_pp',truth['mae_pp']),
                              ('mre_pct',truth['mre_pct']),('sd_pp',truth['sd_pp']),('available',truth['n']),
                              ('mean_queries',average(r['queries'] for r in rows)),
                              ('mean_formal',average(r['formal'] for r in rows))):
                    close(cell[key],v,at+'/'+key)
                cell['scope']='endpoint_check'
            cells.append(cell)
    return src.finish(dict(kind='fixed_model',methods=list(methods),cells=cells,refs=refs,
                           planned=sum(c['planned'] for c in cells),available=sum(c['available'] for c in cells),
                           missing={'fusis':'该批尚无正式成绩'}, budget=plan['budget'],
                           units=dict(mean_pct='%',mae_pp='pp',mre_pct='%',sd_pp='pp',mean_queries='queries'),
                           conditions={g:src.model_condition(g,plan,refs[g]) for g in GROUPS}))


def sensitivity(src, group, baseline='mc', candidate='acs', point=None):
    plan,refs=src.model_plan()
    require(group in GROUPS and baseline!=candidate and {baseline,candidate}<=set(FIVE+HISTORY),
            'unsupported_pair','methods','两种方法须不同，并且都要有逐轮记录。')
    ref=refs[group]
    variants={}
    if {baseline,candidate}.intersection(FIVE):
        variants.update(endpoints(src,group))
    if {baseline,candidate}.intersection(HISTORY):
        variants.update(src.efial(group)['variants'])
    p=ref['model_p']
    lower,upper=ref['model_ci']
    requested=number(point,'reference',0) if point is not None else p
    require(lower<=requested<=upper,'out_of_interval','reference','探索值应在保存的置信区间内')
    xs,ys=([row['estimate'] for row in variants[k].values()] for k in [baseline,candidate])
    interval=intervals(xs,ys,[lower,upper],p)
    def score(r):
        a,b=metrics(xs,r),metrics(ys,r)
        delta=b['mae_pp']-a['mae_pp']
        return dict(r=r,baseline=a,candidate=b,difference_pp=delta,
                    lower_error='tie' if abs(delta)<=1e-10 else 'baseline' if delta>0 else 'candidate')
    return src.finish(dict(kind='reference_sensitivity',baseline=baseline,candidate=candidate,reference=ref,
                           conditions=src.model_condition(group,plan,ref),interval=interval,
                           selected=score(requested),checkpoints=[score(x) for x in (lower,p,upper)],
                           source_rows={k:list(variants[k].values()) for k in (baseline,candidate)},
                           unit='probability; errors in percentage points or percent'))


def cost_grid(src,group,target=10,coverage=100,consecutive=1):
    target=number(target,'target',0)
    coverage=number(coverage,'coverage',0)
    consecutive=number(consecutive,'consecutive',1,True)
    plan,refs=src.model_plan()
    grid=plan['checkpoints']
    require(group in GROUPS and 0<coverage<=100 and consecutive<=len(grid),'invalid_settings',
            'cost','门槛、覆盖率或连续检查点数量超出范围')
    require(grid==sorted(set(grid)) and grid[-1]==plan['budget'],'invalid_grid','checkpoints','检查点计划错误')
    p=refs[group]['model_p']
    final=endpoints(src,group)
    saved={}
    for row,at in src.rows(THRESHOLD+'预算检查点逐种子.csv'):
        if row['group']!=group:continue
        m=row['algorithm']
        seed=number(row['seed'],at,0,True)
        cost=number(row['requested_cost'],at,1,True)
        actual,value,rel=None,None,None
        if row['estimate']:
            value=number(row['estimate'],at,0)
            actual=number(row['actual_estimate_cost'],at,1,True)
            require(actual<=cost,'future_batch',at,'实际检查点超过查询上限')
            rel=errors(value,p)['relative_pct']
            close(row['relative_error_percent'],rel,at+'/relative_error_percent')
        else:
            require(not row['actual_estimate_cost'] and not row['relative_error_percent'],
                    'unknown_estimate',at,'无估计值时不能登记误差和估计位置')
        if cost==grid[-1] and m in final and seed in final[m]:
            close(value,final[m][seed]['estimate'],at+'/estimate')
            close(actual,final[m][seed]['queries'],at+'/actual_cost')
        phase='no_estimate' if value is None else 'pilot' if row['formal_samples']=='0' else 'formal'
        item=dict(seed=seed,actual=actual,estimate=value,relative_pct=rel,phase=phase,locator=at,
                  scope=row['scope'], meets=rel<=target if rel is not None else None)
        add(saved,(m,cost,seed),item,at)
    seeds=plan['seeds']
    exact_keys(saved,[(m,c,s) for c in grid for m in FIVE for s in seeds],THRESHOLD+'预算检查点逐种子.csv')
    published={}
    for row,at in src.rows(THRESHOLD+'预算检查点汇总.csv'):
        if row['group']==group:
            add(published,(row['algorithm'],int(row['requested_cost'])),(row,at),at)
    exact_keys(published,[(m,c) for c in grid for m in FIVE],THRESHOLD+'预算检查点汇总.csv')
    results=[]
    for m in FIVE:
        points=[]
        for cost in grid:
            rows=[saved[m,cost,s] for s in seeds]
            valid=[r for r in rows if r['estimate'] is not None]
            actual=[r['actual'] for r in valid]
            lo,hi=(min(actual),max(actual)) if actual else (None,None)
            mean=average(r['relative_pct'] for r in valid)
            record,at=published[m,cost]
            for k,v in [('MRE_percent',mean),('available',len(valid)),('planned',len(seeds)),('cost_min',lo),('cost_max',hi)]:
                if v is not None:close(record[k],v,at+'/'+k)
                else:require(not record[k],'missing_value',at,'无估计位置不应有汇总值')
            ok=mean is not None and mean<=target and 100*len(valid)>=coverage*len(seeds)
            points.append(dict(cap=cost,lo=lo,hi=hi,planned=len(seeds),available=len(valid),
                               meets_count=sum(r['meets'] for r in valid),mre_pct=mean,passes=ok,
                               phase='no_estimate' if not valid else valid[0]['phase'],locator=at,rows=rows))
        first=next((p['cap'] for p in points if p['passes']),None)
        tail=0
        for step in reversed(points):
            if not step['passes']:break
            tail+=1
        accepted=points[-tail]['cap'] if tail>=consecutive else None
        results.append(dict(id=m,points=points,first=first,earliest=accepted,trailing_points=tail,
                            final_meets=points[-1]['passes'],last_only=tail==1))
    return src.finish(dict(kind='target_cost',group=group,reference=refs[group], grid=grid,
                           target_pct=target, coverage_pct=coverage, required_tail=consecutive,
                           conditions=src.model_condition(group,plan,refs[group]), methods=results,
                           missing=['efial','opt','fusis'],unit='MRE %, model queries'))


def explain(src,group,method):
    """Directional errors explain cancellation, not a causal mechanism."""
    plan,refs=src.model_plan()
    require(group in GROUPS and method in FIVE+('efial',),'no_endpoints','method',
            '该方案没有同批逐轮终值，无法分解误差。')
    ref=refs[group]['model_p']
    if method=='efial':
        records=src.efial(group)['variants']['cumulative']
    else:
        records=endpoints(src,group)[method]
    rows=[]
    for s,r in records.items():
        scored=dict(r,**errors(r['estimate'],ref))
        scored['direction']='above' if r['estimate']>ref else 'below' if r['estimate']<ref else 'equal'
        rows.append(scored)
    rows.sort(key=lambda x:(-x['absolute_pp'],x['seed']))
    result=metrics([x['estimate'] for x in rows],ref)
    positive=sum(x['direction']=='above' for x in rows)
    negative=sum(x['direction']=='below' for x in rows)
    require(len(rows)==len(plan['seeds']),'missing_seed',method,'终值不足，无法解释全组差异')
    return src.finish(dict(group=group,method=method,kind='endpoint_diagnosis',reference=refs[group],metrics=result,
                           absolute_of_mean_pp=abs(result['bias_pp']),
                           relative_of_mean_pct=abs(result['bias_pp'])/ref if ref else None,
                           above=positive,below=negative,equal=len(rows)-positive-negative,rows=rows,
                           unit='absolute_pp / percentage points, relative_pct / percent',
                           limitations='逐轮终值可解释正负误差抵消。定位抽样中心、权重或判据的作用还缺少该批逐点查询与贡献。'))
