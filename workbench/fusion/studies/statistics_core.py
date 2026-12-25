"""Metrics on probabilities. Rounding belongs exclusively in presentation."""
from math import fsum, isfinite
from random import Random
from statistics import stdev, median
from itertools import chain

TIE = 1e-12  # tolerance on the unscaled probability difference
DRAWS = 4000
BOOT_SEED = 20261225


class EvidenceError(ValueError):
    def __init__(self, code, location, message):
        self.issue = dict(code=code, location=location, message=message)
        super().__init__(f"{code} · {location} · {message}")


def require(ok, code, where, detail):
    if not ok:
        raise EvidenceError(code, where, detail)


def number(x, where, minimum=None, integer=False):
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        v = float('nan')
    require(not isinstance(x, bool) and isfinite(v), 'invalid_number', where, '需要有限数值')
    if minimum is not None:
        require(v >= minimum, 'out_of_range', where, f'数值不能小于 {minimum}')
    if integer:
        require(v.is_integer(), 'wrong_type', where, '需要整数')
        return int(v)
    return v


def average(values):
    x = list(values)
    return fsum(x) / len(x) if x else None


def errors(estimate, reference):
    if estimate is None or reference is None:
        return dict(absolute_pp=None, relative_pct=None, bias_pp=None)
    delta = estimate - reference
    return dict(absolute_pp=100 * abs(delta), relative_pct=100 * abs(delta) / reference if reference > 0 else None,
                bias_pp=100 * delta)


def metrics(xs, ref):
    if not xs:
        return dict(n=0, mean=None, sd_pp=None, mae_pp=None, mre_pct=None, bias_pp=None)
    xs = [number(x, 'estimate', 0) for x in xs]
    if ref is not None:
        ref = number(ref, 'reference', 0)
    mae = average(abs(x - ref) for x in xs) if ref is not None else None
    return dict(n=len(xs), mean=average(xs), sd_pp=100 * stdev(xs) if len(xs) > 1 else None,
                mae_pp=100 * mae if mae is not None else None, mre_pct=100 * mae / ref if ref else None,
                bias_pp=100 * average(x - ref for x in xs) if ref is not None else None,
                above_one=sum(x > 1 for x in xs), zero=sum(x == 0 for x in xs))


def intervals(left, right, bounds, point):
    """Exact piecewise-linear scan of candidate MAE minus baseline MAE.

    Evaluate every knot; interpolate only analytic zeroes, never experimental trajectories.
    Positive reference values preserve the ordering for relative error.
    """
    require(left and right, 'no_endpoints', 'sensitivity', '缺少可用终值')
    lo, hi = [number(v, 'interval', 0) for v in bounds]
    require(lo <= point <= hi <= 1, 'bad_reference', 'interval', '参考需在有效区间内')
    for x in chain(left, right):
        number(x, 'estimate', 0)
    knots = sorted({lo, hi, point} | {x for x in chain(left, right) if lo < x < hi})
    def diff(r):
        return average(abs(x-r) for x in right) - average(abs(x-r) for x in left)
    def verdict(d):
        return 'tie' if abs(d) <= TIE else ('candidate' if d < 0 else 'baseline')
    ds = [diff(r) for r in knots]
    roots, ties = [], []
    for a, b, u, v in zip(knots, knots[1:], ds, ds[1:]):
        if abs(u) <= TIE and abs(v) <= TIE:
            if ties and ties[-1][1] == a:
                ties[-1][1] = b
            else:
                ties.append([a,b])
        elif min(u,v) < -TIE and max(u,v) > TIE:
            roots.append(a+(b-a)*u/(u-v))
    roots.extend(r for r,d in zip(knots,ds) if abs(d) <= TIE and not any(a<=r<=b for a,b in ties))
    roots = sorted(set(roots))
    edges = sorted(set([lo,hi]+roots+list(chain.from_iterable(ties))))
    segments = [dict(lo=a, hi=b, lower_error=verdict(diff((a+b)/2))) for a,b in zip(edges, edges[1:])]
    def at(r):
        return dict(reference=r, baseline=metrics(left,r), candidate=metrics(right,r),
                    difference_pp=100*diff(r), lower_error=verdict(diff(r)))
    return dict(bounds=[lo,hi], point=point, sign='candidate_mae_minus_baseline_mae_pp',
                min_pp=100*min(ds), max_pp=100*max(ds), zeroes=roots, ties=ties,
                reverses=min(ds) < -TIE and max(ds) > TIE, segments=segments,
                knots=[at(r) for r in sorted(set(knots+roots))], selected=at(point))


def compare_conditions(a,b):
    """Method identity may differ; experimental conditions may not."""
    keys = sorted(set(a) | set(b))
    return [dict(field=k, baseline=a.get(k), candidate=b.get(k))
            for k in keys if a.get(k) != b.get(k) or k not in a or k not in b]


def bootstrap(gains):
    """Exploratory interval over whole pairs with a shared fixed reference."""
    if len(gains) < 2:
        return None
    rng = Random(BOOT_SEED)
    samples = sorted(average(rng.choices(gains, k=len(gains))) for _ in range(DRAWS))
    return dict(method='paired_seed_percentile_95', replicates=DRAWS, seed=BOOT_SEED,
                interval=[samples[int(DRAWS * .025)], samples[int(DRAWS * .975)-1]])


def analyze_pairs(left, right, seeds, reference, primary, with_bootstrap=True):
    """Input maps must have unique keys. Unavailable seeds never count as losses."""
    require(primary in ('relative_pct','absolute_pp'), 'invalid_metric', 'primary', '指标未登记')
    require(len(seeds) == len(set(seeds)) and seeds, 'invalid_seeds', 'plan', '计划种子为空或重复')
    require(not ((set(left) | set(right))-set(seeds)), 'unexpected_seed', 'plan', '记录含计划外种子')
    ref = number(reference, 'reference', 0)
    require(primary != 'relative_pct' or ref > 0, 'zero_reference', 'reference', '零参考无法计算相对误差')
    pairs, missing = [], []
    for index, seed in enumerate(seeds,1):
        a,b = left.get(seed), right.get(seed)
        if not a or not b or a.get('estimate') is None or b.get('estimate') is None:
            missing.append(dict(seed=seed, baseline=a, candidate=b))
            continue
        old, new = number(a['estimate'],str(seed),0), number(b['estimate'],str(seed),0)
        err_a,err_b = errors(old,ref),errors(new,ref)
        gain = err_a[primary] - err_b[primary]
        delta = abs(old-ref) - abs(new-ref)
        pairs.append(dict(index=index, seed=seed, baseline=dict(a,**err_a), candidate=dict(b,**err_b),
                          gain=gain, outcome='tie' if abs(delta) <= TIE else ('improved' if delta>0 else 'worse')))
    gains = [p['gain'] for p in pairs]
    total = fsum(gains)
    for row in pairs:
        row['without'] = (total-row['gain'])/(len(gains)-1) if len(gains)>1 else None
        row['flips'] = row['without'] is not None and row['without']*total < 0
    return dict(primary=primary, unit='percentage_points' if primary=='absolute_pp' else 'relative_error_percentage_points',
                sign='baseline_error_minus_candidate_error', tie_tolerance_probability=TIE,
                baseline=metrics([p['baseline']['estimate'] for p in pairs], ref),
                candidate=metrics([p['candidate']['estimate'] for p in pairs], ref),
                planned=len(seeds), valid=len(pairs), unmatched=missing,
                improved=sum(p['outcome']=='improved' for p in pairs), tied=sum(p['outcome']=='tie' for p in pairs),
                worse=sum(p['outcome']=='worse' for p in pairs), mean_gain=average(gains),
                median_gain=median(gains) if gains else None,
                worst_seed=min(pairs,key=lambda p:p['gain'])['seed'] if pairs else None,
                bootstrap=bootstrap(gains) if with_bootstrap else None,
                influential=[p['seed'] for p in pairs if p['flips']], pairs=pairs)
