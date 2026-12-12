"""Numerics, geometry and accounting for the explicitly sourced IS implementations.

Algorithm-specific initialization and updates live in the four algorithm classes.
Coordinates are affine process-standardized coordinates. The physical target,
including its positive-u0 constraint, is never replaced or approximated here.
"""
import json
import math
import time
from pathlib import Path

import numpy as np
from scipy.special import logsumexp
from scipy.stats import beta

from ._recorded_algorithm import AlgorithmBudgetReached
from yield_estimation.evaluation.research import InitializationInsufficient


class GaussianProposal:
    """Equal process-scale Gaussian kernels; optional exact target component."""

    def __init__(self, target, centers_z, weights=None, target_fraction=0., *, std_scale=1.):
        self.std_scale = float(std_scale)
        if not math.isfinite(self.std_scale) or self.std_scale <= 0:
            raise ValueError("Gaussian standard-deviation scale must be positive")
        self.target = target
        self.means = np.asarray(target.means, dtype=float)
        self.sigma = np.asarray(target.sigma, dtype=float)
        self.centers_z = np.atleast_2d(np.asarray(centers_z, dtype=float))
        self.weights = np.ones(len(self.centers_z)) if weights is None else np.asarray(weights, dtype=float)
        self.weights = self.weights / self.weights.sum()
        self.target_fraction = float(target_fraction)
        if (self.centers_z.shape[1] != len(self.means) or not np.isfinite(self.centers_z).all()
                or (self.sigma <= 0).any() or not np.isfinite(self.weights).all()
                or (self.weights < 0).any() or not 0 <= self.target_fraction < 1):
            raise ValueError('Invalid process-coordinate Gaussian proposal')

    def log_pdf(self, values):
        z = (np.atleast_2d(values) - self.means) / self.sigma
        terms = []
        normalizer = len(self.means) * math.log(2 * math.pi) / 2 + np.log(self.sigma).sum() + len(self.means)*math.log(self.std_scale)
        for first in range(0, len(self.centers_z), 256):
            centers = self.centers_z[first:first+256]
            weights = self.weights[first:first+256]
            positive = weights > 0
            if positive.any():
                squared = ((z[:, None, :] - centers[None, positive, :])**2).sum(axis=2)
                terms.append(logsumexp(-.5*squared/self.std_scale**2-normalizer+np.log(weights[positive])
                                      + math.log1p(-self.target_fraction), axis=1))
        if self.target_fraction:
            terms.append(self.target.log_pdf(values) + math.log(self.target_fraction))
        return logsumexp(np.asarray(terms), axis=0)

    def sample(self, count, rng, *, per_component=False):
        if per_component:
            if self.target_fraction or count != len(self.centers_z) or not np.allclose(self.weights, 1/count):
                raise ValueError('AIS propagation requires one draw per equally weighted kernel')
            labels = np.arange(count)
        else:
            labels = rng.choice(len(self.weights) + bool(self.target_fraction), count,
                p=(np.r_[self.target_fraction, (1-self.target_fraction)*self.weights]
                   if self.target_fraction else self.weights))
        offsets = rng.normal(size=(count, len(self.means))) * self.std_scale
        if self.target_fraction:
            from_target = labels == 0
            centers = self.centers_z[np.maximum(labels-1, 0)]
        else:
            from_target = np.zeros(count, dtype=bool)
            centers = self.centers_z[labels]
        values = self.means + self.sigma * (centers + offsets)
        if from_target.any():
            values[from_target] = self.target.sample(int(from_target.sum()))
        self.last_component_labels = labels.copy()
        self.last_target_mask = from_target.copy()
        return values

    def snapshot(self):
        return dict(**(dict(kernel_std_scale=self.std_scale) if self.std_scale != 1 else {}), type='process_scaled_gaussian_mixture', coordinates='z=(x-mu)/sigma',
                    means=self.means.tolist(), sigma=self.sigma.tolist(),
                    centers_z=self.centers_z.tolist(), weights=self.weights.tolist(),
                    covariance_z='identity' if self.std_scale == 1 else (np.eye(len(self.means))*self.std_scale**2).tolist(), target_fraction=self.target_fraction,
                    target_component='exact_configured_target' if self.target_fraction else None,
                    support_policy='zero_target_density_draws_counted_without_physical_labels')



class QuotaGaussianProposal(GaussianProposal):
    """Equal kernels with fixed per-kernel counts and an exact target stratum."""
    def __init__(self, target, centers_z, per_center, target_count, std_scale):
        self.per_center, self.target_count = per_center, target_count
        total = len(centers_z)*per_center+target_count
        super().__init__(target, centers_z, target_fraction=target_count/total, std_scale=std_scale)

    def sample(self, count, rng, *, per_component=False):
        kernels = len(self.centers_z)
        gaussian_count = kernels*self.per_center
        if count != gaussian_count+self.target_count:
            raise ValueError('Formal count differs from fixed quota')
        labels = np.repeat(np.arange(kernels), self.per_center)
        z = self.centers_z[labels]+self.std_scale*rng.normal(size=(gaussian_count,len(self.means)))
        values = np.vstack([self.means+self.sigma*z, self.target.sample(self.target_count)])
        self.last_component_labels = np.r_[labels+1, np.zeros(self.target_count,dtype=int)]
        self.last_target_mask = self.last_component_labels == 0
        return values

    def snapshot(self):
        return dict(super().snapshot(),sampling_design='fixed_per_kernel_and_target_quota',
                    samples_per_kernel=self.per_center,target_samples=self.target_count)



class WeightedQuotaGaussianProposal(GaussianProposal):
    """Fixed q/f strata; Gaussian component labels are randomized using beta."""
    def __init__(self,target,centers_z,weights,gaussian_count,target_count):
        self.gaussian_count,self.target_count=gaussian_count,target_count
        super().__init__(target,centers_z,weights,target_fraction=target_count/(gaussian_count+target_count))

    def sample(self,count,rng,*,per_component=False):
        if count!=self.gaussian_count+self.target_count:
            raise ValueError('Count differs from fixed q/f quota')
        labels=rng.choice(len(self.weights),self.gaussian_count,p=self.weights)
        z=self.centers_z[labels]+rng.normal(size=(self.gaussian_count,len(self.means)))
        values=np.vstack([self.means+self.sigma*z,self.target.sample(self.target_count)])
        self.last_component_labels=np.r_[labels+1,np.zeros(self.target_count,dtype=int)]
        self.last_target_mask=self.last_component_labels==0
        return values

    def snapshot(self):
        return dict(super().snapshot(),sampling_design='weighted_gaussian_and_target_fixed_quota',
                    gaussian_samples=self.gaussian_count,target_samples=self.target_count)


def balanced_failure_pool(target,old,new,max_clusters,per_cluster,starts,rng):
    """Keep actual failure points, balancing direction groups in log density."""
    old,new=np.atleast_2d(old),np.asarray(new).reshape(-1,len(target.means))
    candidates=np.unique(np.vstack([old,new]),axis=0)
    z=(candidates-target.means)/target.sigma
    clustering=spherical_clusters(z,np.zeros(len(z)),min(max_clusters,len(z)),starts,rng)
    labels=clustering['labels'];k=int(labels.max())+1
    logs=np.asarray(target.log_pdf(candidates))
    indices=[];groups=[];weights=[]
    for group in range(k):
        members=np.flatnonzero(labels==group)
        keep=members[np.argsort(-logs[members],kind='stable')[:per_cluster]]
        indices.extend(keep);groups.extend([group]*len(keep))
        weights.extend(np.exp(logs[keep]-logsumexp(logs[keep]))/k)
    points=candidates[indices];groups=np.array(groups);weights=np.array(weights)
    old_keys={tuple(x) for x in old}
    retained=sum(tuple(x) in old_keys for x in points)
    info=dict(candidate_count=len(candidates),new_failed_rows=len(new),
              new_unique_candidates=sum(tuple(x) not in old_keys for x in candidates),
              retained_old=retained,selected_new=len(points)-retained,
              cluster_count=k,retained_per_cluster=np.bincount(groups,minlength=k).tolist(),
              cluster_mass=np.bincount(groups,weights=weights,minlength=k).tolist(),
              component_clusters=groups.tolist(),component_weights=weights.tolist(),
              centers_z=((points-target.means)/target.sigma).tolist(),
              max_kernel_weight=float(weights.max()),starts_executed=clustering['starts_executed'],
              chosen_start=clustering['chosen_start'],old_contributions_recounted=False)
    return points,weights,groups,info


def systematic_resample(probabilities, count, rng):
    probabilities = np.asarray(probabilities,dtype=float)
    if probabilities.ndim != 1 or not np.isfinite(probabilities).all() or (probabilities<0).any() or probabilities.sum()<=0:
        raise ValueError('Systematic resampling requires finite nonnegative mass')
    cumulative = np.cumsum(probabilities/probabilities.sum())
    cumulative[-1] = 1.  # Roundoff correction to the probability CDF, not weight clipping.
    positions = (rng.random()+np.arange(count))/count
    return np.searchsorted(cumulative,positions,side='right')


def sphere_directions(count, dimension, rng):
    values = rng.normal(size=(count, dimension))
    lengths = np.linalg.norm(values, axis=1, keepdims=True)
    if (lengths == 0).any():
        raise ValueError('Zero sphere direction')
    return values / lengths


def cone_directions(count, axis, minimum_cosine, rng):
    """Uniform surface directions in a spherical cap, using a truncated beta CDF."""
    axis = np.asarray(axis, dtype=float)
    axis = axis / np.linalg.norm(axis)
    dimension = len(axis)
    minimum_cosine = float(np.clip(minimum_cosine, -1., 1.))
    if minimum_cosine >= 1.-1e-14:
        return np.tile(axis, (count, 1))
    if dimension < 2:
        return np.tile(axis, (count, 1))
    shape = (dimension-1)/2
    survival = beta.sf((minimum_cosine+1)/2, shape, shape)
    cosine = 2*beta.isf(rng.uniform(size=count)*survival, shape, shape)-1
    tangent = rng.normal(size=(count, dimension))
    tangent -= (tangent @ axis)[:, None] * axis
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    return cosine[:, None]*axis + np.sqrt(np.maximum(0., 1-cosine*cosine))[:, None]*tangent


def spherical_clusters(points_z, log_weights, cluster_count, starts, rng):
    """Weighted unit-direction k-means with actual independent multistart runs."""
    points_z = np.asarray(points_z)
    directions = points_z / np.linalg.norm(points_z, axis=1, keepdims=True)
    weights = np.exp(np.asarray(log_weights)-logsumexp(log_weights))
    best = None
    for start in range(starts):
        centers = directions[rng.choice(len(directions), min(cluster_count, len(directions)), replace=False)].copy()
        previous = None
        for iteration in range(1000):
            labels = (directions @ centers.T).argmax(axis=1)
            occupied = np.unique(labels)
            labels = np.searchsorted(occupied, labels)
            if previous is not None and np.array_equal(labels, previous):
                break
            updated = []
            for label in range(len(occupied)):
                members = labels == label
                vector = (weights[members, None] * directions[members]).sum(axis=0)
                length = np.linalg.norm(vector)
                if not length:
                    raise ValueError('Spherical cluster has no defined resultant direction')
                updated.append(vector / length)
            centers = np.asarray(updated)
            previous = labels.copy()
        else:
            raise RuntimeError('Spherical clustering did not stabilize')
        loss = float((weights * (1-np.sum(directions*centers[labels], axis=1))).sum())
        if best is None or loss < best['loss']:
            best = dict(labels=labels.copy(), centers=centers.copy(), loss=loss, chosen_start=start)
    best['starts_executed'] = starts
    return best


class PaperRuntime:
    """Existing bench and ledger, shared by the restored algorithm production paths."""

    def __init__(self, algorithm, budget, name, settings, basis):
        self.algorithm, self.name, self.settings = algorithm, name, settings
        self.target = algorithm.f_norm
        self.means, self.sigma = np.asarray(self.target.means), np.asarray(self.target.sigma)
        if type(budget) is not int or budget<1:
            raise ValueError('Sourced method requires a positive integer total budget')
        self.budget, self.started = budget, time.monotonic()
        radius=max(settings.get('radii',[settings.get('box_sigma',0.)]))
        if (self.means[1::3]-radius*self.sigma[1::3] <= 0).any():
            raise ValueError('Initialization schedule cannot preserve positive u0')
        streams = np.random.SeedSequence(algorithm.seed).spawn(3)
        self.initial_rng, self.formal_rng, self.update_rng = [np.random.default_rng(s) for s in streams]
        algorithm.submitted_samples = algorithm.returned_samples = algorithm.zero_target_samples = 0
        algorithm.phase_samples, algorithm.request_records, algorithm.estimation_records = {}, [], []
        algorithm.last_estimate = None
        algorithm.paper_runtime = self
        self.trace = []
        self.basis = basis
        self.emit('method', basis=basis, settings=settings, coordinates='affine process standardized',
                  physical_target='unchanged; u0 positive', budget=budget)

    def emit(self, event, **data):
        row = dict(event=event, **data)
        self.trace.append(row)
        with Path('paper_trace.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(row, allow_nan=False)+'\n')

    def physical(self, z):
        return self.means + self.sigma*np.asarray(z)

    def standardized(self, x):
        return (np.asarray(x)-self.means)/self.sigma

    def check(self, count, phase):
        algorithm = self.algorithm
        if algorithm.submitted_samples+count > self.budget:
            raise AlgorithmBudgetReached(f'Used {algorithm.submitted_samples}/{self.budget}; next {phase} batch needs {count}')
        research = getattr(algorithm, 'research', None)
        if research:
            algorithm.phase = phase
            research.check_draw_limit(algorithm, count)

    def measure(self, x, phase, *, charge=True):
        algorithm = self.algorithm
        x = np.atleast_2d(x)
        if charge:
            self.check(len(x), phase)
            algorithm.submitted_samples += len(x)
            algorithm.phase_samples[phase] = algorithm.phase_samples.get(phase, 0)+len(x)
        algorithm.phase = phase
        target = getattr(algorithm, 'target', getattr(algorithm, 'read_target', (0, 0)))
        row = dict(samples=x.copy(), phase=phase, status='submitted', operation=algorithm.operation,
                   target_row=target[0],target_col=target[1])
        algorithm.request_records.append(row)
        request_file=Path(f'paper_request_{len(algorithm.request_records)-1:04d}.npz')
        np.savez_compressed(request_file,**row)
        target = getattr(algorithm, 'target', getattr(algorithm, 'read_target', (0, 0)))
        kwargs=dict(operation=algorithm.operation, target_row=target[0], target_col=target[1], mc_runs=len(x), vars=x)
        research = getattr(algorithm, 'research', None)
        try:
            result = (research.simulate(phase=phase, **kwargs) if research else
                      algorithm.mc_testbench.run_mc_simulation(**kwargs))
            values = np.asarray(result[0], dtype=float).reshape(-1)
            if len(values) != len(x):
                raise RuntimeError('Measurement row count differs from submitted inputs')
            algorithm.returned_samples += len(x)
            row.update(status='returned', delays=values.copy())
            return values, np.asarray(algorithm.indicator(values), dtype=bool).reshape(-1)
        except BaseException:
            row['status']='unresolved'
            raise
        finally:
            np.savez_compressed(request_file,**row)

    def initialize(self, points, values, failed, selected, details):
        rows=[dict(id=f'sample-{i+1}', parameters=np.asarray(x).tolist(),
                   measurement=float(y) if np.isfinite(y) else None, failed=bool(f))
              for i,(x,y,f) in enumerate(zip(points,values,failed))]
        data=dict(schema_version=1, identity=getattr(getattr(self.algorithm, 'research', None), 'identity', None),
                  method=self.basis, status='selected' if len(selected) else 'insufficient',
                  simulated_rows=len(points), found_failed_candidates=int(np.sum(failed)), candidates=rows,
                  selection=dict(selected_ids=[rows[i]['id'] for i in selected]), details=details)
        research=getattr(self.algorithm,'research',None)
        if research:research.initialization=data
        Path('initialization.json').write_text(json.dumps(data,indent=2,allow_nan=False)+'\n',encoding='utf-8')

    def recheck(self, x, *, require_failure=True):
        values, failed=self.measure(x,'recheck')
        self.emit('recheck', values=[float(v) if np.isfinite(v) else None for v in values], failed=failed.tolist())
        if require_failure and not failed.all():
            raise InitializationInsufficient('Selected center did not fail on recheck; no relabeling or redraw')

    def formal(self, proposal, count, *, per_component=False):
        algorithm=self.algorithm
        self.check(count,'estimation')
        x=proposal.sample(count,self.formal_rng,per_component=per_component)
        support=np.asarray(self.target.in_support(x),dtype=bool)
        log_f=np.asarray(self.target.log_pdf(x)).reshape(-1)
        log_g=np.asarray(proposal.log_pdf(x)).reshape(-1)
        if not np.isfinite(log_g).all() or not np.isfinite(log_f[support]).all():
            raise ValueError('Nonfinite density on supported formal inputs')
        algorithm.submitted_samples+=count
        algorithm.phase_samples['estimation']=algorithm.phase_samples.get('estimation',0)+count
        algorithm.zero_target_samples+=int((~support).sum())
        record=dict(samples=x.copy(),support=support.copy(),log_f=log_f,log_g=log_g,
                    indicator=np.zeros(count,dtype=bool),delays=np.full(count,np.nan),
                    proposal_json=json.dumps(proposal.snapshot()),status='pending',
                    from_target=proposal.last_target_mask.copy())
        algorithm.estimation_records.append(record)
        try:
            if support.any():
                y, failed=self.measure(x[support],'estimation',charge=False)
                record['delays'][support]=y
                record['indicator'][support]=failed
            record['status']='evaluated'
        except BaseException:
            record['status']='unresolved'
            raise
        self.emit('formal', round=len(algorithm.estimation_records), count=count,
                  supported=int(support.sum()), failed=int(record['indicator'].sum()),
                  component_counts=np.bincount(proposal.last_component_labels).tolist(),
                  proposal=proposal.snapshot())
        self.update_estimate()
        return record

    def update_estimate(self):
        records=[r for r in self.algorithm.estimation_records if r['status']=='evaluated']
        n=sum(len(r['samples']) for r in records)
        logs=np.concatenate([np.where(r['indicator'],r['log_f']-r['log_g'],-np.inf) for r in records])
        total=float(logsumexp(logs))
        if not math.isfinite(total):
            probability,relative_error=0.,None
        else:
            with np.errstate(over='ignore',under='ignore'):
                probability=float(np.exp(total-math.log(n)))
            if not math.isfinite(probability):probability=None
            # Descriptive contribution standard error; no optional-stopping CI claim.
            normalized_second=float(np.exp(logsumexp(2*logs)-2*total))
            relative_error=math.sqrt(max(0.,(n*normalized_second-1)/(n-1))) if n>1 else None
        formal_n=sum(len(r["samples"]) for r in records if r.get("stage") != "pilot")
        self.algorithm.last_estimate=dict(pfail=probability,FOM=relative_error,samples=self.algorithm.submitted_samples,
            contributing_samples=n, pilot_samples=n-formal_n, formal_samples=formal_n,log10_pfail=(total-math.log(n))/math.log(10) if math.isfinite(total) else None,
            standard_error_scope='descriptive formal contribution statistic; fixed budget, no precision stopping')
        self.emit('estimate',**self.algorithm.last_estimate)
        path=Path('paper_estimates.csv')
        fresh=not path.exists()
        with path.open('a',encoding='utf-8') as stream:
            if fresh:stream.write('charged_draws,formal_draws,pfail,relative_standard_error\n')
            stream.write(f'{self.algorithm.submitted_samples},{formal_n},{probability},{relative_error if relative_error is not None else ""}\n')

    def finish(self, reason):
        self.emit('stop', reason=reason, charged_draws=self.algorithm.submitted_samples,
                  phase_samples=self.algorithm.phase_samples, seconds=time.monotonic()-self.started)


def configure_paper_run(algorithm, settings):
    algorithm.paper_settings=settings
    return algorithm
