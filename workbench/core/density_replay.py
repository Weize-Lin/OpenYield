"""Saved-density replay formulas extracted from the existing research analyzer.

The expressions are preserved; no web-server dependency or solver calls.
"""
import math
import numpy as np
from scipy.special import log_ndtr, logsumexp
from scipy.stats import multivariate_normal, norm


def target_logpdf(points, means, sigma):
    x=np.asarray(points)
    terms=norm.logpdf(x,loc=means,scale=sigma)
    terms[:,1::3]-=log_ndtr(means[1::3]/sigma[1::3])
    result=terms.sum(axis=1)
    result[(x[:,1::3]<=0).any(axis=1)]=-np.inf
    return result


def proposal_logpdf(points, obj):
    kind=obj["kind"]
    if kind=="gaussian":
        return np.asarray(multivariate_normal(obj["means"],obj["covariance"]).logpdf(points)).reshape(-1)
    if kind=="diagonal_gaussian_mixture":
        terms=[]
        for w,mu,var in zip(obj["weights"],obj["means"],obj["variances"]):
            if w:
                terms.append(math.log(w)+norm.logpdf(points,loc=mu,scale=np.sqrt(var)).sum(axis=1))
        return logsumexp(terms,axis=0)
    if kind=="defensive_mixture":
        t=obj["target"]
        log_p=target_logpdf(points,np.array(t["means"]),np.array(t["sigma"]))
        log_q=proposal_logpdf(points,obj["proposal"])
        return np.logaddexp(math.log(obj["target_fraction"])+log_p,math.log1p(-obj["target_fraction"])+log_q)
    raise ValueError(kind)
