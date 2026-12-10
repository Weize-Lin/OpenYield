"""Explicit method settings; existing legacy/reference/variant identities stay intact."""
import math


def normalize_paper_settings(name, settings):
    if not isinstance(settings,dict):raise ValueError('paper_settings must be an object')
    defaults = dict(search_rule='calibrated_shifts', candidate_count=32, box_sigma=4., formal_batch=64,
                    calibration_trials=100, calibration_lower=.4, calibration_upper=.6) if name=='mnis' else dict(
        centers=32, sphere_batch=128, radii=[1.+.5*i for i in range(15)],
        formal_batch=32 if name in ('ais','acs') else 64)
    if name in ('acs','hscs'):defaults['cluster_starts']=5
    if name=='hscs':defaults.update(search_batch=20,search_relative_tolerance=.05,
                                  sphere_failure_fraction=.05,target_fraction=.1)
    mixture = name=='ais' and settings.get('method')=='r_mixture'
    if name=='ais' and 'method' in settings and not mixture:
        raise ValueError('Unknown AIS method')
    if mixture:
        defaults.update(method='r_mixture',gaussian_std_scale=.5,gaussian_per_center=4,target_per_round=128)
    balanced = name=='acs' and settings.get('method')=='balanced_mixture'
    if balanced:
        defaults.update(method='balanced_mixture',max_clusters=8,per_cluster=16,gaussian_per_round=512,target_per_round=128)
    unknown=set(settings)-set(defaults)
    if unknown:raise ValueError(f'Unknown {name} paper settings: {sorted(unknown)}')
    result=dict(defaults,**settings)
    for key in ('candidate_count','calibration_trials','centers','sphere_batch','formal_batch','cluster_starts','search_batch','gaussian_per_center','target_per_round','max_clusters','per_cluster','gaussian_per_round'):
        if key in result and (type(result[key]) is not int or result[key]<1):
            raise ValueError(f'{name}.{key} must be a positive integer')
    for key in ('box_sigma','search_relative_tolerance','sphere_failure_fraction','target_fraction','gaussian_std_scale'):
        if key in result and (type(result[key]) not in (int,float) or not math.isfinite(result[key]) or result[key]<=0):
            raise ValueError(f'{name}.{key} must be positive and finite')
    for key in ('search_relative_tolerance','sphere_failure_fraction','target_fraction'):
        if key in result and result[key]>=1:raise ValueError(f'{name}.{key} must be below one')
    if 'radii' in result:
        radii=result['radii']
        if (not isinstance(radii,list) or not radii or any(type(r) not in (int,float) or not math.isfinite(r) or r<=0 for r in radii)
                or any(a>=b for a,b in zip(radii,radii[1:]))):
            raise ValueError('Sphere radii must be strictly increasing positive finite values')
    if name=='mnis':
        if result['search_rule'] not in ('calibrated_shifts','failed_candidates'):
            raise ValueError('Unknown MNIS shift search rule')
        lo,hi=result['calibration_lower'],result['calibration_upper']
        if any(type(v) not in (int,float) or not math.isfinite(v) for v in (lo,hi)) or not 0<lo<.5<hi<1:
            raise ValueError('MNIS calibration interval must strictly bracket one half')
    if mixture and result['formal_batch'] != result['centers']*result['gaussian_per_center']+result['target_per_round']:
        raise ValueError('AIS mixture formal_batch must equal its complete quota')
    if balanced and result['formal_batch']!=result['gaussian_per_round']+result['target_per_round']:
        raise ValueError('ACS balanced formal_batch differs from complete q/f quota')
    if name in ('ais','acs') and not mixture and not balanced and result['formal_batch']!=result['centers']:
        raise ValueError('AIS/ACS algorithms require formal_batch equal to their initial center count')
    return result
