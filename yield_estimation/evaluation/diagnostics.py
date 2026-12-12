"""Shared importance-weight and contribution diagnostics."""
import math
import numpy as np
from scipy.special import logsumexp

def weight_summary(records):
    completed = [r for r in records if r["status"] == "evaluated"]
    count = sum(len(r["samples"]) for r in completed)
    logs = []
    supported = 0
    for record in completed:
        supported += int(record["support"].sum())
        failure = record["support"] & record["indicator"]
        logs.extend((record["log_f"][failure] - record["log_g"][failure]).tolist())
    if not count:
        return dict(estimation_draws_evaluated=0, supported_estimation_draws=0,
                    log10_pfail=None, log_domain_pfail=None, numeric_status="no_estimation")
    if not logs:
        return dict(estimation_draws_evaluated=count, supported_estimation_draws=supported,
                    log10_pfail=None, log_domain_pfail=0.0, numeric_status="zero_observed_contribution")
    value = float(logsumexp(logs) - np.log(count))
    with np.errstate(over="ignore", under="ignore"):
        linear = float(np.exp(value))
    state = "underflow" if linear == 0 else ("overflow" if not math.isfinite(linear) else "representable")
    return dict(estimation_draws_evaluated=count, supported_estimation_draws=supported,
                log10_pfail=value / math.log(10),
                log_domain_pfail=linear if math.isfinite(linear) and linear > 0 else None, numeric_status=state)


def sampling_diagnostics(records):
    completed = [r for r in records if r["status"] == "evaluated"]
    count = sum(len(r["samples"]) for r in completed)
    if not count:
        return dict(log10_mean_weight=None, weight_ess=None, warnings=["no_estimation_samples"])
    weights = np.concatenate([r["log_f"] - r["log_g"] for r in completed])
    finite = weights[np.isfinite(weights)]
    if not len(finite):
        return dict(log10_mean_weight=None, weight_ess=0.0, warnings=["all_observed_weights_zero"])
    total = float(logsumexp(finite))
    log_mean = total - math.log(count)
    scaled = np.exp(finite - finite.max())
    ess = float(scaled.sum() ** 2 / (scaled ** 2).sum())
    warnings = []
    if log_mean < math.log(.1):
        warnings.append("low_observed_weight_mass")
    elif log_mean > math.log(10):
        warnings.append("high_observed_weight_mass")
    return dict(log10_mean_weight=log_mean / math.log(10), weight_ess=ess, warnings=warnings)

