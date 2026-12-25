"""Independently recheck the query-area record; do not trust a cached pass flag."""


def review_regions(audit, policy, policy_sha):
    required={(a,p) for a,phases in policy['required_query_regions'].items() for p in phases}
    limits=policy['query_region_limits']
    reasons=[]
    def record(code, region='audit', **evidence):
        reasons.append(dict(code=code,region=region,**evidence))

    if not isinstance(audit,dict):
        return [dict(code='invalid_audit',region='audit')]
    if audit.get('passed') is not True: record('report_not_passed')
    if audit.get('policy_sha256')!=policy_sha:record('policy_mismatch')
    if audit.get('missing_regions')!=[]:record('incomplete_region_manifest')
    if not audit.get('source_evidence'):record('missing_source')
    if not required:record('empty_policy')
    seen=set()
    groups=audit.get('groups')
    if not isinstance(groups,list):
        record('invalid_group_list')
        groups=[]
    for i,g in enumerate(groups):
        if not isinstance(g,dict) or not all(isinstance(g.get(k),str) for k in ('algorithm','phase')):
            record('invalid_group',f'groups[{i}]')
            continue
        key=(g['algorithm'],g['phase'])
        region='/'.join(key)
        if key in seen:record('duplicate_region',region)
        if key not in required:record('unexpected_region',region)
        seen.add(key)
        if g.get('independent_real_data') is not True:record('independence_unconfirmed',region)
        if g.get('passed') is not True:record('region_not_passed',region)
        n=g.get('n')
        m=g.get('metrics')
        if (type(n) is not int or n<max(1,policy['minimum_query_region_rows']) or
                not isinstance(m,dict) or type(m.get('n')) is not int or m['n']!=n):
            record('invalid_sample_size',region)
            continue
        failures=m.get('discordance_count')
        if type(failures) is not int or not 0<=failures<=n:
            record('invalid_flip_count',region)
        elif failures/n>limits['max_observed_flip_fraction']:
            record('flip_limit_exceeded',region,flips=failures,n=n,observed=failures/n,
                   limit=limits['max_observed_flip_fraction'])
        for key in ('mae_mv','p95_mv','p99_mv'):
            value=m.get(key)
            if type(value) not in (float,int) or not 0<=value<=limits[key]:
                record('invalid_or_exceeded_error',region,metric=key,limit=limits[key])
        checks=g.get('checks')
        if not isinstance(checks,dict) or any(checks.get(k) is not True for k in
                                             ('mae_mv','p95_mv','p99_mv','observed_label_flips')):
            record('unchecked_metric',region)
    for key in sorted(required-seen):
        record('missing_region','/'.join(key))
    return reasons


def check_region_record(audit,policy,policy_sha):
    return not review_regions(audit,policy,policy_sha)
