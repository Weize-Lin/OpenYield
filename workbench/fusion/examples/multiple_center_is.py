"""Standard defensive Gaussian importance sampling, upload interface v1.

Pilot draws use the target density. Later batches mix the target with shifted
Gaussian components at previous failed samples. All log densities include
positive-mobility conditioning and the entire mixture. This standalone adapter
is a mathematical IS implementation, not the original MNIS/AIS/ACS classes.
"""
import math
import random

MAX_CENTERS = 3
TARGET_FRACTION = 0.5


def logsumexp(values):
    largest = max(values)
    return largest + math.log(sum(math.exp(v - largest) for v in values))


def log_density(row, means, sigma):
    result = 0.
    for j, (x, mean, sd) in enumerate(zip(row, means, sigma)):
        result -= ((x - mean) / sd) ** 2 / 2 + math.log(sd * math.sqrt(2 * math.pi))
        if j % 3 == 1:
            result -= math.log(0.5 * math.erfc(-mean / (sd * math.sqrt(2))))
    return result


def proposal_centers(request):
    means = request["parameters"]["means"]
    sigma = request["parameters"]["sigma"]
    failed = [r["parameters"] for r in request["history"]
              if r["outcome"] not in ("pass", "unclassified")]
    failed.sort(key=lambda x: sum(((v - m) / s)**2 for v, m, s in zip(x, means, sigma)))
    centers = []
    for point in failed[:MAX_CENTERS]:
        # Cap displacement in standardized coordinates, while preserving positive
        # nominal mobility centers. This is explicit adapter policy.
        offsets = [(v-m)/s if j % 3 != 1 else 0. for j,(v,m,s) in enumerate(zip(point,means,sigma))]
        length = math.sqrt(sum(v*v for v in offsets))
        factor = min(1., 1.5/length) if length else 1.
        centers.append([m + factor*z*s for m,z,s in zip(means,offsets,sigma)])
    return centers


def sample_batch(request):
    rng = random.Random(f"{request['seed']}:{request['offset']}")
    means = request["parameters"]["means"]
    sigma = request["parameters"]["sigma"]
    centers = proposal_centers(request)
    components = [means] + centers if centers else [means]
    weights = [TARGET_FRACTION] + [(1-TARGET_FRACTION)/len(centers)]*len(centers) if centers else [1.]
    samples, densities = [], []
    for _ in range(request["count"]):
        choice, cumulative = rng.random(), 0.
        selected = components[-1]
        for component, weight in zip(components, weights):
            cumulative += weight
            if choice < cumulative:
                selected = component
                break
        row = []
        for j, (mean, sd) in enumerate(zip(selected, sigma)):
            value = rng.gauss(mean, sd)
            if j % 3 == 1:
                while value <= 0:
                    value = rng.gauss(mean, sd)
            row.append(value)
        samples.append(row)
        densities.append(logsumexp([math.log(weight)+log_density(row, component, sigma)
                                    for component, weight in zip(components, weights)]))
    return {"samples": samples, "log_q": densities}
